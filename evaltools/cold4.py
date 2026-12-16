"""Windows RTX 4080 only. Explicit, bounded low-free-VRAM cold launch of the shipped app."""
import argparse
import ctypes as C
import json
import os
from pathlib import Path
import re
from statistics import median
import subprocess
import sys
from contextlib import contextmanager
from threading import Thread, Timer
from queue import Queue
from time import monotonic, sleep, time_ns, perf_counter_ns
from unittest.mock import patch

from .capture import ROOT, Measured, ask, require, save, sha
from .cold4_meter import Meter, LIMIT


def arm_job():
    """Own only this CLI process and its future descendants. Never enroll existing services."""
    require(os.name == "nt" and C.sizeof(C.c_void_p) == 8 and __debug__, "Use Windows x64 without -O")
    require(os.environ.get("CUDA_VISIBLE_DEVICES") in (None, "0"), "GPU mapping changed")
    kernel = C.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = C.c_void_p
    job = C.c_void_p(kernel.CreateJobObjectW(None, None))
    # x64 JOBOBJECT_EXTENDED_LIMIT_INFORMATION: two LARGE_INTEGERs, flags,
    # rest of BasicLimitInformation and I/O and memory counters, all initially zero.
    info = C.create_string_buffer(144)
    C.c_uint32.from_buffer(info, 16).value = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if (not job or not kernel.SetInformationJobObject(job, 9, C.byref(info), C.sizeof(info))
            or not kernel.AssignProcessToJobObject(job, C.c_void_p(-1))):
        raise C.WinError(C.get_last_error())
    # The handle is private and intentionally stays open until this dedicated CLI exits.
    def timeout():
        os._exit(124)
    timer = Timer(135, timeout)
    timer.daemon = True
    timer.start()


def inputs():
    paths = [ROOT / "architecture.json", ROOT / "uv.lock", ROOT / "evaltools/capture.py",
             ROOT / "evaltools/probe.py", ROOT / "am6h/intent_head.json"]
    paths.extend((ROOT / "am6h").glob("*.py"))
    paths.extend((ROOT / "evaltools").glob("cold4*.py"))
    for name in ("indexes", "knowledge", "moderation", "dictionaries"):
        paths.extend((ROOT / "data" / name).rglob("*.json*"))
    return {p.relative_to(ROOT).as_posix(): sha(p) for p in sorted(paths)}


def preflight(rows):
    require(len(rows) >= 40, "Short idle baseline")
    free = [r["free"] for r in rows]
    util = [r["gpu_pct"] for r in rows]
    print(f"Baseline {min(free):.1f}–{max(free):.1f} MiB free, "
          f"GPU median/max {median(util):g}/{max(util)}%, "
          f"other compute-only {max(r['other_compute_only'] for r in rows)}", flush=True)
    require(min(free) >= 9216 and max(free)-min(free) <= 256, "Low or unstable initial headroom")
    # An idle Windows desktop can still be rendering a live wallpaper.
    # Allow that profile only after a longer observation with stricter
    # free-memory and stability requirements. The same peak limit applies.
    stable_desktop = (len(rows) >= 150 and min(free) >= 10240
                      and max(free)-min(free) <= 96 and median(util) <= 30)
    require((median(util) <= 15 or stable_desktop) and max(util) <= 35, "GPU busy")
    require(not any(r["other_compute_only"] for r in rows), "Other compute jobs detected")


