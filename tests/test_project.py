"""Entry point, model safety, packaging and frozen profile checks."""
import contextlib
from dataclasses import FrozenInstanceError, replace
from hashlib import sha256
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from am6h.assets import Asset, _install
from am6h.cli import _with_audit, main
from am6h.config import ARCH
from am6h.runtime import verify_profile
from am6h.transport import make_server


class ProjectTests(unittest.TestCase):
    def test_profile_drift_is_reported(self):
        verify_profile()
        self.assertEqual(ARCH.policy_revision, "2.5.2")
        with self.assertRaises(FrozenInstanceError):
            ARCH.top_k = 10
        with patch("am6h.runtime.ARCH", replace(ARCH, context=8192)):
            with self.assertRaisesRegex(ValueError, "Architecture"):
                verify_profile()

    def test_only_verified_files_installed_and_no_network(self):
        with tempfile.TemporaryDirectory() as temp, patch("am6h.assets.urlopen") as network:
            src = Path(temp) / "src"
            target = Path(temp) / "out"
            entry = Asset("demo", sha256(b"right").hexdigest(), "unreachable")
            src.write_bytes(b"wrong")
            with self.assertRaises(ValueError):
                _install(entry, target, src, False)
            self.assertFalse(target.exists())
            self.assertFalse(list(Path(temp).glob("*.part")))
            src.write_bytes(b"right")
            _install(entry, target, src, False)
            self.assertEqual(target.read_bytes(), b"right")
            target.write_bytes(b"keep")
            with self.assertRaises(ValueError):
                _install(entry, target, src, True)
            self.assertEqual(target.read_bytes(), b"keep")
            network.assert_not_called()

    def test_local_client_uses_only_public_frames(self):
        def run(q, emit):
            self.assertEqual(q, "規格？")
            emit({"type": "delta", "text": "繁中"})
            emit({"type": "delta", "text": " / English"})
            emit({"type": "done", "action": "answer", "partial": False})
        stdout, stderr = io.StringIO(), io.StringIO()
        with make_server(run) as server:
            thread = threading.Thread(target=server.handle_request, daemon=True)
            thread.start()
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                rc = main(["ask", "規格？", "--timing", "--port", str(server.server_port)])
            thread.join(3)
            self.assertFalse(thread.is_alive())
        self.assertEqual(rc, 0)
        self.assertEqual(stdout.getvalue(), "繁中 / English\n")
        self.assertIn("segments=2", stderr.getvalue())

    def test_audit_skips_raw_text_and_error_detail(self):
        buf = io.StringIO()

        def run(q, emit):
            if q == "private":
                raise ValueError("also private")
            return {"guard": "input", "action": "refuse_sensitive"}

        record = _with_audit(run, buf)
        record("private question", None)
        with self.assertRaises(ValueError):
            record("private", None)
        lines = list(map(json.loads, buf.getvalue().splitlines()))
        self.assertNotIn("private", buf.getvalue())
        self.assertEqual(lines[1]["error"], "ValueError")
        self.assertNotEqual(lines[0]["id"], lines[1]["id"])

    def test_default_chat_reuses_model_but_not_conversation(self):
        with patch("am6h.runtime.runtime") as rt, patch("am6h.app.Assistant") as assistant, \
                patch("builtins.input", side_effect=["first", "second", "/exit"]), \
                contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            rt.return_value.__enter__.return_value = ("engine", "model")
            def run(q, emit):
                emit({"type": "delta", "text": "reply"})
                emit({"type": "done", "action": "answer", "partial": False})
            assistant.return_value.run.side_effect = run
            self.assertEqual(main([]), 0)
            rt.assert_called_once()
            self.assertEqual([item.args[0] for item in assistant.return_value.run.call_args_list],
                             ["first", "second"])
            rt.return_value.__exit__.assert_called_once()
