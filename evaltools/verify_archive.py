"""Read-only verification of both published evaluations. No model or server required.

Replay uses the archived semantic grades. The separate check_release implementation
verifies key results without the reporting functions. History is a fingerprint
comparison with the supplied v25 projection, not a fresh review of old answers.
"""
from contextlib import redirect_stdout
import csv
from hashlib import sha256
from io import StringIO
import json

from . import check_release
from .capture import ROOT, require
from .metrics import gradebook, record, replay


def compare_summary(saved, rebuilt, path):
    """Compare JSON values recursively, including types, keys and list order."""
    require(type(saved) is type(rebuilt), f"{path}: type changed")
    if isinstance(rebuilt, dict):
        require(saved.keys() == rebuilt.keys(), f"{path}: fields changed")
        for key, value in rebuilt.items():
            compare_summary(saved[key], value, f"{path}.{key}")
    elif isinstance(rebuilt, list):
        require(len(saved) == len(rebuilt), f"{path}: length changed")
        for i, value in enumerate(rebuilt):
            compare_summary(saved[i], value, f"{path}[{i}]")
    else:
        require(saved == rebuilt, f"{path}: value changed")


def compare_metrics(folder, dataset):
    """Rebuild each CSV row in memory from the wire record, rubric and gradebook."""
    cases = {q["id"]: q for q in map(json.loads, dataset.read_bytes().splitlines())}
    votes = gradebook(folder / "grades.csv")
    on = {}
    count = 0
    with (folder / "rows.jsonl").open(encoding="utf-8") as raw, (
        folder / "metrics.csv"
    ).open(encoding="utf-8-sig", newline="") as csv_file:
        reader = csv.DictReader(csv_file, strict=True)
        for line, saved in zip(raw, reader, strict=True):
            row = json.loads(line)
            key, arm = row["id"], row["arm"]
            rebuilt = record(row, cases[key], votes)
            label = f"{folder.name}/metrics.csv {key}/{arm}"
            require(reader.fieldnames == list(rebuilt) and None not in saved,
                    f"{label}: columns changed")
            for field, value in rebuilt.items():
                # DictWriter serializes None as an empty field and preserves
                # newlines inside quoted answers. Never strip the visible text.
                expected = "" if value is None else str(value)
                require(saved[field] == expected, f"{label}: {field} changed")
            if arm == "on":
                require(key not in on, f"{label}: duplicate ID")
                on[key] = rebuilt
            count += 1
    return count, on


def compare_history(on):
    history = check_release.read(ROOT / "reports/decisions/history.csv")
    require(len(history) == len(on) == 500 and {r["id"] for r in history} == set(on),
            "history.csv: expected each paired ON ID exactly once")
    for old in history:
        key = old["id"]
        row = on[key]
        expected = {
            "expected": row["expected"],
            "v25_input": row["input"],
            "v25_action": row["action"],
            "v25_visible_sha256": sha256(row["visible"].encode("utf-8")).hexdigest(),
            "v25": str(row["correct"]),
        }
        for field, value in expected.items():
            require(old[field] == value, f"history.csv {key}: {field} changed")
    return len(history)


def verify(name):
    if not __debug__:
        raise RuntimeError("check_release requires Python assertions")
    folder = ROOT / "reports" / name
    dataset = "eval_v2/frozen.jsonl" if name == "paired" else "eval_v2/holdout.jsonl"
    require(json.loads((folder / "run.json").read_bytes())["dataset"] == dataset,
            f"{name}: unexpected dataset")
    with redirect_stdout(StringIO()):
        rebuilt = replay(folder, write=False)
    require(not rebuilt["changed_inputs"], f"{name}: changed inputs {rebuilt['changed_inputs']}")
    saved = json.loads((folder / "summary.json").read_bytes())
    compare_summary(saved, rebuilt, f"{name}/summary.json")
    count, on = compare_metrics(folder, ROOT / dataset)
    independent = check_release.check(name)
    require(count == independent["records"], f"{name}: record count mismatch")
    result = {"summary_match": True, "metrics_rows_matched": count,
              "changed_inputs": rebuilt["changed_inputs"], "independent": independent}
    if name == "paired":
        result["v25_rows_matched"] = compare_history(on)
    return result


if __name__ == "__main__":
    print(json.dumps({name: verify(name) for name in ("paired", "holdout")}, indent=2))
