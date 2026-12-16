"""Prepare the assistant or run release checks on Windows and Linux.

Use --download --prepare-only for initial installation, --installed --live-only
for 11 smoke checks and --installed --review for the original combined review.
"""
import argparse
import csv
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
from time import perf_counter
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]


def run(*args, quiet=False):
    print("+ python", *args, flush=True)
    # Use precisely the interpreter selected by uv. Keep evaluation out of the app.
    result = subprocess.run([sys.executable, "-B", "-X", "utf8", *args], cwd=ROOT,
                            env=dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1"),
                            check=True, stdout=subprocess.PIPE if quiet else None,
                            encoding="utf-8")
    if quiet:
        return json.loads(result.stdout)


def load(path):
    return json.loads(path.read_bytes())


def review_holdout(folder):
    """Join approved grades only AFTER capture. The scorer keys on ID + exact visible text."""
    old = ROOT / "reports/holdout"
    previous, current = (load(f / "run.json") for f in (old, folder))
    dataset = "eval_v2/holdout.jsonl"
    if (not current["complete"] or current["smoke"] or previous["dataset"] != dataset
            or current["dataset"] != dataset or previous["files"][dataset] != current["files"][dataset]):
        raise ValueError("Refusing to apply grades to a different or incomplete dataset")
    if load(folder / "summary.json")["changed_inputs"]:
        raise ValueError("Recorded inputs have changed")
    with (folder / "grades.csv").open("x", newline="", encoding="utf8") as out:
        fields = ["id", "arm", "visible", "correct", "reason", "source"]
        writer = csv.DictWriter(out, fieldnames=fields)
        writer.writeheader()
        sources = [old / "grades.csv", ROOT / "reports/compatibility/extra_grades.csv"]
        revised = ROOT / "reports/revision/holdout"
        if (revised / "grades.csv").is_file():
            revision = load(revised / "run.json")
            if revision["dataset"] == dataset and revision["files"][dataset] == current["files"][dataset]:
                sources.append(revised / "grades.csv")
        for path in sources:
            with path.open(encoding="utf-8-sig", newline="") as src:
                writer.writerows(csv.DictReader(src))
    run("eval_moderation.py", "--check", str(folder), "--write")
    data = load(folder / "summary.json")
    if data["changed_inputs"]:
        raise ValueError("Holdout inputs drifted during replay")
    arm = data["arms"]["on"]
    group = arm["all"]
    print("39 questions | correct", group["correct"], "| pending", group["pending"],
          "| accuracy", group["accuracy"], "| model calls", group["calls"], flush=True)
    if group["pending"]:
        print("Review these new answers before reporting accuracy:", arm["diagnostics"]["pending_review"])
    return {"correct": group["correct"], "pending": group["pending"], "accuracy": group["accuracy"],
            "calls": group["calls"], "first_ms": arm["calls"]["perf"]["first_ms"],
            "tps": arm["calls"]["perf"]["tps"], "tokens": group["totals"]["tokens"],
            "peaks_mib": {k: v.get("max") for k, v in data["resources"]["all"].items()
                          if k in ("wddm_dedicated_mib", "nvml_process_mib", "used_mib", "rss_mib")}}


def install():
    run("scripts/setup_runtime.py", "--download")
    run("-m", "am6h", "prepare", "--download")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--download", action="store_true", help="Install pinned binaries and models")
    mode.add_argument("--installed", action="store_true", help="Use installed files without downloading")
    parser.add_argument("--prepare-only", action="store_true",
                        help="With --download, install files and exit without loading a model or reading reports")
    parser.add_argument("--live-only", action="store_true",
                        help="Skip historical replay and archive tests; keep live checks and any requested review")
    parser.add_argument("--review", action="store_true", help="Include tests, one ON/OFF pair and 39 questions")
    parser.add_argument("--out", type=Path, help="New directory below runs/, otherwise generated")
    args = parser.parse_args()
    start = perf_counter()
    if not __debug__:
        parser.error("Python -O is not supported")
    if args.prepare_only:
        if not args.download or args.live_only or args.review or args.out:
            parser.error("Use --download --prepare-only without check or output options")
        install()
        print("Installation complete. Run: uv run --offline --frozen am6h chat --timing")
        return
    folder = (args.out or ROOT / "runs" / ("review-" + uuid4().hex[:12])).resolve()
    if folder == (ROOT / "runs").resolve() or not folder.is_relative_to((ROOT / "runs").resolve()):
        parser.error("Choose a new subdirectory of runs/")
    folder.mkdir(parents=True, exist_ok=False)
    print("Results:", folder, flush=True)
    record = {"utc": datetime.now(timezone.utc).isoformat(), "platform": sys.platform,
              "python": sys.version.split()[0]}
    if not args.live_only:
        run("scripts/check_conservative.py")
        run("eval_moderation.py", "--check", "reports/conservative/paired")
        archive = run("-m", "evaltools.verify_archive", quiet=True)
        record["historical_rows"] = {k: r["metrics_rows_matched"] for k, r in archive.items()}
        print("Historical replay:", record["historical_rows"], flush=True)
    if args.download:
        install()
    record["doctor"] = run("-m", "am6h", "doctor", quiet=True)
    print("Environment:", record["doctor"], flush=True)
    print("Loading CUDA, warming up with one question, then checking 11 requests. "
          "The first response on a new T4 may take several minutes.", flush=True)
    smoke = folder / "smoke.json"
    before = perf_counter()
    run("-m", "am6h", "smoke", "--out", str(smoke))
    record["smoke_seconds"] = round(perf_counter() - before, 3)
    record["smoke"] = run("-m", "am6h", "check", str(smoke), quiet=True)["all"]
    info = load(smoke)
    record["gpu"] = {k: info["model"][k] for k in ("build", "device", "offloaded", "kv", "ctx")}
    record["embedding"] = info["provider"]
    record["warmup"] = info["warmup"]
    if record["smoke"]["n"] != 11 or record["smoke"]["partial"] or not record["smoke"]["early"]:
        raise ValueError("Incomplete smoke checks")
    if args.review:
        run("scripts/validate_data.py")
        run("scripts/test_data.py")
        run("-m", "am6h", "test")
        suites = ["evaltools.test_metrics", "evaltools.test_linux_probe"]
        if not args.live_only:
            suites.append("evaltools.test_archive_inputs")
        run("-m", "unittest", *suites)
        run("eval_moderation.py", "--run", str(folder / "pair"), "--smoke")
        run("eval_moderation.py", "--run", str(folder / "holdout"),
            "--holdout", "eval_v2/holdout.jsonl")
        record["holdout"] = review_holdout(folder / "holdout")
    record["elapsed_seconds"] = round(perf_counter() - start, 3)
    result = json.dumps(record, ensure_ascii=False, indent=2)
    (folder / "review.json").write_text(result + "\n", "utf-8")
    print(result, "\nResults:", folder, flush=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f"Review stopped: {exc}") from exc
