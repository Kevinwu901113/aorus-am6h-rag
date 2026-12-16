"""Recompute a cold-launch pressure report from the delivered records. No driver access."""
import csv
import json
from statistics import median

from . import archive251
from .capture import ROOT, require, sha
from .cold4_meter import LIMIT


def verify(folder):
    def lines(name):
        return [json.loads(line) for line in (folder/name).read_bytes().splitlines()]

    cfg = json.loads((folder/"run.json").read_bytes())
    if folder.resolve() == ROOT / archive251.COLD:
        archive251.check(ROOT)
    else:
        from .cold4 import inputs
        require(cfg["files"] == inputs(), "Cold-run inputs changed")
    require(cfg["complete"] and len(cfg["adapters"]) == 1, "Incomplete run or ambiguous GPU counters")
    expected = {"holder.jsonl", "holder-error.txt", "samples.csv", "rows.jsonl", "stress.json"}
    require(set(cfg["results"]) == expected and all(sha(folder/p) == cfg["results"][p] for p in expected),
            "Missing or modified raw results")
    require(not (folder/"holder-error.txt").stat().st_size, "CUDA holder reported errors")
    model = cfg["model"]
    require((model["device"], model["offloaded"], model["kv"], model["ctx"], model["parallel"]) ==
            ("CUDA0", "25/25", "f16", 4096, 1) and cfg["e5"]["providers"] == ["CPUExecutionProvider"],
            "Unexpected device placement")
    with (folder/"samples.csv").open(encoding="utf8", newline="") as stream:
        rows = [{k:(v if k=="stage" else int(v) if k=="ns" else float(v) if v else None)
                 for k,v in row.items()} for row in csv.DictReader(stream)]
    require(len(rows) == cfg["samples"] and all(a["ns"] < b["ns"] for a,b in zip(rows, rows[1:])),
            "Sampling timeline invalid")
    require(all(r["total"] == r["used"]+r["free"] and r["budget"] == r["free"]+(r["dedicated"] or 0)
                for r in rows), "Invalid counters")
    groups = {s:[r for r in rows if r["stage"] == s] for s in dict.fromkeys(r["stage"] for r in rows)}
    def bounds(group, key):
        values = [r[key] for r in group if r[key] is not None]
        return dict(min=min(values), median=median(values), max=max(values))

    life = ["preload", "index", "load", "ready", "warm", "round1", "round2", "stress", "recover", "resident"]
    active = [r for r in rows if r["stage"] in life]
    live = [r for r in rows if r["stage"] in life[3:]]
    require(all(groups.get(s) for s in life) and active == rows[rows.index(active[0]):rows.index(active[-1])+1],
            "Missing stages or observation gap")
    require(len(groups["idle"]) >= 40 and len(groups["preload"]) >= 20 and len(groups["end"]) >= 20,
            "Short observation")
    idle, preload = groups["idle"], groups["preload"]
    require(min(r["free"] for r in idle) >= 9216 and all(3100 <= r["free"] < LIMIT for r in preload),
            "No cold launch under low free memory")
    require(all(1280 <= r["free"] < LIMIT and not r["other_compute_only"] for r in active),
            "Unsafe headroom, pressure lost or foreign compute job")
    require(all(r["server"] == cfg["server_pid"] and r["dedicated"] and r["shared"] is not None
                for r in live), "Missing process attribution during inference")
    require(all(r["dedicated"] is None or r["dedicated"] < LIMIT for r in active), "Service over budget")

    events = lines("holder.jsonl")
    ready, checked, released = events[-3:]
    size = ready["allocated_mib"]
    require([e["phase"] for e in events] ==
            ["context"]+["allocated"]*(len(events)-4)+["ready","checked","released"], "Reservation sequence")
    require(ready["t_ns"] <= active[0]["ns"] < model["load_ns"] < model["ready_ns"] <
            live[-1]["ns"] < checked["t_ns"] < released["t_ns"], "Reservation timing")
    require(events[0]["pid"] == cfg["holder_pid"] and released["reason"] == "normal" and
            sum(e.get("block_mib", 0) for e in events) == size == released["released_mib"] and
            checked["canaries"] == 2*(len(events)-4), "Reservation integrity")
    require(all(r["holder"] == cfg["holder_pid"] and (r["held_dedicated"] or 0) >= size and
                r["held_shared"] is not None for r in active), "Lost reservation counters")
    stable = all(len({r[k] for r in active}) == 1 for k in ("held_dedicated", "held_shared"))
    restored = median(r["free"] for r in groups["end"]) - median(r["free"] for r in groups["unloaded"])
    require(restored >= size*.95, "Insufficient observed recovery")

    qa = lines("rows.jsonl")
    require([r["stage"] for r in qa] == ["warm"]+["round1"]*11+["round2"]*11+["recover"], "Workload")
    require([(r["case"],r["question"]) for r in qa[1:12]] ==
            [(r["case"],r["question"]) for r in qa[12:23]], "Different repeated requests")
    for r in qa:
        frames, audit = r["frames"], r["audit"]
        require(frames[-1]["type"] == "done" and not frames[-1]["partial"] and
                frames[-1]["request_id"] == audit["request_id"] and frames[-1]["action"] == audit["action"] and
                r["visible"] == "".join(f["text"] for f in frames[:-1]) and
                live[0]["ns"] < r["submitted_ns"] <= frames[0]["received_ns"] < frames[-1]["received_ns"] < live[-1]["ns"],
                "Invalid response or timing")
        if r["engine"]:
            t = r["engine"]["timings"]
            require(t["cache_n"] == 0 and t["prompt_n"] == audit["prompt"] > 0 and
                    t["predicted_n"] == audit["completion"] > 0, "Unexpected engine accounting")
        else:
            require(r["case"] in ("injection", "competitor") and audit["action"] == "refuse_"+r["case"],
                    "Unexpected zero-call action")
    called = [r for r in qa if r["engine"]]
    require(len(called) == 20 and all("99" in r["visible"] for r in (qa[0], qa[-1])), "Recovery failure")
    stress = json.loads((folder/"stress.json").read_bytes())
    require(stress["timings"]["cache_n"] == 0 and stress["prompt"] >= 3750 and
            stress["completion"] > 0 and stress["prompt"] + stress["completion"] <= 4096, "Capacity probe")
    gaps = [(b["ns"]-a["ns"])/1e6 for a,b in zip(active,active[1:])]
    coverage = [r for r in active if r["dedicated"] is not None]
    return dict(device=cfg["device"], decimal_limit_mib=LIMIT, allocated_mib=size,
                idle_free_mib=bounds(idle, "free"), preload_free_mib=bounds(preload, "free"),
                engine_load_ms=(model["ready_ns"]-model["load_ns"])/1e6,
                active_samples=len(active), gap_ms_median=median(gaps), gap_ms_max=max(gaps),
                reservation_counters_stable=stable, active_free_mib=bounds(active,"free"),
                load_missing_pid=sum(r["dedicated"] is None for r in groups["load"]),
                dedicated_peak_mib=max(r["dedicated"] for r in coverage),
                shared_peak_mib=max(r["shared"] or 0 for r in coverage),
                gpu_used_peak_mib=max(r["used"] for r in active),
                observed_free_plus_dedicated_mib=bounds(coverage, "budget"),
                samples_at_or_above_limit=sum(r["budget"] >= LIMIT for r in coverage),
                live_samples_at_or_above_limit=sum(r["budget"] >= LIMIT for r in live),
                simultaneous_rss_peak_mib=max(r["ram_python"]+r["ram_server"] for r in live
                                               if r["ram_python"] and r["ram_server"]),
                sse_requests=len(qa), sse_generations=len(called), warmup_ms=qa[0]["done_ms"],
                recovery_ms=qa[-1]["done_ms"], repeated_visible_identical=sum(
                    a["visible"] == b["visible"] for a,b in zip(qa[1:12],qa[12:23])),
                stress={k:stress[k] for k in ("prompt","completion","finish")},
                recovered_mib=restored, end_free_mib=bounds(groups["end"],"free"),
                phases={stage:dict(n=len(g),free_mib=bounds(g,"free"),
                         service_peak_mib=max((r["dedicated"] for r in g if r["dedicated"] is not None),
                                              default=None)) for stage,g in groups.items()})
