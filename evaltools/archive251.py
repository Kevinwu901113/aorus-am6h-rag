"""Authenticate the five 2.5.1 archives. Source snapshots are data, never imported."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile

from .archive_inputs import ROOT, digest, has_snapshot, runtime_files, verify_runtime

ORIGINAL = "a0b02235c9de5867cd590393672a6ae2fcf05b24e231add410c7e5ee736ea248"
# SHA-256 of sorted path -> digest pairs from the original release, including
# all 38 run manifests, raw logs, review ballots, grades and derived tables.
REPORTS = "06735e3b4c43c11611c84efcd511dc8df4db4ec99cb9aed6ae712bcee43b0ce5"
EVALUATIONS = ("reports/revision/paired", "reports/revision/holdout", "reports/revision/consumer")
ADVERSARIAL = "reports/revision/adversarial"
COLD = "reports/memory/cold4-final"
COPIES = "reports/original_v251"


def recorded_inputs(root):
    paths = (root/"reports/revision", root/COLD)
    reports = {p.relative_to(root).as_posix(): digest(p)
               for folder in paths for p in folder.rglob("*") if p.is_file() and p.suffix != ".md"}
    if sha256(json.dumps(reports, sort_keys=True).encode()).hexdigest() != REPORTS:
        raise ValueError("2.5.1 archive changed (revision or cold4-final)")
    recorded = {}
    for folder in (*EVALUATIONS, ADVERSARIAL, COLD):
        cfg = json.loads((root/folder/"run.json").read_bytes())
        for k, value in cfg["files"].items():
            if recorded.setdefault(k, value) != value:
                raise ValueError(f"2.5.1 input inconsistent across suites: {k}")
    return recorded


def snapshot(root, key):
    return root/COPIES/(key+".txt")


def check(root=ROOT):
    """Return paths for changed code only. Data and the live runtime stay pinned."""
    current = verify_runtime(root)
    substitutions = {}
    for key, expected in recorded_inputs(root).items():
        path = root/key
        if has_snapshot(key, expected, current):
            path = substitutions[key] = snapshot(root, key)
        if not path.is_file() or path.resolve() != path or digest(path) != expected:
            raise ValueError(f"2.5.1 missing or altered input: {key}")
    actual = {p for p in (root/COPIES).rglob("*") if p.is_file()}
    if actual != set(substitutions.values()):
        raise ValueError("Unexpected 2.5.1 source snapshot")
    return substitutions


def refresh(archive, root=ROOT):
    """Maintainer import from the pinned ZIP. Existing files are never overwritten."""
    if digest(archive) != ORIGINAL:
        raise ValueError("Expected the original AM6H-2.5.1.zip")
    current = runtime_files(root)
    with ZipFile(archive) as z:
        for key, expected in recorded_inputs(root).items():
            if not has_snapshot(key, expected, current):
                if digest(root/key) != expected:
                    raise ValueError(f"Changed input: {key}")
                continue
            data = z.read(key)
            path = snapshot(root, key)
            if sha256(data).hexdigest() != expected or path.resolve() != path:
                raise ValueError(f"Invalid historical source or destination: {key}")
            if not path.exists():
                path.parent.mkdir(exist_ok=True, parents=True)
                with path.open("xb") as out:
                    out.write(data)
            if digest(path) != expected:
                raise ValueError(f"Different existing snapshot: {key}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", type=Path, metavar="ORIGINAL_ZIP")
    args = parser.parse_args()
    if args.refresh:
        refresh(args.refresh)
    print(json.dumps({"2.5.1 snapshots": sorted(check())}, indent=2))
