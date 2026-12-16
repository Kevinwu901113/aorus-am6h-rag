"""Verify the submitted files and replay the Windows and Colab captures offline."""
from contextlib import redirect_stdout
import csv
import hashlib
from io import StringIO
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from am6h.check import check
from evaltools import archive251, archive_inputs, metrics
from evaltools.capture import require
from evaltools.verify_archive import compare_metrics, compare_summary
from scripts import check_conservative


def verify_files():
    paths = set()
    for line in (ROOT / "SHA256SUMS").read_text(encoding="utf8").splitlines():
        expected, name = line.split("  ", 1)
        path = (ROOT / name).resolve()
        require(path.is_relative_to(ROOT) and path not in paths and path.is_file(), name)
        require(hashlib.sha256(path.read_bytes()).hexdigest() == expected, f"Changed file: {name}")
        paths.add(path)
    require(paths, "Empty manifest")
    print(f"SHA-256 OK | {len(paths)} listed files")


def replay(folder):
    with redirect_stdout(StringIO()):
        result = metrics.replay(folder)
    require(not result["changed_inputs"], f"Input drift in {folder.name}")
    compare_summary(json.loads((folder / "summary.json").read_bytes()), result, folder.name)
    count, on = compare_metrics(folder, ROOT / result["dataset"])
    print(f"{folder.relative_to(ROOT)} | {count} captured responses | metrics and summary OK")
    return on


def check_holdout(on):
    # Keep the original pending entries intact. Join later decisions by ID and visible text.
    with (ROOT / "reports/colab/holdout_review.csv").open(encoding="utf-8-sig", newline="") as f:
        decisions = list(csv.DictReader(f, strict=True))
    require(len(decisions) == len(on) == len({r["id"] for r in decisions}), "Duplicate or missing grade")
    for row in decisions:
        saved = on[row["id"]]
        require(all(row[k] == saved[k] for k in ("question", "visible", "action", "expected")), row["id"])
        grade = row["reviewed_score"]
        original = "" if saved["correct"] is None else str(saved["correct"])
        require(row["archived_score"] == original and grade in ("0", "1"), row["id"])
        require(grade == original if original else bool(row["reason"].strip()), row["id"])
    score = sum(int(r["reviewed_score"]) for r in decisions)
    print(f"T4 | {score}/{len(on)} after saved reviews")


def main():
    verify_files()
    archive_inputs.check()
    archive251.check()
    runs = ROOT / "reports"
    replay(runs / "conservative/paired")
    report, table = check_conservative.calculate()
    require(report == json.loads((runs / "conservative/verified.json").read_bytes()), "Stream summary")
    require(table == (runs / "conservative/comparison.csv").read_bytes(), "Stream comparison")
    print(f'Windows ON | {report["all"]["correct"]}/{report["all"]["n"]} correct | '
          f'{report["calls"]["strict"]}/{report["calls"]["n"]} complete live streams')
    calls = check(runs / "colab/smoke.json")["calls"]
    print(f'T4 smoke | {calls["complete_early_multi"]}/{calls["n"]} complete live streams')
    replay(runs / "colab/pair")
    check_holdout(replay(runs / "colab/holdout"))
    print("OK | no inference or re-grading performed")


if __name__ == "__main__":
    main()
