"""Offline transfer tests. All bodies, redirects and failures are local doubles."""
from contextlib import redirect_stderr
from hashlib import sha256
from http.client import IncompleteRead
from importlib.util import module_from_spec, spec_from_file_location
from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from am6h import assets, download


class Response(BytesIO):
    def __init__(self, body, length, span=None):
        super().__init__(body)
        self.status = 200 if span is None else 206
        self.headers = {"Content-Length": str(length)}
        if span is not None:
            self.headers["Content-Range"] = span

    def geturl(self):
        return "https://cdn.example.invalid/blob"


class DownloadTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(redirect_stderr(StringIO()))
        self.wait = self.enterContext(patch("am6h.download.time.sleep"))
        self.stage = BytesIO()
        self.open = Mock()
        self.asset = assets.Asset("file", sha256(b"abcdef").hexdigest(), assets.WEIGHTS.url)

    def transfer(self, *responses):
        self.open.side_effect = responses
        download.download_file(self.asset.url, self.stage, opener=self.open, timeout=3)
        return self.stage.getvalue()

    def test_short_200_and_partial_206_resume_at_actual_byte(self):
        self.assertEqual(self.transfer(Response(b"ab", 6), Response(b"cd", 4, "bytes 2-5/6"),
                                       Response(b"ef", 2, "bytes 4-5/6")), b"abcdef")
        reqs = [call.args[0] for call in self.open.call_args_list]
        self.assertEqual([r.get_header("Range") for r in reqs], [None, "bytes=2-", "bytes=4-"])
        self.assertTrue(all(r.full_url == self.asset.url for r in reqs))

    def test_incomplete_read_and_ignored_range_restart(self):
        first = Response(b"", 6)
        first.read = Mock(side_effect=IncompleteRead(b"bad", 3))
        self.assertEqual(self.transfer(first, Response(b"abcdef", 6)), b"abcdef")
        self.assertEqual(self.open.call_args.args[0].get_header("Range"), "bytes=3-")

    def test_reject_inconsistent_offsets_lengths_and_totals(self):
        for case in [Response(b"bcdef", 5, "bytes 1-5/6"), Response(b"cdef", 3, "bytes 2-5/6"),
                     Response(b"cdef", 4, "bytes 2-5/8"), Response(b"cdef", 4, "invalid"),
                     Response(b"cdef!", 4, "bytes 2-5/6")]:
            with self.subTest(headers=case.headers), self.assertRaises(ValueError):
                self.stage = BytesIO()
                self.transfer(Response(b"ab", 6), case)

    def test_retry_limit_and_http_errors(self):
        with self.assertRaisesRegex(RuntimeError, "after 4 requests"):
            self.transfer(*[TimeoutError() for _ in range(4)])
        self.assertEqual(self.wait.call_count, 3)
        with self.assertRaisesRegex(RuntimeError, "HTTP 404"):
            self.transfer(HTTPError(self.asset.url, 404, "missing", {}, None))
        self.assertEqual(self.transfer(HTTPError(self.asset.url, 503, "busy", {}, None),
                                       Response(b"abcdef", 6)), b"abcdef")

    def test_only_https_and_fresh_staging_files(self):
        with self.assertRaises(ValueError):
            download.download_file("http://huggingface.co/file", self.stage, opener=self.open, timeout=3)
        with self.assertRaises(ValueError):
            download._HTTPSRedirect().redirect_request(None, None, 302, "", {}, "http://cdn.invalid/")
        self.stage.write(b"existing")
        with self.assertRaises(ValueError):
            self.transfer()
        self.open.assert_not_called()

    def test_model_and_engine_still_verify_pinned_hashes(self):
        p = Path(__file__).resolve().parents[1] / "scripts/setup_runtime.py"
        spec = spec_from_file_location("setup_runtime", p)
        setup = module_from_spec(spec)
        spec.loader.exec_module(setup)
        root = Path(self.enterContext(TemporaryDirectory()))
        setup.RUNTIME = root / "runtime"
        self.enterContext(patch("builtins.print"))
        self.enterContext(patch.object(assets, "urlopen", self.open))
        self.enterContext(patch.object(setup, "urlopen", self.open))
        target = root / self.asset.filename
        self.open.side_effect = [Response(b"abc", 6), Response(b"def", 3, "bytes 3-5/6")]
        assets._install(self.asset, target, None, True)
        self.assertEqual(target.read_bytes(), b"abcdef")
        self.open.side_effect = [Response(b"abc", 6), Response(b"abcdef", 6)]
        runtime = setup.archive(13171, "test.tar.gz", self.asset.digest, None)
        self.assertEqual(runtime.read_bytes(), b"abcdef")
        self.open.side_effect = [Response(b"wrong!", 6), Response(b"wrong!", 6)]
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            assets._install(self.asset, root / "bad", None, True)
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            setup.archive(13171, "bad.tar.gz", self.asset.digest, None)
        self.assertFalse((root / "bad").exists())
        self.assertFalse(list(root.glob("*.part")))
        self.assertEqual(list(runtime.parent.iterdir()), [runtime])
