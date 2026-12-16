"""Check the paired SSE release evidence offline with the standard library."""
import csv
import gzip
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import verify_stream as s
from evaltools import metrics
from evaltools.capture import require, sha

REPORT = ROOT / "reports/streaming"
MANIFESTS = {
    "old": "ea0d17cf67b74f8da11a5580d9dcc3155bf00d8e50788e742fd05b757406eac8",
    "new": "fefd205e64a71ed057f29817130cad80ef7ee94524211ba8f439dcd60638c20b",
}


def records(folder, common):
    cfg = s.read(folder / "run.json")
    blob = gzip.decompress((folder / "rows.jsonl.gz").read_bytes())
    require(cfg["version"] == folder.name and cfg["complete"] and cfg["arms"] == ["on"]
            and cfg["seed"] == s.capture.SEED and cfg["dataset"] == s.FROZEN.relative_to(ROOT).as_posix()
            and cfg["order"] == "even old first, odd new first"
            and cfg["harness_sha256"] == sha(folder.parent / "compare_stream.py.txt")
            and {k:v for k,v in cfg.items() if k not in {"version", "rows_sha256"}} == common
            and cfg["original_release"] == "9c5f5763de38a751b3ed1c121c6365817238f52d33c489fab62df1739dd17bc3"
            and sha(folder/"run.json") == MANIFESTS[folder.name]
            and cfg["files"][cfg["dataset"]] == sha(s.FROZEN)
            and cfg["baseline_sha256"] == sha(s.REFERENCE / "rows.jsonl")
            and sha256(blob).hexdigest() == cfg["rows_sha256"], "Mismatched streaming archive")
    return [json.loads(row) for row in blob.splitlines()]


def compare(folder):
    cases, plan = s.cases_and_order()
    common = {k:v for k,v in s.read(folder/"new"/"run.json").items() if k not in {"version", "rows_sha256"}}
    model = common["model"]
    require(model["offloaded"] == "25/25" and model["parallel"] == 1 and model["ctx"] == 4096
            and model["kv"] == "f16" and model["device"] == "CUDA0" and model["build"] == 10712
            and common["e5"]["providers"] == ["CPUExecutionProvider"], "Unexpected model configuration")
    original = [r for r in map(json.loads, (s.REFERENCE/"rows.jsonl").read_bytes().splitlines())
                if r["arm"] == "on"]
    votes = metrics.gradebook(s.REFERENCE / "grades.csv")
    rows = []
    arms = {"old": [], "new": []}
    previous_done = 0
    for index, ((key, _), ref, old, new) in enumerate(zip(
            plan, original, records(folder/"old", common), records(folder/"new", common), strict=True)):
        case = cases[key]
        require(ref["id"] == old["id"] == new["id"] == key, "Mismatched pair")
        first, second = (new, old) if index % 2 else (old, new)
        require(previous_done <= first["submitted_ns"] and first["frames"][-1]["received_ns"] <= second["submitted_ns"],
                "Overlapping or out-of-order pair")
        previous_done = second["frames"][-1]["received_ns"]
        pair = dict(id=key, language=case["language"], expected=case["expected_action"],
                    same_answer=old["visible"] == new["visible"],
                    same_action=old["audit"]["action"] == new["audit"]["action"],
                    same_input=old["audit"]["input"] == new["audit"]["input"],
                    same_evidence=old["audit"]["evidence"] == new["audit"]["evidence"],
                    same_prompt=old["prompt_hash"] == new["prompt_hash"],
                    same_usage=(old["engine"] or {}).get("usage") == (new["engine"] or {}).get("usage"))
        for version, row in (("old", old), ("new", new)):
            rec = s.extract(row, case, votes if row["visible"] == ref["visible"] else {})
            require(row["arm"] == "on", "Moderation must remain enabled")
            if rec["early"]:
                require(rec["stage"] in {"sentence","bound"} and row["frames"][0]["text"].strip()
                        and row["audit"]["draft_ns"] <= row["frames"][0]["received_ns"],
                        "Early response not backed by live model content")
            arms[version].append(rec)
            for k in ("correct", "action", "called", "early", "multi", "complete_early_multi",
                      "partial", "stage", "first_ms", "done_ms", "lead_body_ms", "lead_done_ms",
                      "first_to_last_delta_ms", "chunks", "tokens", "hold_reason", "stop_reason"):
                pair[version + "_" + k] = rec[k]
        rows.append(pair)
    require(len(rows) == 500, "Expected 500 pairs")
    totals = {k:s.describe(group) for k, group in arms.items()}
    for version, group in arms.items():
        totals[version]["answer"] = s.scores([r for r,p in zip(group,rows) if p["expected"] == "answer"])
    totals["different"] = {k:[r["id"] for r in rows if not r[k]]
                           for k in rows[0] if k.startswith("same_")}
    shared = [r for r in rows if r["new_called"] and r["old_called"]]
    added = [r for r in shared if r["new_early"] and not r["old_early"]]
    lost = [r for r in shared if not r["new_early"] and r["old_early"]]
    totals["paired"] = {"shared":len(shared), "added":len(added), "lost":len(lost)}
    for label, group in (("shared",shared), ("newly_early",added)):
        for field in ("first_ms", "done_ms"):
            totals["paired"][label+"_"+field] = metrics.stats(
                r["new_"+field] - r["old_"+field] for r in group)
    output = StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    return totals, output.getvalue().encode("utf-8-sig")


if __name__ == "__main__":
    result, table = compare(REPORT)
    require(result == s.read(REPORT / "summary.json") and table == (REPORT/"pairs.csv").read_bytes(),
            "Summary or paired CSV changed")
    for k in ("old", "new"):
        print(k, {field:result[k][field] for field in ("calls", "early", "multi", "complete_early_multi",
              "early_stage", "partial", "all", "answer")})
    print(result["paired"], result["different"])
