"""Measure the ON path on 500 questions over real loopback SSE. No GPU sampling.

Run from the project root via uv. Only --run loads the model. --check reads the
captured frames and reconstructs both the CSV and summary, without rewriting them.
The reference is historical. Different hardware or load confounds latency changes.
"""
from collections import Counter
import argparse
import csv
from datetime import datetime, timezone
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys
from threading import Event

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from evaltools import archive_inputs, capture, metrics
from evaltools.capture import FROZEN, require, sha, save

REFERENCE = ROOT / "reports/paired"


def read(path):
    return json.loads(path.read_bytes())


def fingerprint(s):
    return sha256(s.encode("utf8")).hexdigest()


def inputs():
    paths = (Path(__file__).resolve(), ROOT / "evaltools/metrics.py", ROOT / "eval_v2/manifest.json")
    return {**capture.files(FROZEN), **{p.relative_to(ROOT).as_posix(): sha(p) for p in paths}}


def cases_and_order():
    # Pin the original report bytes independently of current code changes.
    archive_inputs.original_inputs(ROOT)
    old = read(REFERENCE / "run.json")
    require(old["complete"] and old["seed"] == capture.SEED and
            old["files"][old["dataset"]] == sha(FROZEN), "Reference or dataset mismatch")
    cases, plan = capture.schedule(FROZEN, False)
    return cases, [(key, arm) for key, arm in plan if arm == "on"]


class NoSampling:
    """Only the interface required by capture.benchmark. No memory limit is measured."""
    free_mib = None
    budget_exceeded = Event()

    def mark(self, label):
        pass


def device():
    try:
        return subprocess.check_output(
            ["nvidia-smi", "-i", "0", "--query-gpu=name,driver_version,memory.total",
             "--format=csv,noheader"], text=True, timeout=8, stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.SubprocessError):
        return None


def run(folder, cases, plan):
    from am6h.runtime import runtime
    folder.mkdir(parents=True, exist_ok=False)
    cfg = dict(utc=datetime.now(timezone.utc).isoformat(), platform=sys.platform, gpu=device(),
               python=sys.version.split()[0], complete=False, sampling=False, arms=["on"],
               seed=capture.SEED, files=inputs(), dataset=FROZEN.relative_to(ROOT).as_posix(),
               baseline_sha256=sha(REFERENCE / "rows.jsonl"))
    save(folder / "run.json", cfg)
    print("ON only, one warmup then 500 requests. GPU:", cfg["gpu"], flush=True)
    with runtime() as (engine, server):
        cfg.update(model=server.info, e5=engine.info["e5"], retrieval=engine.info["fusion"])
        # Same TestPool, Measured, ask(), single assistant and one loopback HTTP server
        # as the paired evaluation. Only the question crosses the SSE boundary.
        capture.benchmark(folder, cases, plan, engine, server, NoSampling(), cfg)
    cfg.update(complete=True, rows_sha256=sha(folder / "rows.jsonl"))
    save(folder / "run.json", cfg)


def extract(row, case, votes):
    # Validate client timing, complete frame sequence, prompt usage, cache,
    # audit stages, and the isolation of each fixture before scoring anything.
    rec = metrics.record(row, case, votes)
    a, frames = row["audit"], row["frames"]
    first = frames[0]["received_ns"]
    last = a.get("last_body_ns")
    if last:
        require(row["submitted_ns"] <= last <= a["engine_end_ns"], "Invalid last callback")
    if rec["called"]:
        require(len(row["prompt_hash"]) == 64 and
                bytes.fromhex(row["prompt_hash"]), "Invalid prompt hash")
    multi = len(frames) > 2
    partial = bool(a["partial"])
    lead = (last - first) / 1e6 if last else None
    return dict(called=rec["called"], input=rec["input"], action=rec["action"],
                prompt_sha256=row["prompt_hash"], visible_sha256=fingerprint(row["visible"]),
                correct=rec["correct"], prompt=rec["prompt"], completion=rec["completion"],
                tokens=rec["tokens"], early=rec["early"], multi=multi, partial=partial,
                complete_early_multi=bool(rec["early"] and multi and not partial),
                stage=a["writes"][0]["stage"], chunks=rec["chunks"],
                first_ms=rec["first_ms"], done_ms=rec["done_ms"], lead_body_ms=lead,
                lead_done_ms=(frames[-1]["received_ns"] - first) / 1e6,
                first_to_last_delta_ms=(frames[-2]["received_ns"] - first) / 1e6,
                hold_reason=a.get("hold_reason"), stop_reason=a.get("stop_reason"))


def scores(rows):
    pending = sum(r["correct"] is None for r in rows)
    correct = sum(r["correct"] == 1 for r in rows)
    return dict(n=len(rows), correct=correct, pending=pending,
                accuracy=correct / len(rows) if rows and not pending else None)


