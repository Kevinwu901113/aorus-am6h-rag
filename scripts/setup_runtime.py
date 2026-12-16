"""Install pinned prebuilt CUDA binaries for Windows x64 or Linux x86_64.

No credentials, PATH, driver, or system files are changed. Existing runtime files
are verified against the original archive and never silently replaced.
"""
from __future__ import annotations

import argparse
from hashlib import file_digest
from pathlib import Path, PurePosixPath
import platform
import posixpath
import shutil
import sys
import tarfile
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
from am6h.download import download_file, urlopen

RUNTIME = ROOT / "runtime"
BASE = "https://github.com/ggml-org/llama.cpp/releases/download"
WINDOWS = (
    ("llama", "llama-b10712-bin-win-cuda-12.4-x64.zip",
     "2cc00fa626b35d96d42039ebb8458ee3171e2e1385dbc99068ba73011ee15a7a"),
    ("cuda", "cudart-llama-bin-win-cuda-12.4-x64.zip",
     "8c79a9b226de4b3cacfd1f83d24f962d0773be79f1e7b75c6af4ded7e32ae1d6"),
)
LINUX = (
    ("llama", "llama-b13171-bin-ubuntu-cuda-12.8-x64.tar.gz",
     "cf3216ad10c759152cefae78fd99ed06c3463a0fbe0ca90d03acf237cf666742"),
    ("cuda", "cudart-llama-b13171-bin-ubuntu-cuda-12.8-x64.tar.gz",
     "ae71fc04fd352174d58f64280ffec8fef0b082e78abab54cf32b711581878699"),
)


def release(system, machine):
    if machine.lower() in {"amd64", "x86_64"} and sys.maxsize > 2**32:
        if system == "win32":
            return 10712, WINDOWS
        if system == "linux":
            return 13171, LINUX
    raise RuntimeError(f"Unsupported platform {system}/{machine}. Use Windows x64 or Linux x86_64.")


def digest(path):
    with path.open("rb") as f:
        return file_digest(f, "sha256").hexdigest()


def archive(build, name, expected, source):
    folder = source if source else RUNTIME / "downloads"
    path = folder / name
    if not source and (folder.is_symlink() or folder.is_junction() or path.is_symlink()):
        raise ValueError(f"Refusing a redirected download: {path}")
    if not path.is_file():
        if source:
            raise FileNotFoundError(f"Missing {path}")
        folder.mkdir(parents=True, exist_ok=True)
        print(f"Downloading {name}", flush=True)
        with TemporaryDirectory(dir=folder) as tmp:
            stage = Path(tmp) / name
            with stage.open("xb") as out:
                download_file(f"{BASE}/b{build}/{name}", out, opener=urlopen, timeout=180)
            if digest(stage) != expected:
                raise ValueError(f"SHA-256 mismatch on download: {name}")
            stage.rename(path)
    if digest(path) != expected:
        raise ValueError(f"Wrong archive SHA-256: {name}. Use a fresh directory.")
    return path


def unpack_windows(path, stage):
    with ZipFile(path) as z:
        for entry in z.infolist():
            name = entry.filename
            if name in ("", ".", "..") or any(s in name for s in ("/", "\\", ":")):
                raise ValueError(f"Unexpected ZIP path: {name}")
            with z.open(entry) as src, (stage / name).open("xb") as out:
                shutil.copyfileobj(src, out, 1024 * 1024)


def unpack_linux(path, stage):
    """Flatten the server and shared libraries. Never write archive-supplied links."""
    files, links = {}, {}
    with tarfile.open(path, "r:gz") as archive_file:
        for entry in archive_file:
            item = PurePosixPath(entry.name)
            if item.is_absolute() or ".." in item.parts or "\\" in entry.name or ":" in entry.name:
                raise ValueError(f"Unexpected tar path: {entry.name}")
            if entry.isdir():
                continue
            if not (entry.isfile() or entry.issym() or entry.islnk()):
                raise ValueError(f"Unsupported tar entry: {entry.name}")
            if item.name != "llama-server" and not item.match("*.so") and not item.match("*.so.*"):
                continue
            out = stage / item.name
            if item in files or item in links or out.exists():
                raise ValueError(f"Duplicate runtime file: {item}")
            if entry.isfile():
                with archive_file.extractfile(entry) as src, out.open("xb") as dst:
                    shutil.copyfileobj(src, dst, 1024 * 1024)
                files[item] = out
            else:
                # Symlinks are relative to the link. Tar hardlinks refer to the archive root.
                base = item.parent if entry.issym() else PurePosixPath()
                links[item] = PurePosixPath(posixpath.normpath(str(base / entry.linkname)))
    for item, target in links.items():
        seen = {item}
        while target in links and target not in seen:
            seen.add(target)
            target = links[target]
        if target not in files:
            raise ValueError(f"Missing, cyclic or external library link: {item}")
        # Only a verified file from the private staging directory can become an alias.
        alias = stage / item.name
        try:
            alias.hardlink_to(files[target])
        except OSError:
            # Some container filesystems do not allow hardlinks. Never replace a file.
            with files[target].open("rb") as src, alias.open("xb") as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)
    if stage.name == "llama":
        (stage / "llama-server").chmod(0o755)
    elif not any(stage.glob("libcublas.so*")):
        raise ValueError("Missing cuBLAS in CUDA archive")


def install(path, dest):
    if dest.is_symlink() or dest.is_junction():
        raise ValueError(f"Refusing a redirected runtime: {dest}")
    with TemporaryDirectory(dir=RUNTIME) as tmp:
        stage = Path(tmp) / dest.name
        stage.mkdir()
        if path.suffix == ".zip":
            unpack_windows(path, stage)
        else:
            unpack_linux(path, stage)
        names = {f.name for f in stage.iterdir()}
        if not names:
            raise ValueError("Empty runtime archive")
        if dest.exists():
            if names != {f.name for f in dest.iterdir()}:
                raise ValueError(f"Unexpected runtime files in {dest}. Use a fresh checkout.")
            for f in dest.iterdir():
                expected = stage / f.name
                if (f.is_symlink() or not f.is_file() or f.stat().st_mode != expected.stat().st_mode
                        or f.stat().st_size != expected.stat().st_size or digest(f) != digest(expected)):
                    raise ValueError(f"File differs from release: {f}. Use a fresh checkout.")
        else:
            stage.rename(dest)
        print(f"OK {path.name}: {len(names)} files in runtime/{dest.name}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--download", action="store_true", help="Download missing pinned archives")
    choice.add_argument("--archives", type=Path, help="Read both archives here without networking")
    args = parser.parse_args()
    build, assets = release(sys.platform, platform.machine())
    if RUNTIME.is_symlink() or RUNTIME.is_junction():
        raise ValueError("Expected a local runtime directory")
    RUNTIME.mkdir(exist_ok=True)
    print(f"llama.cpp b{build} for {sys.platform} x64")
    paths = [(archive(build, name, sha, args.archives), RUNTIME / target) for target, name, sha in assets]
    for path, dest in paths:
        install(path, dest)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, BadZipFile, tarfile.TarError) as exc:
        raise SystemExit(f"Runtime setup failed: {exc}") from exc