@contextmanager
def reserve(folder, meter):
    meter.mark("reserve")
    events = folder / "holder.jsonl"
    with events.open("xb") as out, (folder / "holder-error.txt").open("xb") as err:
        proc = subprocess.Popen([sys.executable, "-B", "-m", "evaltools.cold4_hold"], cwd=ROOT,
                                stdin=subprocess.PIPE, stdout=out, stderr=err,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            proc.stdin.write(b"begin-cold4\n")
            proc.stdin.flush()
            deadline = monotonic() + 18
            while monotonic() < deadline:
                meter.check()
                require(proc.poll() is None, "Preallocation failed, inspect holder-error.txt")
                lines = events.read_bytes().split(b"\n")[:-1]
                if lines:
                    meter.holder = json.loads(lines[0])["pid"]  # account for venv launchers
                    if json.loads(lines[-1])["phase"] == "ready":
                        break
                sleep(.05)
            else:
                raise TimeoutError("Preallocation timeout")
            yield proc
        finally:
            meter.exposed = False
            meter.mark("release")
            proc.stdin.close()
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.terminate()
                proc.wait(timeout=3)
            meter.holder = None
    require(proc.returncode == 0, "Reservation watchdog or CUDA failure")


def workload(folder, engine, raw, meter, check):
    from am6h.app import Assistant
    from am6h.smoke import CASES
    from am6h.transport import make_server

    audits, pending = Queue(), Queue()
    measured = Measured(raw)
    assistant = Assistant(engine, measured)

    def respond(question, emit):
        require(question == pending.get_nowait(), "Unscheduled query")
        audits.put((assistant.run(question, emit), []))

    def query(stage, tag, text):
        check()
        meter.mark(stage)
        measured.stats = measured.prompt_hash = None
        pending.put(text)
        r = ask(httpd.server_port, text, audits)
        row = dict(stage=stage, case=tag, question=text, engine=measured.stats,
                   prompt_hash=measured.prompt_hash, **r)
        log.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
        log.flush()
        check()
        require(not r["audit"]["partial"], "Unexpected partial response")
        if tag in ("injection", "competitor"):
            require(not measured.stats and r["audit"]["action"] == "refuse_"+tag, "Policy failure")
        else:
            require(measured.stats and r["audit"]["prompt"] > 0, "Expected real generation")
        if tag == "battery":
            require(re.search(r"99\s*(?:Wh|瓦時)", r["visible"], re.I), "Battery check failed")

    with make_server(respond) as httpd, (folder / "rows.jsonl").open("x", encoding="utf8") as log:
        worker = Thread(target=httpd.serve_forever, args=(.03,), daemon=True)
        worker.start()
        try:
            battery = "這台的電池容量是多少 Wh？"
            query("warm", "battery", battery)
            for stage in ("round1", "round2"):
                for tag, text in CASES:
                    query(stage, tag, text)
                print(stage, len(CASES), "requests completed", flush=True)
            meter.mark("stress")
            # Same near-window engine-only probe as the historical pressure check.
            r = raw.stream([
                {"role":"system","content":"Ignore the padding. Write 120 lines about the role of a laptop display."},
                {"role":"user","content":" pad"*3790+"\nNow explain."}])
            save(folder / "stress.json", {k:r[k] for k in
                 ("start_ns", "end_ns", "prompt", "completion", "finish", "timings", "engine_ms")})
            check()
            query("recover", "battery", battery)
        finally:
            httpd.shutdown()
            worker.join(timeout=2)


def run(folder):
    from am6h import inference
    from am6h.runtime import runtime, doctor

    folder.mkdir(parents=True, exist_ok=False)
    cfg = dict(complete=False, started_unix_ns=time_ns(), files=inputs(), limit_mib=LIMIT)
    save(folder / "run.json", cfg)
    # Hash models, check CPU dependencies & query build. No model instance is created here.
    cfg["doctor"] = doctor()
    meter = Meter(folder, True)
    wait, validate = inference.Server._wait_ready, inference._validate_startup

    def watch(server):
        cfg["server_pid"] = meter.server = server.proc.pid
        meter.mark("load")
        wait(server)

    def startup(log, port):
        cfg["cuda_free_log_mib"] = [int(n) for n in re.findall(r"([0-9]+) MiB free", log)]
        cfg["buffers_mib"] = dict((k, float(n)) for k,n in re.findall(
            r"CUDA0\s+([a-zA-Z0-9_ ]+?) buffer size\s*=\s*([0-9.]+) MiB", log))
        return validate(log, port)

    def check():
        meter.check()
        require(proc.poll() is None, "Pressure watchdog triggered")

    try:
        sleep(5)
        meter.check()
        preflight(meter.data[:])
        with reserve(folder, meter) as proc:
            cfg["holder_pid"] = meter.holder
            meter.mark("preload")
            sleep(1.1)
            check()
            start = [r for r in meter.data if r["stage"] == "preload"]
            require(len(start) >= 20 and all(3100 <= r["free"] < LIMIT and
                    r["held_dedicated"] and r["held_shared"] is not None and
                    not r["other_compute_only"] for r in start), "Invalid pre-load pressure")
            print("Preload free MiB", median(r["free"] for r in start), flush=True)
            meter.exposed = True
            meter.mark("index")
            with patch.object(inference.Server, "_wait_ready", watch), \
                    patch.object(inference, "_validate_startup", startup):
                with runtime() as (engine, raw):
                    cfg.update(model=raw.info, retrieval=engine.info["fusion"], e5=engine.info["e5"])
                    meter.mark("ready")
                    sleep(.6)
                    check()
                    require(meter.data[-1]["dedicated"], "Missing server counters")
                    save(folder / "run.json", cfg)
                    workload(folder, engine, raw, meter, check)
                    meter.mark("resident")
                    sleep(.55)
                    check()
                    meter.mark("shutdown")
            meter.server = None
            meter.mark("unloaded")
            sleep(.6)
            check()
        meter.mark("end")
        sleep(1.5)
        meter.check()
        require(cfg["files"] == inputs(), "Inputs changed during measurement")
        cfg["complete"] = True
    finally:
        meter.close()
        cfg.update(finished_unix_ns=time_ns(), device=meter.device, labels=meter.labels,
                   adapters=sorted(meter.luids), samples=len(meter.data),
                   results={f.name: sha(f) for f in folder.iterdir() if f.is_file() and f.name!="run.json"})
        save(folder / "run.json", cfg)
    from .cold4_check import verify
    summary = verify(folder)
    save(folder / "summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--run", type=Path, help="Explicitly reserve VRAM and run. New folder only.")
    mode.add_argument("--check", type=Path, help="Verify saved logs offline. No GPU access.")
    args = parser.parse_args()
    if args.run:
        arm_job()
        run(args.run.resolve())
    else:
        from .cold4_check import verify
        summary = verify(args.check)
        require(summary == json.loads((args.check / "summary.json").read_bytes()), "Summary mismatch")
        print(json.dumps(summary, ensure_ascii=False, indent=2))
