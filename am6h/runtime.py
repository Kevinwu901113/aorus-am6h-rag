"""Compose the single frozen local runtime; never load evaluation data."""
from contextlib import contextmanager
from dataclasses import asdict
from importlib.metadata import version
import json
import os
import sys

from .assets import ENCODER, WEIGHTS, verify_e5, verify_gguf
from .config import ARCH, BIN, CUDA, E5, GGUF, ROOT
from .inference import GRAMMAR, Server, engine_args, installed_build
from .semantic import HEAD_SHA256, parameters
from .knowledge import load_production
from .source import SNAPSHOT_SHA, require


def profile():
    return {
        "parameters": asdict(ARCH),
        "pipeline": [
            "rules_with_context", "e5_ridge_and_target_review", "manifest_filter", "bm25_e5_weighted_rrf",
            "single_field_supplement", "evidence_calculation", "one_constrained_generation",
            "conservative_reviewed_stream", "field_fact_and_calculation_review", "slot_reconciliation",
            "source_qualifiers", "final_guard", "request_audit",
        ],
        "devices": {"generation": "CUDA0", "embedding": "CPUExecutionProvider"},
        "llama_args": engine_args(),
        "grammar": GRAMMAR,
        "intent_head_sha256": HEAD_SHA256,
        "source_sha256": SNAPSHOT_SHA,
        "models_sha256": {asset.filename: asset.digest for asset in (WEIGHTS, *ENCODER)},
    }


def verify_profile():
    expected = json.loads((ROOT / "architecture.json").read_bytes())
    require(expected == profile(), "Architecture differs from architecture.json")
    require(__debug__, "Do not disable assertions with Python -O")


def doctor():
    """Offline checks and a version probe only. A live smoke run verifies GPU placement."""
    verify_profile()
    parameters()
    chunks = load_production()
    require(len(chunks) == ARCH.documents, "Unexpected corpus size")
    verify_e5(E5)
    verify_gguf(GGUF)
    exe = BIN / ("llama-server.exe" if os.name == "nt" else "llama-server")
    if not exe.is_file() or not CUDA.is_dir():
        raise FileNotFoundError("Set AM6H_LLAMA_DIR and AM6H_CUDA_DIR or prepare runtime/llama and runtime/cuda")
    if os.name == "nt":
        for folder, files in [
            (BIN, ("ggml-cuda.dll", "llama-server-impl.dll", "llama.dll")),
            (CUDA, ("cublas64_12.dll", "cudart64_12.dll", "cublasLt64_12.dll")),
        ]:
            for filename in files:
                require((folder / filename).is_file(), f"Missing runtime dependency {filename}")
    return {"ok": True, "profile": ARCH.profile, "python": sys.version.split()[0],
            "platform": sys.platform, "llama_build": installed_build(exe, CUDA),
            "dependencies": {n: version(n) for n in ("numpy", "onnxruntime", "tokenizers")},
            "documents": len(chunks), "model_hashes": "verified", "gpu": "not probed (use smoke)"}


@contextmanager
def runtime():
    verify_profile()
    from .retrieval import Engine
    engine = Engine()
    with Server(GGUF, BIN, CUDA) as model:
        yield engine, model
