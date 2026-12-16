"""只读重算历史采样。标准库，不访问模型、网络或 GPU。"""
from argparse import ArgumentParser
from bisect import bisect_left, bisect_right
import csv
import gzip
from hashlib import sha256
import json
from pathlib import Path
from statistics import median

HERE = Path(__file__).resolve().parent
GB4 = 4_000_000_000 / 2**20


def checked(data, digest):
    if sha256(data).hexdigest() != digest:
        raise ValueError("SHA-256 mismatch")
    return data


def table(name, digest):
    raw = checked(gzip.decompress((HERE / name).read_bytes()), digest)
    return list(csv.DictReader(raw.decode("utf-8").splitlines()))


def compare_source(base, group, requests):
    raw = {key: checked((base / group["source"] / key).read_bytes(), digest)
           for key, digest in group["source_sha256"].items()}
    run = json.loads(raw["run.json"])
    assert run["complete"]
    cfg = group["config"]
    session = run if group["version"] == "1.4" else run["sessions"][0]
    model = run["model"] if "model" in run else run["models"][0]
    assert session["device"] == cfg["device"] and session["samples"] == cfg["samples"]
    assert all(model[k] == v for k, v in cfg["model"].items())
    assert cfg["buffers_mib"] == (run if "model" in run else model)["buffers_mib"]
    assert all(run[k] == cfg[k] for k in ("providers", "retrieval"))
    assert all(run["files"][k] == v for k, v in cfg["code_sha256"].items())
    for key in raw.keys() - {"run.json"}:
        assert run["results"][key] == group["source_sha256"][key]
    source = [(i, r) for i, r in enumerate(map(json.loads, raw["rows.jsonl"].splitlines()), 1)
              if r["arm"] == group["arm"]]
    assert len({r["id"] for _, r in source}) == 500
    for (i, r), row in zip(source, requests, strict=True):
        end, e = r["frames"][-1], r["engine"]
        assert end["type"] == "done"
        if end["partial"]:
            assert r["audit"]["finish"] == "length"
        assert [int(v) for v in row.values()] == [
            i, r["submitted_ns"], end["received_ns"], e["usage"]["prompt_tokens"] if e else 0,
            e["usage"]["completion_tokens"] if e else 0, int(end["partial"])]


def measure(name, group, original=None):
    sha = group["source_sha256"]
    old = group["version"] == "1.4"
    samples = table(name + ".samples.csv.gz", sha["samples.csv" if old else "part00/samples.csv"])
    requests = table(name + ".requests.csv.gz", group["requests_csv_sha256"])
    if original:
        compare_source(original, group, requests)
    if old:
        stress = json.loads(checked((HERE / (name + ".stress.json")).read_bytes(), sha["stress.json"]))
        assert [(x["prompt"], x["completion"]) for x in stress] == [(3829, 160)] * 2
    if name == "pressure":
        held = checked((HERE / "pressure.holder.jsonl").read_bytes(), sha["holder.jsonl"])
        assert [r["allocated_mib"] for r in map(json.loads, held.splitlines()) if r["phase"] == "ready"] == [8672]
    else:
        assert not any(x["holder"] for x in samples)

    times = [int(x["ns"]) for x in samples]
    gaps = [(b - a) / 1e6 for a, b in zip(times, times[1:])]
    assert len(samples) == group["config"]["samples"] and min(gaps) > 0
    assert len(requests) == 500
    for x in samples:
        for field in ("free", "used", "dedicated", "shared", "budget"):
            x[field] = float(x[field]) if x[field] else None
        assert x["free"] + x["used"] == float(x["total"]) == 16376
        assert x["budget"] == x["free"] + (x["dedicated"] or 0)
    preload = [x["free"] for x in samples if x["stage"] == "preload"]
    assert max(int(x["ns"]) for x in samples if x["stage"] == "preload") < group["config"]["model"]["load_ns"]
    result = dict(preload_n=len(preload), preload_min=min(preload), preload_median=median(preload),
                  preload_max=max(preload), gap_median_ms=median(gaps), gap_max_ms=max(gaps))
    if old:
        active = [x for x in samples if x["stage"] in {
            "preload", "index", "load", "ready", "stress", "boundary", "replay", "recover", "resident"}]
        result.update(active_n=len(active), active_budget_max=max(x["budget"] for x in active),
                      active_free_min=min(x["free"] for x in active))
        if name == "pressure":
            assert all(float(x["held_dedicated"]) >= 8672 for x in active)
            assert result["active_budget_max"] < GB4

    spans, last, skipped, adjacent, max_gap = [], 0, 0, 0, 0
    for r in requests:
        start, end = int(r["submitted_ns"]), int(r["received_ns"])
        assert last < start <= end
        last = end
        if not int(r["prompt_n"]):
            assert not int(r["predicted_n"])
            skipped += 1
            continue
        left, right = bisect_left(times, start), bisect_right(times, end)
        view = samples[left:right]
        assert view and int(r["predicted_n"]) > 0
        if int(r["partial"]):
            assert int(r["predicted_n"]) == group["config"]["model"]["limit"]
        interval = [start, *times[left:right], end]
        max_gap = max(max_gap, max(b - a for a, b in zip(interval, interval[1:])))
        assert 0 < left < right < len(samples)
        adjacent += all(x["dedicated"] and x["budget"] < GB4 for x in samples[left-1:right+1])
        assert all(x["stage"] == ("replay" if old else group["arm"]) and x["dedicated"] and
                   x["shared"] is not None for x in view)
        spans.append((r, view))
    obs = [x for _, view in spans for x in view]
    result.update(generated=len(spans), skipped=skipped, readings=len(obs), adjacent_GB=adjacent,
                  max_request_gap_ms=max_gap / 1e6,
                  partial=sum(int(r["partial"]) for r, _ in spans),
                  free_min=min(x["free"] for x in obs), used_peak=max(x["used"] for x in obs),
                  dedicated_peak=max(x["dedicated"] for x in obs), shared_peak=max(x["shared"] for x in obs),
                  max_prompt=max(int(r["prompt_n"]) for r, _ in spans))
    for suffix, limit in (("GB", GB4), ("GiB", 4096)):
        result["free_" + suffix] = sum(max(x["free"] for x in v) < limit for _, v in spans)
        low = [(r, v) for r, v in spans if max(x["budget"] for x in v) < limit]
        result["budget_" + suffix] = len(low)
        if suffix == "GB" and low:
            result.update(low_partial=sum(int(r["partial"]) for r, _ in low),
                          low_samples_min=min(len(v) for _, v in low),
                          low_budget_max=max(x["budget"] for _, v in low for x in v))
    return result


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--original", type=Path, help="可选，持有完整历史记录时指定原始工程根目录")
    args = parser.parse_args()
    if not __debug__:
        raise SystemExit("Do not use -O")
    groups = json.loads((HERE / "manifest.json").read_bytes())
    assert set(groups) == {"gap27b", "gap27", "p025", "pressure", "normal"}
    for name, group in groups.items():
        print(name, json.dumps(measure(name, group, args.original), ensure_ascii=False))
