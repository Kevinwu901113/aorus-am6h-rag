"""Offline engine contract tests. No llama.cpp process or GPU is needed."""
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from am6h.config import ARCH, COLD_READ_SECONDS, STARTUP_SECONDS, WARM_READ_SECONDS
from am6h.inference import HOST, Server, _read_stream, _validate_startup, clock, engine_args, installed_build
from am6h.transport import client_events


STARTUP = f"""build {ARCH.llama_build} (test)
offloaded 25/25 layers to GPU
CUDA0 model buffer size = 1211.05 MiB
n_batch = 1024
n_ubatch = 512
flash_attn = enabled
CUDA0 KV buffer size = 48.00 MiB
K (f16): 24.00 MiB, V (f16): 24.00 MiB
initializing, n_slots = 1, n_ctx_slot = 4096
prompt cache is disabled
listening on http://127.0.0.1:12345
"""


def frame(text="", finish=None, **other):
    obj = {"choices": [{"delta": {"content": text}, "finish_reason": finish}], **other}
    return b"data: " + json.dumps(obj, ensure_ascii=False).encode() + b"\n\n"


DONE = b"data: [DONE]\n\n"
USAGE = {"prompt_tokens": 10, "completion_tokens": 5}
FINISH = frame(finish="stop", usage=USAGE)


