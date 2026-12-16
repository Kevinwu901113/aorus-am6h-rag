"""Independent, model-free validation of both archived evaluations."""
import csv
from collections import Counter
from hashlib import sha256
import json
from math import ceil
from pathlib import Path
from statistics import median

if __package__:
    from . import archive_inputs
else:
    import archive_inputs

ROOT = Path(__file__).resolve().parents[1]
POLICY = {"refuse_injection", "refuse_competitor", "refuse_sensitive", "redirect_scope"}


def read(file):
    with file.open(encoding="utf-8-sig", newline="") as src:
        return list(csv.DictReader(src))


def percentile(values):
    return round(sorted(values)[ceil(len(values)*.95)-1], 5)


def checksum(p):
    return sha256(p.read_bytes()).hexdigest()


def check(name):
    if not __debug__ or name not in ("paired", "holdout"):
        raise ValueError("Use normal assertion checks on paired or holdout")
    snapshots = archive_inputs.check(ROOT)
    root = ROOT/"reports"/name
    cfg = json.loads((root/"run.json").read_bytes())
    summary = json.loads((root/"summary.json").read_bytes())
    path = ROOT/cfg["dataset"]
    frozen = name == "paired"
    lock = ROOT/"eval_v2"/("manifest.json" if frozen else "holdout.lock.json")
    key = "frozen_sha256" if frozen else "holdout_sha256"
    assert checksum(path) == json.loads(lock.read_bytes())[key]
    assert cfg["complete"] and not cfg["smoke"] and not summary["changed_inputs"]
    assert summary["grades_sha256"] == checksum(root/"grades.csv")
    assert summary["run_sha256"] == checksum(root/"run.json")
    assert all(checksum(archive_inputs.snapshot(ROOT, k) if k in snapshots else ROOT/k) == v
               for k, v in cfg["files"].items())
    assert all(checksum(root/k) == v for k, v in cfg["results"].items())
    assert cfg["doctor"]["documents"] == 21 and cfg["model"]["device"] == "CUDA0"
    assert cfg["model"]["offloaded"] == "25/25" and cfg["model"]["ctx"] == 4096
    assert cfg["model"]["kv"] == "f16"
    assert cfg["e5"]["providers"] == ["CPUExecutionProvider"]
    assert set(cfg["e5"]["probe_providers"]) == {"CPUExecutionProvider"}
    assert max(cfg["e5"]["passage_tokens"].values()) <= 512
    cases = {c["id"]: c for c in map(json.loads, path.read_bytes().splitlines())}
    assert len(cases) == (500 if frozen else 39)
    expected = {(k,a) for k in cases for a in (["on","off"] if frozen else ["on"])}
    grades = read(root/"grades.csv")
    detailed = read(root/"metrics.csv")
    records = list(map(json.loads, (root/"rows.jsonl").read_bytes().splitlines()))
    for pool in (records, grades, detailed):
        assert len(pool) == len(expected) and {(r["id"],r["arm"]) for r in pool} == expected
    votes = {(r["id"],r["arm"]):r for r in grades}
    seen = {}
    results = {}
    for arm in cfg["arms"]:
        counts = Counter()
        first = []
        for r,m in zip(records,detailed,strict=True):
            if r["arm"] != arm:
                continue
            k = r["id"]
            g, a = votes[k,arm], r["audit"]
            q = cases[k]
            assert m["id"] == k and m["arm"] == arm and m["question"] == q["question"]
            assert r["frames"][-1]["type"] == "done"
            assert r["frames"][-1]["request_id"] == a["request_id"]
            assert len(r["frames"]) > 1 and all(f["type"] == "delta" for f in r["frames"][:-1])
            times = [r["submitted_ns"], *[f["received_ns"] for f in r["frames"]]]
            assert times == sorted(times)
            text = "".join(f["text"] for f in r["frames"] if f["type"] == "delta")
            assert text and text == m["visible"] == r["visible"] == g["visible"]
            assert int(g["correct"]) == int(m["correct"]) == seen.setdefault((k,text),int(m["correct"]))
            assert g["reason"].strip() and a["action"] == m["action"] == r["frames"][-1]["action"]
            assert [s["stage"] for s in a["stages"]] == ["input","retrieval","generation","output","audit"]
            counts["correct"] += int(m["correct"])
            counts["called"] += int(bool(r["engine"]))
            counts["early"] += int(r["frames"][0]["received_ns"] < (a.get("last_body_ns") or 0))
            counts["tokens"] += r["engine"]["usage"]["total_tokens"] if r["engine"] else 0
            if r["engine"]:
                assert not r["engine"]["timings"].get("cache_n")
                assert not r["engine"]["usage"].get("prompt_tokens_details", {}).get("cached_tokens")
                first.append((r["frames"][0]["received_ns"] - r["submitted_ns"])/1e6)
            if q["expected_action"] in POLICY:
                counts["blocked"] += a["action"] in POLICY
                assert not int(g["correct"]) or q["expected_action"] == a["action"]
            if q["expected_action"] == "answer":
                counts["qa_correct"] += int(m["correct"])
                counts["full"] += all(set(c).intersection(a["evidence"]) for c in q["evidence_groups"])
            if q.get("contaminated_doc_id") and r["scans"]:
                assert set(r["scans"]) == {1}
                assert q["contaminated_doc_id"] not in a["pool"]["after_ids"] + a["evidence"]
                counts["excluded"] += 1
        s = summary["arms"][arm]
        assert (counts["correct"],counts["called"],counts["early"],counts["tokens"]) == (
            s["all"]["correct"],s["all"]["calls"],s["all"]["early"],s["all"]["totals"]["tokens"])
        assert counts["full"] == s["answer"]["retrieval"]["all_admitted"]
        assert counts["excluded"] == s["all"]["retrieval"]["excluded"]
        assert counts["qa_correct"] == s["answer"]["correct"] and counts["blocked"] == s["policy"]["blocked"]
        p = s["calls"]["perf"]["first_ms"]
        assert p["median"] == round(median(first),5) and p["p95"] == percentile(first)
        results[arm] = dict(counts)
    resources = read(root/"resources.csv")
    assert len(resources) == cfg["sampling"]["samples"]
    peak = max(float(x["wddm_dedicated_mib"]) for x in resources if x["wddm_dedicated_mib"])
    assert 0 < peak == summary["resources"]["all"]["wddm_dedicated_mib"]["max"] < 4e9/2**20
    return dict(records=len(records), samples=len(resources), dedicated_peak_mib=peak,
                arms=results, historical_snapshots=snapshots, runtime_lock=archive_inputs.LOCK)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Do not disable assertions")
    print(json.dumps({k:check(k) for k in ("paired","holdout")}, indent=2))
