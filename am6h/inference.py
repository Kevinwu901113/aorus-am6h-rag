"""Own one private llama.cpp worker and read its incremental chat completions."""
from __future__ import annotations

import http.client
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import threading
import time
from time import perf_counter_ns as clock

from .assets import verify_gguf
from .config import ARCH, COLD_READ_SECONDS, STARTUP_SECONDS, WARM_READ_SECONDS

HOST = "127.0.0.1"


def worker_environment(bin_dir: Path, cuda_dir: Path) -> dict[str, str]:
    """Put this installation first without changing the caller's environment."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("LLAMA_")}
    search = "PATH" if os.name == "nt" else "LD_LIBRARY_PATH"
    paths = [str(bin_dir), str(cuda_dir), env.get(search)]
    env[search] = os.pathsep.join(filter(None, paths))
    if os.name != "nt":
        env.setdefault("CUDA_CACHE_MAXSIZE", str(2**31))
    return env


def installed_build(exe: Path, cuda_dir: Path) -> int:
    """Fail before loading the model if an override points at another release."""
    result = subprocess.run([str(exe), "--version"], cwd=exe.parent, timeout=30,
                            env=worker_environment(exe.parent, cuda_dir),
                            capture_output=True, text=True, errors="replace")
    version = re.search(r"\bbuild\s+(\d+)\b", result.stdout + "\n" + result.stderr)
    if result.returncode or not version:
        raise RuntimeError(f"Cannot read {exe.name} --version. Check the installed runtime libraries.")
    actual = int(version.group(1))
    if actual != ARCH.llama_build:
        raise RuntimeError(f"Wrong llama.cpp build b{actual}, expected b{ARCH.llama_build}. "
                           "Check AM6H_LLAMA_DIR and run scripts/setup_runtime.py --download.")
    return actual


# Do not force an answer. All actions including missing information, redirect,
# and refusals remain possible. All subsequent text is still untrusted.
GRAMMAR = 'root ::= [AMCSIO] "|" .*\n'


def payload(turns):
    body = dict(messages=turns, max_tokens=ARCH.max_tokens, temperature=ARCH.temperature,
                seed=ARCH.seed, stream=True, chat_template_kwargs={"enable_thinking": False},
                cache_prompt=False, stream_options={"include_usage": True})
    body["grammar"] = GRAMMAR
    return body


def engine_args() -> list[str]:
    """The model, random port and private credentials are separate from this profile."""
    return [
        "-ngl", "99", "-np", str(ARCH.parallel), "-c", str(ARCH.context),
        "-b", str(ARCH.batch), "-ub", str(ARCH.ubatch), "--fit", "off", "-fa", "on",
        "-ctk", ARCH.kv, "-ctv", ARCH.kv, "--host", HOST, "--jinja", "--reasoning", "off",
        "--no-ui", "--no-slots", "--cors-origins", "localhost", "--no-cors-credentials",
        "--no-context-shift", "--no-cache-prompt", "--cache-ram", "0",
        "--cache-reuse", "0", "--no-cache-idle-slots", "-lv", "4",
    ]


def _validate_startup(log: str, port: int) -> dict:
    """Check actual allocation. An offload count alone can occur with CPU-only KV."""
    checks = {
        "build": rf"\bbuild {ARCH.llama_build}\b",
        "layers": r"offloaded 25/25 layers to GPU",
        "weights": r"CUDA0\s+model buffer size",
        "kv_device": r"CUDA0\s+KV buffer size",
        "kv_type": rf"K \({ARCH.kv}\):.*V \({ARCH.kv}\):",
        "slot": rf"\bn_slots = {ARCH.parallel}, n_ctx_slot = {ARCH.context}\b",
        "batch": rf"\bn_batch\s*=\s*{ARCH.batch}\b",
        "ubatch": rf"\bn_ubatch\s*=\s*{ARCH.ubatch}\b",
        "flash": r"flash_attn\s*=\s*enabled",
        "prompt_cache": r"prompt cache is disabled",
        "endpoint": rf"listening on http://127\.0\.0\.1:{port}\b",
    }
    missing = [label for label, pattern in checks.items() if not re.search(pattern, log)]
    if missing:
        raise RuntimeError("llama.cpp startup checks failed: " + ", ".join(missing))
    return {"build": ARCH.llama_build, "offloaded": "25/25", "device": "CUDA0",
            "kv": ARCH.kv, "ctx": ARCH.context, "parallel": ARCH.parallel}


def _read_stream(resp, start, probe):
    """Read individual UTF-8 SSE frames, withholding hidden content and incomplete responses."""
    pieces = []
    first = nonblank = draft_ns = checked = reason = None
    usage, timings = {}, {}
    frames = 0
    for line in resp:
        if not line.startswith(b"data:"):
            continue
        raw = line[5:].strip()
        if raw == b"[DONE]":
            break
        packet = json.loads(raw)
        if not isinstance(packet, dict) or packet.get("error"):
            raise RuntimeError("llama.cpp stream error")
        frames += 1
        usage = packet.get("usage") or usage
        timings = packet.get("timings") or timings
        for choice in packet["choices"]:
            delta = choice.get("delta") or {}
            if (choice.get("index", 0) != 0 or delta.get("reasoning_content")
                    or delta.get("reasoning") or delta.get("tool_calls") or delta.get("function_call")):
                raise RuntimeError("Unexpected reasoning, tool call or extra response")
            piece = delta.get("content") or ""
            if piece:
                if reason is not None or not isinstance(piece, str):
                    raise RuntimeError("Invalid completion sequence")
                stamp = clock()
                first = first or stamp
                pieces.append(piece)
                if piece.strip():
                    nonblank = nonblank or stamp
                draft = "".join(pieces).strip()
                if draft_ns is None and draft.partition("|")[2].strip():
                    draft_ns = stamp
                if probe and checked is None and draft_ns is not None:
                    # A None return keeps the callback active for subsequent frames.
                    checked = probe(draft)
            reason = choice.get("finish_reason") or reason
    else:
        raise RuntimeError("llama.cpp disconnected before the end marker")
    end = clock()
    if reason not in ("stop", "length"):
        raise RuntimeError("Missing or invalid finish reason")
    p, g = usage.get("prompt_tokens"), usage.get("completion_tokens")
    if (type(p) is not int or type(g) is not int or p <= 0 or not 0 <= g <= ARCH.max_tokens
            or p + g > ARCH.context or timings.get("cache_n", 0)
            or (usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0)):
        raise RuntimeError("Unexpected token usage, context overflow or prompt cache reuse")
    return dict(start_ns=start, first_ns=first, nonblank_ns=nonblank, draft_ns=draft_ns,
                end_ns=end, sentence_probe=checked, engine_ms=(first-start)/1e6 if first else None,
                raw="".join(pieces).strip(), usage=usage, timings=timings,
                prompt=p, completion=g, finish=reason, frames=frames)


class Server:
    """Context manager responsible only for the child it creates."""

    def __init__(self, model: Path, bin_dir: Path, cuda_dir: Path):
        self.model = Path(model).resolve()
        self.bin_dir = Path(bin_dir).resolve()
        self.cuda_dir = Path(cuda_dir).resolve()
        self.proc = self._reader = None
        self.info = {}
        self._key = ""
        self._cold = True

    def __enter__(self):
        if self.proc is not None:
            raise RuntimeError("Worker is already running")
        verify_gguf(self.model)
        exe = self.bin_dir / ("llama-server.exe" if os.name == "nt" else "llama-server")
        if not exe.is_file() or not self.cuda_dir.is_dir():
            raise FileNotFoundError("Missing llama-server binary or CUDA runtime directory")
        with socket.socket() as free:
            free.bind((HOST, 0))
            self.port = free.getsockname()[1]
        # Eliminate inherited engine switches. The credential is local to the
        # child environment and never part of argv, diagnostic output or info.
        env = worker_environment(self.bin_dir, self.cuda_dir)
        self._cold = True
        self._key = env["LLAMA_API_KEY"] = secrets.token_urlsafe(32)
        args = engine_args()
        self.info = dict(model=self.model.name, args=args, load_ns=clock(),
                         limit=ARCH.max_tokens, seed=ARCH.seed, temperature=ARCH.temperature)
        try:
            self.proc = subprocess.Popen(
                [str(exe), "-m", str(self.model), *args, "--port", str(self.port)],
                env=env, cwd=self.bin_dir, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            self._wait_ready()
            self.info["ready_ns"] = clock()
            return self
        except BaseException:
            self.close()
            raise

    def _wait_ready(self):
        log, listening = [], threading.Event()

        def drain():
            # Never persist server logs, which can include prompts. Only the
            # bounded startup section is needed for the allocation checks.
            with self.proc.stdout as pipe:
                for line in pipe:
                    if not listening.is_set():
                        if len(log) < 1024:
                            log.append(line[:1024].decode("utf-8", errors="replace"))
                        if b"listening on http://" in line:
                            listening.set()
            listening.set()

        self._reader = threading.Thread(target=drain, daemon=True)
        self._reader.start()
        deadline = time.monotonic() + STARTUP_SECONDS
        if not listening.wait(STARTUP_SECONDS):
            raise TimeoutError(f"llama.cpp did not start listening within {STARTUP_SECONDS}s")
        if self.proc.poll() is not None:
            raise RuntimeError(f"llama.cpp exited at startup (code {self.proc.returncode})")
        self.info.update(_validate_startup("".join(log), self.port))
        log.clear()
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError("llama.cpp exited during startup")
            conn = http.client.HTTPConnection(HOST, self.port, timeout=2)
            try:
                conn.request("GET", "/health", headers=self._headers())
                with conn.getresponse() as resp:
                    if resp.status == 200:
                        return
            except (OSError, http.client.HTTPException):
                pass
            finally:
                conn.close()
            time.sleep(.1)
        raise TimeoutError("llama.cpp health check timed out")

    def _headers(self):
        return {"Content-Type": "application/json", "Authorization": "Bearer " + self._key}

    def stream(self, messages, probe=None):
        if self.proc is None or self.proc.poll() is not None:
            raise RuntimeError("Local inference worker is not running")
        start = clock()
        body = payload(messages)
        timeout = COLD_READ_SECONDS if self._cold else WARM_READ_SECONDS
        conn = http.client.HTTPConnection(HOST, self.port, timeout=timeout)
        try:
            conn.request("POST", "/v1/chat/completions",
                         json.dumps(body, ensure_ascii=False).encode("utf-8"), self._headers())
            with conn.getresponse() as resp:
                if resp.status != 200 or resp.headers.get_content_type() != "text/event-stream":
                    raise RuntimeError(f"Unexpected llama.cpp response (HTTP {resp.status})")
                result = _read_stream(resp, start, probe)
                self._cold = False
                return result
        except TimeoutError as exc:
            raise TimeoutError(f"llama.cpp response timed out after {timeout}s") from exc
        finally:
            conn.close()

    def close(self):
        self._key = ""
        if self.proc is not None:
            if self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    self.proc.wait(timeout=5)
            if self._reader and self._reader.ident is not None:
                self._reader.join(timeout=2)
            else:
                self.proc.stdout.close()
            self._reader = self.proc = None

    def __exit__(self, *_):
        self.close()

def runtime():
    """Return the context manager for the CPU retriever and private llama.cpp worker."""
    from .runtime import runtime as open_runtime
    return open_runtime()