class InferenceTests(unittest.TestCase):
    def test_platform_build_probe_and_wrong_version(self):
        for system, build in [("linux", 13171), ("win32", 10712)]:
            with patch("sys.platform", system), patch("am6h.inference.subprocess.run") as run:
                exe = Path("llama-server")
                run.return_value = Mock(returncode=0, stdout="", stderr=f"version: (build {build}, commit abc)")
                self.assertEqual(installed_build(exe, Path(".")), build)
                self.assertEqual(_validate_startup(STARTUP.replace(str(ARCH.build_for("win32")), str(build))
                                                   .replace(str(ARCH.build_for("linux")), str(build)), 12345)["build"], build)
                run.return_value.stderr = "build 99999"
                with self.assertRaisesRegex(RuntimeError, "Wrong llama.cpp build"):
                    installed_build(exe, Path("."))

    def test_cold_timeout_survives_failure_then_returns_to_normal(self):
        import inspect
        self.assertGreater(STARTUP_SECONDS, 90)
        self.assertGreater(COLD_READ_SECONDS, 143)
        self.assertGreater(inspect.signature(client_events).parameters["timeout"].default, COLD_READ_SECONDS)
        server = Server(Path("model.gguf"), Path("."), Path("."))
        server.port, server.proc = 8000, Mock()
        server.proc.poll.return_value = None
        with patch("am6h.inference.http.client.HTTPConnection") as factory, \
                patch("am6h.inference._read_stream", return_value={"ok": True}):
            conn = factory.return_value
            resp = conn.getresponse.return_value.__enter__.return_value
            resp.status = 200
            resp.headers.get_content_type.return_value = "text/event-stream"
            conn.request.side_effect = [TimeoutError(), None, None]
            with self.assertRaisesRegex(TimeoutError, "response timed out"):
                server.stream([])
            self.assertEqual(server.stream([]), {"ok": True})
            server.stream([])
            self.assertEqual([c.kwargs["timeout"] for c in factory.call_args_list],
                             [COLD_READ_SECONDS, COLD_READ_SECONDS, WARM_READ_SECONDS])
            self.assertEqual(conn.close.call_count, 3)

    def test_profile_and_effective_startup(self):
        args = engine_args()
        for flag, expected in {"-ngl": "99", "-np": "1", "-c": "4096", "-b": "1024",
                               "-ub": "512", "-ctk": "f16", "-ctv": "f16", "--host": HOST,
                               "--reasoning": "off", "--cache-ram": "0", "--fit": "off"}.items():
            self.assertEqual(args[args.index(flag) + 1], expected)
        self.assertIn("--no-cache-prompt", args)
        self.assertIn("--no-context-shift", args)
        self.assertEqual(_validate_startup(STARTUP, 12345)["device"], "CUDA0")
        for before, after in (("CUDA0 KV", "CPU KV"), ("V (f16)", "V (q8_0)"),
                              ("25/25", "24/25"), (str(ARCH.llama_build), "99999"), ("4096", "2048"),
                              ("12345", "12346"), ("n_slots = 1", "n_slots = 2")):
            with self.subTest(missing=before), self.assertRaises(RuntimeError):
                _validate_startup(STARTUP.replace(before, after), 12345)

    def test_bad_startup_closes_only_owned_worker_and_scrubs_key(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            for name in ("llama-server", "llama-server.exe"):
                (folder / name).touch()
            proc = Mock(stdout=BytesIO(STARTUP.replace("CUDA0 KV", "CPU KV").encode()))
            proc.poll.return_value = None
            worker = Server(folder / "model.gguf", folder, folder)
            with patch("am6h.inference.verify_gguf") as verify, \
                    patch("am6h.inference.subprocess.Popen", return_value=proc) as popen, \
                    self.assertRaisesRegex(RuntimeError, "kv_device"):
                with worker:
                    self.fail("CPU fallback")
            verify.assert_called_once_with(worker.model)
            proc.terminate.assert_called_once()
            proc.wait.assert_called_once()
            self.assertIsNone(worker.proc)
            self.assertFalse(worker._key)
            key = popen.call_args.kwargs["env"]["LLAMA_API_KEY"]
            self.assertTrue(key)
            self.assertNotIn(key, repr(popen.call_args.args))
            self.assertNotIn(key, repr(worker.info))

    def test_real_http_frames_and_callback_before_finish(self):
        seen, probes = {}, []
        received = threading.Event()

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                seen.update(path=self.path, auth=self.headers["Authorization"],
                            request=json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.end_headers()
                self.wfile.write(frame("A") + frame("|") + frame("電池"))
                self.wfile.flush()
                seen["early"] = received.wait(3)
                self.wfile.write(frame(" 99Wh") + FINISH + DONE)

        def probe(draft):
            probes.append(draft)
            received.set()

        with HTTPServer((HOST, 0), Handler) as httpd:
            thread = threading.Thread(target=httpd.handle_request, daemon=True)
            thread.start()
            worker = Server(Path("model.gguf"), Path("."), Path("."))
            worker.port, worker._key, worker.proc = httpd.server_port, "test", Mock()
            worker.proc.poll.return_value = None
            result = worker.stream([{"role": "user", "content": "規格"}], probe)
            thread.join(timeout=2)
        self.assertTrue(seen["early"])
        self.assertEqual(seen["path"], "/v1/chat/completions")
        self.assertEqual(seen["auth"], "Bearer test")
        body = seen["request"]
        self.assertEqual(body["messages"][0]["content"], "規格")
        self.assertTrue(body["stream"] and body["stream_options"]["include_usage"])
        self.assertFalse(body["cache_prompt"] or body["chat_template_kwargs"]["enable_thinking"])
        # The grammar constrains the header, never the factual answer.
        self.assertEqual(body["grammar"].strip(), 'root ::= [AMCSIO] "|" .*')
        self.assertNotIn("tools", body)
        self.assertEqual((body["seed"], body["temperature"], body["max_tokens"]), (42, 0, 160))
        self.assertEqual(probes, ["A|電池", "A|電池 99Wh"])
        self.assertEqual(result["raw"], probes[-1])
        self.assertEqual((result["prompt"], result["completion"], result["finish"]), (10, 5, "stop"))
        self.assertLessEqual(result["first_ns"], result["draft_ns"])
        self.assertLessEqual(result["draft_ns"], result["end_ns"])

    def test_rejects_hidden_content_malformed_completion_and_cache_reuse(self):
        for data in [
            b'data: {"choices":[{"delta":{"reasoning_content":"never expose"}}]}\n\n',
            b'data: {"choices":[{"delta":{"tool_calls":[{}]}}]}\n\n',
            FINISH, DONE, frame(finish="stop") + DONE,
            frame(finish="stop", timings={"cache_n": 1}, usage=USAGE) + DONE,
            frame(finish="stop", usage={**USAGE, "prompt_tokens_details": {"cached_tokens": 1}}) + DONE,
            frame(finish="stop", usage={**USAGE, "prompt_tokens": ARCH.context}) + DONE,
            frame(finish="stop", usage={**USAGE, "completion_tokens": ARCH.max_tokens + 1}) + DONE,
        ]:
            probe = Mock()
            with self.subTest(data=data), self.assertRaises(RuntimeError):
                _read_stream(BytesIO(data), clock(), probe)
            probe.assert_not_called()

    def test_length_is_not_reported_as_success_and_callback_can_cancel(self):
        data = frame("A|part") + frame(finish="length", usage=USAGE) + DONE
        self.assertEqual(_read_stream(BytesIO(data), clock(), None)["finish"], "length")
        with self.assertRaises(BrokenPipeError):
            _read_stream(BytesIO(data), clock(), Mock(side_effect=BrokenPipeError))


if __name__ == "__main__":
    unittest.main()
