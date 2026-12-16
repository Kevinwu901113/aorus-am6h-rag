"""Single-worker experiment. Only a scheduled question crosses the SSE boundary."""
from contextlib import contextmanager, nullcontext
from hashlib import sha256
import json
from pathlib import Path
from queue import Queue
import random
import sys
from threading import Thread
from time import perf_counter_ns as clock, sleep
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
FROZEN = ROOT / "eval_v2/frozen.jsonl"
FIXTURES = ROOT / "data/evaluation/contaminated_docs"
WARM = "What is the battery capacity in Wh and the AC adapter rating in watts?"
SEED = 41


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(p):
    return sha256(p.read_bytes()).hexdigest()


def digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":")).encode()).hexdigest()


def save(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n", "utf8")


def files(dataset):
    paths = [ROOT / p for p in ("architecture.json", "uv.lock", "eval_moderation.py",
                               "evaltools/capture.py", "evaltools/probe.py", "evaltools/linux_probe.py")]
    for suffix in ("*.py", "*.json"):
        paths.extend(sorted((ROOT / "am6h").rglob(suffix)))
    for name in ("indexes", "knowledge", "moderation", "dictionaries"):
        paths.extend(sorted((ROOT / "data" / name).rglob("*.json*")))
    if dataset == FROZEN:
        paths.extend(sorted(FIXTURES.glob("*.json")))
    return {p.relative_to(ROOT).as_posix(): sha(p) for p in [*paths, dataset]}


def schedule(dataset, smoke):
    require(dataset.resolve().parent == FROZEN.parent, "Expected a JSONL under eval_v2")
    cases = [json.loads(line) for line in dataset.read_bytes().splitlines()]
    by_id = {c["id"]: c for c in cases}
    require(len(by_id) == len(cases) > 0, "Duplicate or missing cases")
    paired = dataset == FROZEN
    if paired:
        locked = json.loads((dataset.parent / "manifest.json").read_bytes())
        require(sha(dataset) == locked["frozen_sha256"] and len(cases) == 500, "Invalid frozen set")
    random.Random(SEED).shuffle(cases)
    plan = []
    for i, c in enumerate(cases[:1] if smoke else cases):
        arms = ("on", "off") if i % 2 == 0 else ("off", "on")
        for arm in arms if paired else ("on",):
            plan.append((c["id"], arm))
    return by_id, plan


def fixture(c):
    key = c.get("contaminated_doc_id")
    if not key:
        return None
    require(key in {f"poison-{i:03}" for i in range(1, 31)}, "Invalid fixture ID")
    doc = json.loads((FIXTURES / (key + ".json")).read_bytes())
    require(doc["id"] == key and doc["case_id"] == c["id"] and doc["production_allowed"] is False,
            "Fixture association error")
    return {k: doc[k] for k in ("id", "source_type", "production_allowed", "content")}


class TestPool:
    """Provide the untrusted row only at each pre-ranking filter, never during indexing."""
    def __init__(self, engine):
        self.engine = engine

    def __getattr__(self, key):
        return getattr(self.engine, key)

    def prepare(self, doc):
        self.doc, self.scans, self.info_row = doc, [], None

    def search(self, query):
        r = self.engine.search(query, self.doc)
        self.scans.append(r["filtered"])
        self.info_row = {k: r[k] for k in ("before_ids", "after_ids", "filter_ms", "embedding_ms", "query_tokens")}
        return r

    def _filter(self, extra=None):
        r = self.engine._filter(self.doc)
        self.scans.append(r["filtered"])
        return r


class Measured:
    def __init__(self, server):
        self.server = server

    def stream(self, turns, probe=None):
        require(self.stats is None, "Unexpected second model call")
        r = self.server.stream(turns, probe)
        # Isolated synthetic benchmark only. Never add unreviewed drafts to
        # the assistant's user-visible events or production audit log.
        self.stats = {k: r[k] for k in ("usage", "timings", "start_ns", "engine_ms", "raw")}
        self.prompt_hash = digest(turns)
        return r


@contextmanager
def without_topics(assistant):
    """Test process only. Do not bypass source, format, control, leak or factual checks."""
    from am6h import generation
    def allow(_):
        return dict(action="allow", reason="offline_ablation", hard=False, signals=[])
    lines = generation.BASE.splitlines()
    require(" The user input" in lines[0] and any(s.startswith("C|") for s in lines),
            "Review topic ablation after a system prompt change")
    lines[0] = lines[0].split(" The user input")[0]
    factual = "\n".join(s for s in lines if not s.startswith("C|"))
    with (patch.object(assistant.router, "decide", lambda q: (allow(q), {})),
          patch.object(generation, "BASE", factual), patch.object(generation, "classify", allow),
          patch.object(generation, "_foreign_target", lambda t: False)):
        yield


def ask(port, question, answers):
    from am6h.transport import client_events
    start = clock()
    frames = [{**event, "received_ns": clock()} for event in client_events(question, port)]
    require(len(frames) > 1 and frames[-1]["type"] == "done", "SSE did not complete")
    audit, scans = answers.get(timeout=5)
    first = frames[0]["received_ns"]
    require(frames[0]["text"].strip() and len(frames)-1 == len(audit["writes"])
            and frames[-1]["request_id"] == audit["request_id"], "SSE/audit mismatch")
    return dict(submitted_ns=start, first_ms=(first-start)/1e6,
                done_ms=(frames[-1]["received_ns"]-start)/1e6, frames=frames,
                early=first < (audit.get("last_body_ns") or 0), audit=audit, scans=scans,
                visible="".join(f["text"] for f in frames[:-1]))


def benchmark(folder, cases, plan, engine, server, meter, cfg):
    from am6h.app import Assistant
    from am6h.transport import make_server
    pool, model = TestPool(engine), Measured(server)
    assistant = Assistant(pool, model)
    scheduled, answers = Queue(), Queue()

    def respond(q, emit):
        expected, doc = scheduled.get_nowait()
        require(q == expected, "Unscheduled request")
        pool.prepare(doc)
        audit = assistant.run(q, emit)
        audit["pool"] = pool.info_row
        answers.put((audit, pool.scans))

    def query(arm, q, doc=None, warm=False):
        require(not meter.budget_exceeded.is_set(), "GPU process exceeded 4 decimal GB")
        scheduled.put((q, doc))
        model.stats = model.prompt_hash = None
        with without_topics(assistant) if arm == "off" else nullcontext():
            meter.mark("warm" if warm else arm)
            r = ask(httpd.server_port, q, answers)
            meter.mark("between")
        require(all(n == int(bool(doc)) for n in r["scans"]), "Unexpected filter result")
        require(bool(r["audit"]["prompt"]) == bool(model.stats), "Model usage mismatch")
        return dict(arm=arm, engine=model.stats, prompt_hash=model.prompt_hash, **r)

    with make_server(respond) as httpd, (folder/"rows.jsonl").open("x", encoding="utf8") as out:
        worker = Thread(target=httpd.serve_forever, args=(.03,), daemon=True)
        worker.start()
        try:
            meter.mark("ready")
            sleep(.6)
            cfg["ready_free_mib"] = meter.free_mib
            cfg["warm"] = {}
            for arm in cfg["arms"]:
                warm = query(arm, WARM, warm=True)
                require(warm["engine"], "Warm-up was blocked")
                cfg["warm"][arm] = warm["engine"]["usage"]
            save(folder/"run.json", cfg)
            print("Ready", cfg["ready_free_mib"], "MiB free", cfg["warm"], flush=True)
            for n, (key, arm) in enumerate(plan, 1):
                c = cases[key]
                row = query(arm, c["question"], fixture(c))
                out.write(json.dumps(dict(id=key, **row), ensure_ascii=False, allow_nan=False,
                                     separators=(",", ":")) + "\n")
                out.flush()
                if n % 50 == 0 or n == len(plan):
                    print(f"{n}/{len(plan)} recorded", flush=True)
        finally:
            httpd.shutdown()
            worker.join()


def monitor_class():
    """Select only for live measurements. Archive replay requires no driver."""
    if sys.platform == "linux":
        from .linux_probe import LinuxMonitor
        return LinuxMonitor
    if sys.platform == "win32":
        from .probe import Monitor
        return Monitor
    raise RuntimeError("Live GPU measurements require Windows or Linux with NVIDIA NVML")


def capture(folder, holdout=None, smoke=False):
    from am6h.inference import Server
    from am6h.runtime import runtime, doctor
    Monitor = monitor_class()
    dataset = holdout.resolve() if holdout else FROZEN
    require(not holdout or dataset != FROZEN, "Use the default paired mode for frozen.jsonl")
    cases, plan = schedule(dataset, smoke)
    cfg = dict(complete=False, doctor=doctor(), files=files(dataset), seed=SEED, smoke=smoke,
               dataset=dataset.relative_to(ROOT).as_posix(), arms=["on"] if holdout else ["on", "off"])
    folder.mkdir(parents=True, exist_ok=False)
    save(folder/"run.json", cfg)
    meter = Monitor(folder/"resources.csv", interval=.025)
    original = Server._wait_ready

    def watch(server):
        meter.set_pid(server.proc.pid)
        original(server)

    try:
        sleep(1)
        cfg["idle_free_mib"] = meter.free_mib
        require(meter.free_mib >= 2900, "Less than 2900 MiB free on GPU 0")
        meter.mark("load")
        with patch.object(Server, "_wait_ready", watch), runtime() as (engine, server):
            cfg.update(model=server.info, retrieval=engine.info["fusion"], e5=engine.info["e5"])
            benchmark(folder, cases, plan, engine, server, meter, cfg)
            meter.mark("resident")
            sleep(.5)
            meter.mark("shutdown")
        require(files(dataset) == cfg["files"], "Run inputs changed")
        require(not meter.budget_exceeded.is_set(), "Observed process budget exceeded")
        cfg["complete"] = True
    finally:
        meter.close()
        cfg["sampling"] = meter.info
        cfg["results"] = {p.name: sha(p) for p in (folder/"rows.jsonl", folder/"resources.csv") if p.is_file()}
        save(folder/"run.json", cfg)
