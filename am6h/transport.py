"""One local, synchronous inference slot. Only the application may emit visible text."""
from __future__ import annotations

import http.client
import json
from pathlib import Path
import secrets
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Callable, Iterator

from .config import ARCH, SSE_READ_SECONDS

HOST = "127.0.0.1"
MAX_BODY = 8192
MAX_CHARS = ARCH.max_chars
MAX_FRAME = 65536
END = {"done", "error"}
Run = Callable[[str, Callable[[dict], None]], None]


class StreamError(RuntimeError):
    """The server rejected this request or the stream did not finish cleanly."""


class _ClientGone(ConnectionError):
    """Raised synchronously through the producer, so it can close its model stream."""


def _json(obj: dict) -> bytes:
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def _check(event: dict) -> None:
    if not isinstance(event, dict) or not isinstance(event.get("type"), str) or not event["type"]:
        raise ValueError("Missing event type")
    if event["type"] == "delta" and not (isinstance(event.get("text"), str) and event["text"]):
        raise ValueError("Empty delta")


def make_server(run: Run, port: int = 0) -> HTTPServer:
    """Bind a loopback-only server. Use server.server_port after binding to port 0."""
    class Handler(BaseHTTPRequestHandler):
        timeout = 10
        disable_nagle_algorithm = True

        def log_message(self, *args):
            # Do not persist user-supplied URLs or text on stderr.
            pass

        def _local(self):
            allowed = {f"{name}:{self.server.server_port}" for name in (HOST, "localhost")}
            hosts = self.headers.get_all("Host", [])
            origins = self.headers.get_all("Origin", [])
            if (len(hosts) != 1 or hosts[0] not in allowed or
                    (origins and origins != ["http://" + hosts[0]])):
                self.send_error(403)
                return False
            return True

        def do_GET(self):
            self.close_connection = True
            if not self._local():
                return
            if self.path != "/":
                self.send_error(404)
                return
            nonce = secrets.token_hex(16)
            html = Path(__file__).with_name("client.html").read_bytes().replace(b"__NONCE__", nonce.encode())
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy",
                             "default-src 'none'; connect-src 'self'; frame-ancestors 'none'; "
                             f"script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(html)

        def _question(self) -> str | None:
            if self.path != "/ask":
                self.send_error(404)
                return None
            if not self._local():
                return None
            if self.headers.get_content_type() != "application/json":
                self.send_error(415)
                return None
            lengths = self.headers.get_all("Content-Length", [])
            if ("Transfer-Encoding" in self.headers or len(lengths) != 1 or
                    not lengths[0].isascii() or not lengths[0].isdigit()):
                self.send_error(400)
                return None
            if len(lengths[0]) > 8 or int(lengths[0]) > MAX_BODY:
                self.send_error(413)
                return None
            try:
                body = self.rfile.read(int(lengths[0]))
                if len(body) != int(lengths[0]):
                    raise ValueError
                payload = json.loads(body.decode("utf-8"))
                if not isinstance(payload, dict) or set(payload) != {"question"}:
                    raise ValueError
                q = payload["question"]
                if not isinstance(q, str) or not q.strip() or len(q) > MAX_CHARS or "\x00" in q:
                    raise ValueError
                q.encode("utf-8")  # Reject lone surrogate escapes accepted by json.loads.
            except (ValueError, RecursionError):
                self.send_error(400)
                return None
            return q

        def do_POST(self):
            self.close_connection = True
            try:
                question = self._question()
                if question is None:
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                # Keep small, independently reviewed deltas out of sniffing buffers.
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Cache-Control", "no-store, no-transform")
                self.send_header("X-Accel-Buffering", "no")
                self.send_header("Connection", "close")
                self.end_headers()
            except OSError:
                return

            ended = False

            def emit(event: dict) -> None:
                nonlocal ended
                if ended:
                    raise RuntimeError("Stream already ended")
                _check(event)
                frame = b"data: " + _json(event) + b"\n\n"
                if len(frame) > MAX_FRAME:
                    raise ValueError("Oversized frame")
                try:
                    self.wfile.write(frame)
                    self.wfile.flush()
                except OSError as exc:
                    raise _ClientGone from exc
                ended = event["type"] in END

            try:
                run(question, emit)
            except _ClientGone:
                return
            except Exception:
                # No traceback, exception details or model draft on the public channel.
                pass
            if not ended:
                try:
                    emit({"type": "error", "code": "stream_failed"})
                except _ClientGone:
                    pass

    return HTTPServer((HOST, port), Handler)


def client_events(question: str, port: int, timeout: float = SSE_READ_SECONDS) -> Iterator[dict]:
    """Read exactly one complete data frame at a time, including the terminal event."""
    conn = http.client.HTTPConnection(HOST, port, timeout=timeout)
    try:
        conn.request("POST", "/ask", _json({"question": question}), {"Content-Type": "application/json"})
        with conn.getresponse() as response:
            if response.status != 200:
                raise StreamError(f"Request rejected (HTTP {response.status})")
            if response.headers.get_content_type() != "text/event-stream":
                raise StreamError("Unexpected response format")
            while True:
                line = response.readline(MAX_FRAME)
                if not line:
                    raise StreamError("Stream closed before terminal event")
                if (not line.startswith(b"data: ") or not line.endswith(b"\n") or
                        response.readline(3) not in (b"\n", b"\r\n")):
                    raise StreamError("Incomplete or invalid SSE frame")
                event = json.loads(line[6:].decode("utf-8"))
                _check(event)
                yield event
                if event["type"] in END:
                    return
    except TimeoutError as exc:
        raise StreamError(f"No complete local response frame within {timeout}s") from exc
    except (OSError, http.client.HTTPException, ValueError, RecursionError) as exc:
        raise StreamError("Could not read local stream") from exc
    finally:
        conn.close()
