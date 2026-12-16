"""One inference profile with a checked prebuilt llama.cpp release per platform."""
from dataclasses import dataclass
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"


def _location(name: str, default: Path) -> Path:
    return Path(os.environ.get(name) or default).expanduser().resolve()


MODELS = _location("AM6H_MODELS", ROOT / "models")
GGUF = MODELS / "Qwen3.5-2B-Q4_K_M.gguf"
E5 = MODELS / "e5"
BIN = _location("AM6H_LLAMA_DIR", ROOT / "runtime" / "llama")
CUDA = _location("AM6H_CUDA_DIR", ROOT / "runtime" / "cuda")
PORT = 8786
# A cold CUDA driver can take minutes to load kernels on the first real prompt.
# Loading precedes the SSE listener. The outer reader must outlast the model.
STARTUP_SECONDS = 300
COLD_READ_SECONDS = 360
WARM_READ_SECONDS = 60
SSE_READ_SECONDS = COLD_READ_SECONDS + 60


@dataclass(frozen=True, slots=True)
class Architecture:
    profile: str = "am6h-2.5.2"
    policy_revision: str = "2.5.2"
    model: str = "unsloth/Qwen3.5-2B-GGUF"
    revision: str = "f6d5376be1edb4d416d56da11e5397a961aca8ae"
    quantization: str = "Q4_K_M"
    llama_build_windows: int = 10712
    llama_build_linux: int = 13171
    context: int = 4096
    kv: str = "f16"
    batch: int = 1024
    ubatch: int = 512
    parallel: int = 1
    temperature: float = 0.0
    seed: int = 42
    max_tokens: int = 160
    embedding: str = "intfloat/multilingual-e5-small"
    e5_revision: str = "614241f622f53c4eeff9890bdc4f31cfecc418b3"
    e5_max_tokens: int = 512
    bm25_weight: int = 2
    e5_weight: int = 1
    rrf_k: int = 10
    top_k: int = 3
    max_extra: int = 3
    max_chars: int = 400
    documents: int = 21

    def build_for(self, platform: str) -> int:
        if platform == "win32":
            return self.llama_build_windows
        if platform == "linux":
            return self.llama_build_linux
        raise RuntimeError("Local CUDA inference requires Windows x64 or Linux x86_64")

    @property
    def llama_build(self) -> int:
        return self.build_for(sys.platform)


ARCH = Architecture()