def describe(rows):
    calls = [r for r in rows if r["called"]]
    early = [r for r in calls if r["early"]]
    good = [r for r in early if r["complete_early_multi"]]

    def measure(group):
        return {key: metrics.stats(r[key] for r in group)
                for key in ("first_ms", "done_ms", "lead_body_ms", "lead_done_ms",
                            "first_to_last_delta_ms")}

    return dict(all=scores(rows), calls=len(calls), no_calls=len(rows)-len(calls),
                early=len(early), early_single=sum(not r["multi"] for r in early),
                multi=sum(r["multi"] for r in calls), complete_early_multi=len(good),
                partial=sum(r["partial"] for r in calls),
                early_stage=dict(Counter(r["stage"] for r in early)),
                early_score=scores(early), complete_early_multi_score=scores(good),
                lead_at_least_ms={str(ms): sum(r["lead_body_ms"] >= ms for r in early)
                                  for ms in (20, 50)},
                complete_early_multi_at_least_ms={
                    str(ms): sum(r["lead_body_ms"] >= ms for r in good) for ms in (20, 50)},
                call_timing=measure(calls), early_timing=measure(early),
                complete_early_multi_timing=measure(good),
                usage={k: sum(r[k] for r in calls) for k in ("prompt", "completion", "tokens")})


def compare(folder, cases, plan):
    cfg = read(folder / "run.json")
    require(cfg["complete"] and cfg["arms"] == ["on"] and cfg["seed"] == capture.SEED
            and cfg["files"]["eval_v2/frozen.jsonl"] == sha(FROZEN)
            and cfg["baseline_sha256"] == sha(REFERENCE / "rows.jsonl")
            and cfg["rows_sha256"] == sha(folder / "rows.jsonl"), "Run hash or metadata mismatch")
    old_rows = [r for r in map(json.loads, (REFERENCE / "rows.jsonl").read_bytes().splitlines())
                if r["arm"] == "on"]
    fresh = map(json.loads, (folder / "rows.jsonl").read_bytes().splitlines())
    votes = metrics.gradebook(REFERENCE / "grades.csv")
    report = []
    groups = {"old": [], "new": []}
    for (key, arm), old, new in zip(plan, old_rows, fresh, strict=True):
        require(key == old["id"] == new["id"] and arm == new["arm"], "Wrong ID or order")
        case = cases[key]
        before = extract(old, case, votes)
        require(before["correct"] is not None, "Missing reference grade")
        same = old["visible"] == new["visible"]
        # Changed non-policy answers may not inherit any vote, even from the OFF arm.
        # Policy actions and exact reply templates are always re-scored automatically.
        after = extract(new, case, votes if same else {})
        groups["old"].append(before)
        groups["new"].append(after)
        rec = dict(id=key, question_sha256=fingerprint(case["question"]),
                   expected=case["expected_action"], same_visible=same,
                   same_input=before["input"] == after["input"],
                   same_action=before["action"] == after["action"],
                   same_prompt=before["prompt_sha256"] == after["prompt_sha256"],
                   same_usage=(old["engine"] or {}).get("usage") == (new["engine"] or {}).get("usage"))
        for name, stats in (("old", before), ("new", after)):
            rec.update({name + "_" + k: v for k, v in stats.items()})
        report.append(rec)
    require(len(report) == 500, "Expected 500 matched questions")
    summary = {name: describe(group) for name, group in groups.items()}
    for name, group in groups.items():
        summary[name]["answer"] = scores([r for r, item in zip(group, report)
                                           if item["expected"] == "answer"])
    shared = [r for r in report if r["old_called"] and r["new_called"]]
    summary.update(
        note="Historical comparison. Different hardware and load confound latency. "
             "Early = first non-empty client delta before last model body callback. "
             "Positive lead_body_ms means earlier. No memory sampling.",
        shared_calls=len(shared),
        shared_first_delta_ms=metrics.stats(r["new_first_ms"] - r["old_first_ms"] for r in shared),
        differences={k: [r["id"] for r in report if not r["same_" + k]]
                     for k in ("input", "action", "prompt", "visible", "usage")},
        pending=[r["id"] for r in report if r["new_correct"] is None],
        run_sha256=sha(folder / "run.json"))
    current = inputs()
    changed = [k for k in current.keys() | cfg["files"].keys() if current.get(k) != cfg["files"].get(k)]
    if changed:
        print("Warning: current files differ from captured hashes:", sorted(changed))
    output = StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=list(report[0]))
    writer.writeheader()
    writer.writerows(report)
    return summary, output.getvalue().encode("utf-8-sig")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--run", type=Path, help="New path inside runs/")
    group.add_argument("--check", type=Path, help="Verify an existing result inside runs/")
    args = parser.parse_args()
    folder = (args.run or args.check).resolve()
    if not folder.is_relative_to(ROOT / "runs") or folder == ROOT / "runs":
        parser.error("Use a subdirectory below runs/")
    cases, plan = cases_and_order()
    if args.run:
        run(folder, cases, plan)
    summary, table = compare(folder, cases, plan)
    metrics_path = folder / "comparison.csv"
    summary_path = folder / "summary.json"
    if args.run:
        with metrics_path.open("xb") as f:
            f.write(table)
        save(summary_path, summary)
    else:
        require(read(summary_path) == summary and metrics_path.read_bytes() == table,
                "Recalculated summary or CSV differs")
    print("Verified", folder)
    for name in ("old", "new"):
        data = summary[name]
        print(name, {k: data[k] for k in ("all", "calls", "early", "early_single", "multi",
                                         "complete_early_multi", "partial", "lead_at_least_ms",
                                         "early_stage", "usage")})
        print("First visible ms:", data["call_timing"]["first_ms"])
    print("Changed:", {k: len(v) for k, v in summary["differences"].items()})
    print("Pending:", summary["pending"])
    print(summary["note"])


if __name__ == "__main__":
    main()
