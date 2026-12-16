"""Exercise both prebuilt installers with local tiny archives, without a GPU."""
from importlib.util import module_from_spec, spec_from_file_location
import io
import os
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from am6h.config import ARCH

spec = spec_from_file_location("setup_runtime", Path(__file__).resolve().parents[1] / "scripts/setup_runtime.py")
setup = module_from_spec(spec)
spec.loader.exec_module(setup)


def make_tar(path, files, links):
    with tarfile.open(path, "w:gz") as out:
        for name, target in links.items():
            member = tarfile.TarInfo(name)
            member.type, member.linkname = tarfile.SYMTYPE, target
            out.addfile(member)
        for name, data in files.items():
            member = tarfile.TarInfo(name)
            member.size = len(data)
            out.addfile(member, io.BytesIO(data))


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(setup, "RUNTIME", self.root / "runtime"))
        self.net = self.enterContext(patch.object(setup, "urlopen", side_effect=AssertionError("network")))
        self.enterContext(patch("builtins.print"))

    def test_platform_pins(self):
        for system, machine, build, filenames in [
            ("win32", "AMD64", 10712, ["llama-b10712-bin-win-cuda-12.4-x64.zip",
                                       "cudart-llama-bin-win-cuda-12.4-x64.zip"]),
            ("linux", "x86_64", 13171, ["llama-b13171-bin-ubuntu-cuda-12.8-x64.tar.gz",
                                        "cudart-llama-b13171-bin-ubuntu-cuda-12.8-x64.tar.gz"]),
        ]:
            actual, assets = setup.release(system, machine)
            self.assertEqual(actual, build)
            self.assertEqual(actual, ARCH.build_for(system))
            self.assertEqual([a[0] for a in assets], ["llama", "cuda"])
            self.assertEqual([a[1] for a in assets], filenames)
            for _, _, pin in assets:
                self.assertRegex(pin, r"^[a-f0-9]{64}$")
        for system, machine in (("darwin", "x86_64"), ("linux", "aarch64")):
            with self.assertRaises(RuntimeError):
                setup.release(system, machine)

    def test_linux_offline_install_repeat_and_mismatch(self):
        server = self.root / "server.tar.gz"
        cuda = self.root / "cuda.tar.gz"
        make_tar(server, {"llama-b13171/llama-server": b"server", "llama-b13171/libggml.so.0": b"lib"},
                 {"llama-b13171/libggml.so": "libggml.so.0"})
        make_tar(cuda, {"cuda/lib/libcublas.so.12.8": b"cuda"},
                 {"cuda/lib/libcublas.so": "libcublas.so.12", "cuda/lib/libcublas.so.12": "libcublas.so.12.8"})
        assets = [(k, p.name, setup.digest(p)) for k, p in (("llama", server), ("cuda", cuda))]
        with patch.object(setup, "release", return_value=(13171, assets)), \
                patch("sys.argv", ["setup_runtime.py", "--archives", str(self.root)]):
            setup.main()
            setup.main()
            binary = setup.RUNTIME / "llama/llama-server"
            self.assertEqual(binary.read_bytes(), b"server")
            if os.name == "posix":
                self.assertTrue(os.access(binary, os.X_OK))
            self.assertEqual((setup.RUNTIME / "cuda/libcublas.so").read_bytes(), b"cuda")
            binary.write_bytes(b"broken")
            with self.assertRaisesRegex(ValueError, "differs"):
                setup.main()
            self.assertEqual(binary.read_bytes(), b"broken")
            cuda.write_bytes(b"bad archive")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                setup.main()
        self.net.assert_not_called()

    def test_flat_windows_zip_and_unsafe_archive_members(self):
        setup.RUNTIME.mkdir()
        dest = setup.RUNTIME / "llama"
        archive = self.root / "win.zip"
        with ZipFile(archive, "w") as z:
            z.writestr("../escape.dll", b"bad")
        with self.assertRaises(ValueError):
            setup.install(archive, dest)
        bad = self.root / "linux.tar.gz"
        for target in ("../../outside", "/etc/hosts", "libbad.so"):
            make_tar(bad, {"bin/llama-server": b"ok"}, {"bin/libbad.so": target})
            with self.assertRaises(ValueError):
                setup.install(bad, dest)
        self.assertFalse(dest.exists())
        with ZipFile(archive, "w") as z:
            z.writestr("llama-server.exe", b"ok")
        setup.install(archive, dest)
        setup.install(archive, dest)
        self.assertEqual((dest / "llama-server.exe").read_bytes(), b"ok")
