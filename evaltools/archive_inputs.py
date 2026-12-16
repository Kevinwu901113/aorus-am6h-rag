"""Verify historical Windows inputs separately from this release's runtime.

Only reports/paired and reports/holdout may use the read-only text snapshots.
Neither benchmarking nor offline replay executes any of the archived code.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
LOCK = "evaltools/runtime.lock.json"
ORIGINAL = "6da479f46af5832fa9e33f14839e86c12e637bdb0f62477be420ce65a9709cb1"
# Hash of the sorted path-to-SHA256 map for the 15 original report files.
REPORTS = "eb4d84f0e00a75436cb4eac883dd47fc1490f0971ff3943eeec38b88c3ae6db8"


def digest(p):
    return sha256(p.read_bytes()).hexdigest()


def runtime_files(root):
    paths = [root / n for n in ("architecture.json", "uv.lock", "pyproject.toml",
                                "eval_moderation.py", "scripts/setup_runtime.py", "scripts/review.py",
                                "scripts/adversarial_extra.py",
                                "reports/compatibility/extra_grades.csv")]
    for pattern in ("*.py", "*.json", "*.html"):
        paths.extend((root / "am6h").rglob(pattern))
    paths.extend(p for p in (root / "evaltools").glob("*.py") if not p.name.startswith("test_"))
    return {p.relative_to(root).as_posix(): digest(p) for p in sorted(paths)}


def original_inputs(root):
    """Pin run.json itself, including its historical input paths and checksums."""
    reports = {p.relative_to(root).as_posix(): digest(p)
               for name in ("paired", "holdout", "decisions")
               for p in (root / "reports" / name).iterdir() if p.is_file()}
    if sha256(json.dumps(reports, sort_keys=True).encode()).hexdigest() != REPORTS:
        raise ValueError("Original reports changed (paired, holdout or decisions)")
    recorded = {}
    for name in ("paired", "holdout"):
        cfg = json.loads((root / "reports" / name / "run.json").read_bytes())
        for key, value in cfg["files"].items():
            if recorded.setdefault(key, value) != value:
                raise ValueError(f"Historical input hashes disagree: {key}")
    return recorded


def snapshot(root, key):
    return root / "reports/original_v25" / (key + ".txt")


def has_snapshot(key, recorded, current):
    if current.get(key, recorded) == recorded:
        return False
    if not (key.endswith(".py") or key in {"architecture.json", "uv.lock"}):
        raise ValueError(f"Refusing to substitute model or data inputs: {key}")
    return True


def verify_runtime(root):
    """Both archived releases require an intact current installation."""
    expected = json.loads((root / LOCK).read_bytes())
    current = runtime_files(root)
    if expected != current:
        changed = sorted(k for k in expected.keys() | current.keys() if expected.get(k) != current.get(k))
        raise ValueError(f"Runtime differs from {LOCK}: {changed}")
    return current


def check(root=ROOT):
    """Verify both versions, failing if either a snapshot or a live input drifts."""
    recorded = original_inputs(root)
    current = verify_runtime(root)
    archived = []
    for key, value in recorded.items():
        path = root / key
        if has_snapshot(key, value, current):
            path = snapshot(root, key)
            archived.append(key)
        if not path.is_file() or digest(path) != value:
            raise ValueError(f"Historical input missing or changed: {path.relative_to(root)}")
    return sorted(archived)


def refresh(archive, root=ROOT):
    """Maintainer-only operation. Never copy the current code into a snapshot."""
    if digest(archive) != ORIGINAL:
        raise ValueError("Expected the original AM6H-2.5-submission.zip")
    recorded = original_inputs(root)
    current = runtime_files(root)
    with ZipFile(archive) as z:
        for key, value in recorded.items():
            if not has_snapshot(key, value, current):
                if digest(root / key) != value:
                    raise ValueError(f"Original data changed: {key}")
                continue
            data = z.read(key)
            if sha256(data).hexdigest() != value:
                raise ValueError(f"Original package input changed: {key}")
            dest = snapshot(root, key)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
    (root / LOCK).write_bytes((json.dumps(current, indent=2, sort_keys=True) + "\n").encode())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", type=Path, metavar="ORIGINAL_ZIP",
                        help="Maintainers only. Update the runtime lock after reviewing code changes.")
    args = parser.parse_args()
    if args.refresh is not None:
        refresh(args.refresh)
    print(json.dumps({"runtime_lock": LOCK, "historical_snapshots": check()}, indent=2))
