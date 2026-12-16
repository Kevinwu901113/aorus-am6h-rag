"""Content-addressed model setup. Serving is always offline."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path
from shutil import copyfileobj
from tempfile import NamedTemporaryFile

from .config import ARCH, E5, GGUF
from .download import download_file, urlopen


@dataclass(frozen=True)
class Asset:
    filename: str
    digest: str
    url: str

    def verify(self, path: Path) -> None:
        if not path.is_file():
            raise FileNotFoundError(f"Missing {path}. Run 'am6h prepare --help'.")
        with path.open("rb") as f:
            actual = hashlib.file_digest(f, "sha256").hexdigest()
        if actual != self.digest:
            raise ValueError(f"Unexpected SHA-256 for {path.name}. Expected {self.digest}, got {actual}.")


_HUB = "https://huggingface.co/"
_E5_BASE = f"{_HUB}{ARCH.embedding}/resolve/{ARCH.e5_revision}/"
WEIGHTS = Asset(
    GGUF.name, "aaf42c8b7c3cab2bf3d69c355048d4a0ee9973d48f16c731c0520ee914699223",
    f"{_HUB}{ARCH.model}/resolve/{ARCH.revision}/{GGUF.name}",
)
ENCODER = (
    Asset("model.onnx", "ca456c06b3a9505ddfd9131408916dd79290368331e7d76bb621f1cba6bc8665",
          _E5_BASE + "onnx/model.onnx"),
    Asset("tokenizer.json", "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39",
          _E5_BASE + "tokenizer.json"),
)


def verify_e5(directory: Path) -> None:
    for asset in ENCODER:
        asset.verify(directory / asset.filename)


def verify_gguf(path: Path) -> None:
    WEIGHTS.verify(path)


def _install(asset: Asset, target: Path, source: Path | None, download: bool) -> None:
    if target.exists():
        asset.verify(target)
        return
    if source is None and not download:
        raise FileNotFoundError(f"No local source for {target.name}. See 'am6h prepare --help'.")
    target.parent.mkdir(parents=True, exist_ok=True)
    # Unique staging files never shadow a usable model. No reset on hash failure.
    with NamedTemporaryFile(dir=target.parent, suffix=".part", delete=False) as dst:
        temp = Path(dst.name)
    try:
        if source is None:
            with temp.open("wb") as out:
                download_file(asset.url, out, opener=urlopen, timeout=120)
        else:
            with source.open("rb") as src, temp.open("wb") as out:
                copyfileobj(src, out, 1024 * 1024)
        asset.verify(temp)
        if target.exists():
            asset.verify(target)
        else:
            temp.rename(target)
    finally:
        temp.unlink(missing_ok=True)


def prepare(gguf: Path | None, e5_dir: Path | None, download: bool = False) -> None:
    for entry in ENCODER:
        src = e5_dir / entry.filename if e5_dir else None
        _install(entry, E5 / entry.filename, src, download)
    _install(WEIGHTS, GGUF, gguf, download)
