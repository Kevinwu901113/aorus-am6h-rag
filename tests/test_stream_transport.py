"""Socket-level tests, no model or external network required."""
import http.client
import io
import json
import queue
import threading
import unittest
from contextlib import contextmanager, redirect_stdout
from http.server import BaseHTTPRequestHandler, HTTPServer

from am6h.cli import main
from am6h.transport import HOST, StreamError, client_events, make_server


@contextmanager
def serving(server):
    with server:
        thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join(timeout=2)
            assert not thread.is_alive()


class StreamTransportTests(unittest.TestCase):
    def test_cli_flushes_each_delta_before_producer_can_continue(self):
        # The server cannot send the next fragment or done until the CLI
        # flushes this exact prefix. No sleeps or throughput assumptions.
        flushed = queue.Queue()
        seen = []

        class Console(io.StringIO):
            def flush(self):
                super().flush()
                flushed.put(self.getvalue())

        def run(q, emit):
            for text in ("電池容量 99 Wh", "\nAC adapter 330 W"):
                emit({"type": "delta", "text": text})
                seen.append(flushed.get(timeout=3))
            emit({"type": "done", "action": "answer", "partial": False})

        output = Console()
        with serving(make_server(run)) as port, redirect_stdout(output):
            result = main(["ask", "電池和 AC adapter？", "--port", str(port)])
        self.assertEqual(result, 0)
        self.assertEqual(seen, ["電池容量 99 Wh", "電池容量 99 Wh\nAC adapter 330 W"])
        self.assertEqual(output.getvalue(), seen[-1] + "\n")

    def test_stream_requests_immediate_delivery_of_small_frames(self):
        def run(q, emit):
            emit({"type": "delta", "text": "99 Wh"})
            emit({"type": "done", "action": "answer", "partial": False})

        with serving(make_server(run)) as port:
            conn = http.client.HTTPConnection(HOST, port, timeout=2)
            try:
                conn.request("POST", "/ask", b'{"question":"Battery?"}',
                             {"Content-Type": "application/json"})
                with conn.getresponse() as response:
                    self.assertEqual(response.headers.get_content_type(), "text/event-stream")
                    self.assertEqual(response.getheader("X-Content-Type-Options"), "nosniff")
                    self.assertEqual(response.getheader("X-Accel-Buffering"), "no")
                    self.assertIn("no-transform", response.getheader("Cache-Control"))
                    self.assertIsNone(response.getheader("Content-Encoding"))
                    self.assertEqual(response.readline(), b'data: {"type":"delta","text":"99 Wh"}\n')
                    response.read()
            finally:
                conn.close()

    def test_first_delta_arrives_while_producer_waits_for_client(self):
        acknowledged = threading.Event()
        observed = []
        question = "請問 AM6H 的螢幕規格？"
        first = {"type": "delta", "text": "繁體中文\n與 English。"}
        second = {"type": "delta", "text": "第二段 🖥"}
        done = {"type": "done", "ms": 23}

        def run(q, emit):
            observed.append(q)
            emit(first)
            if not acknowledged.wait(3):
                raise TimeoutError
            emit(second)
            emit(done)

        server = make_server(run)
        self.assertEqual(server.server_address[0], "127.0.0.1")
        with serving(server) as port:
            events = client_events(question, port, timeout=2)
            try:
                self.assertEqual(next(events), first)
            finally:
                acknowledged.set()
            self.assertEqual(list(events), [second, done])
            self.assertEqual(observed, [question])

    def test_reject_malformed_and_cross_origin_without_inference(self):
        called = []

        def run(q, emit):
            called.append(q)

        with serving(make_server(run)) as port:
            def request(body, **headers):
                conn = http.client.HTTPConnection(HOST, port, timeout=2)
                try:
                    conn.request("POST", "/ask", body,
                                 {"Content-Type": "application/json", **headers})
                    with conn.getresponse() as response:
                        response.read()
                        return response.status
                finally:
                    conn.close()

            # These failures must happen on headers alone. An unread body can
            # produce a TCP reset when Windows closes the rejected connection.
            self.assertEqual(request(b"", Host="example.invalid"), 403)
            self.assertEqual(request(b"", Origin="null"), 403)
            self.assertEqual(request(b"", **{"Content-Type": "text/plain"}), 415)
            self.assertEqual(request(b"", **{"Content-Length": "8193"}), 413)
            self.assertEqual(request(b"{"), 400)
            self.assertEqual(request(b'{"question":"ok","gold":42}'), 400)
            for bad in [" \t ", "z" * 401, None, ["test"], "\x00", "\ud800"]:
                with self.subTest(bad=repr(bad)):
                    self.assertEqual(request(json.dumps({"question": bad})), 400)
            with self.assertRaisesRegex(StreamError, "HTTP 400"):
                list(client_events("", port))
        self.assertEqual(called, [])

    def test_failures_finish_once_without_leaking_exception(self):
        def run(q, emit):
            if q == "incomplete":
                return
            if q == "bad_delta":
                emit({"type": "delta", "text": ""})
            if q == "done":
                emit({"type": "done"})
                emit({"type": "delta", "text": "must not appear"})
            if q == "public_error":
                emit({"type": "error", "code": "explicit_stop"})
                return
            emit({"type": "delta", "text": "已通過審查。"})
            raise TimeoutError("internal SECRET")

        failure = {"type": "error", "code": "stream_failed"}
        with serving(make_server(run)) as port:
            self.assertEqual(list(client_events("timeout", port)),
                             [{"type": "delta", "text": "已通過審查。"}, failure])
            for case in ("incomplete", "bad_delta"):
                self.assertEqual(list(client_events(case, port)), [failure])
            self.assertEqual(list(client_events("done", port)), [{"type": "done"}])
            self.assertEqual(list(client_events("public_error", port)),
                             [{"type": "error", "code": "explicit_stop"}])

    def test_cancel_closes_producer_and_frees_slot(self):
        resume = threading.Event()
        closed = threading.Event()
        completed = []

        def run(q, emit):
            if q == "next":
                emit({"type": "done"})
                return
            try:
                emit({"type": "delta", "text": "first"})
                if not resume.wait(3):
                    raise TimeoutError
                # A TCP send can succeed once after the peer has closed.
                for _ in range(256):
                    emit({"type": "delta", "text": "x" * 4096})
                completed.append(True)
            finally:
                closed.set()

        with serving(make_server(run)) as port:
            stream = client_events("cancel", port, timeout=2)
            self.assertEqual(next(stream)["text"], "first")
            stream.close()
            resume.set()
            self.assertTrue(closed.wait(2))
            self.assertFalse(completed)
            self.assertEqual(list(client_events("next", port)), [{"type": "done"}])

    def test_client_rejects_eof_without_done(self):
        class Incomplete(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(b'data: {"type":"delta","text":"first"}\n\n')

        with serving(HTTPServer((HOST, 0), Incomplete)) as port:
            stream = client_events("test", port, timeout=2)
            self.assertEqual(next(stream)["text"], "first")
            with self.assertRaisesRegex(StreamError, "before terminal"):
                next(stream)


if __name__ == "__main__":
    unittest.main()
