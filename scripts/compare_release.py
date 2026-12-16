"""Offline 2.5 vs revision comparison. Run from the delivery root after starting capture.

  python scripts/compare_release.py --prepare      # may repeat during capture
  python scripts/compare_release.py --finalize     # complete runs and reviews only

Review only reports/revision/review/pending.jsonl. Place UTF-8 tab-separated
blind_id, correct (0/1), reason files under reports/revision/review/votes/*.tsv.
Use the frozen rubric, do not grade by substring. Each distinct ID + complete
visible answer receives exactly one judgement. Policy decisions use replay.
Both modes accept --suite paired or --suite holdout. No inference or network.
"""
import argparse
from collections import Counter
import csv
import io
import json
from pathlib import Path
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from evaltools import metrics as M
from evaltools.capture import digest, require, schedule, sha, SEED

OUT = ROOT / "reports/revision"
REVIEW = OUT / "review"
DATA = {"paired": "eval_v2/frozen.jsonl", "holdout": "eval_v2/holdout.jsonl"}
VOTE = ["blind_id", "correct", "reason"]
GRADE = ["id", "arm", "visible", "correct", "reason", "source"]
TIMED = ("first_ms", "done_ms", "engine_ms", "draft_ms", "tps", "input_ms", "final_review_ms",
         "prompt", "completion", "tokens")


def load(path):
    return json.loads(path.read_bytes())


def write(path, text, *, preserve=False):
    require(path.resolve().is_relative_to(OUT.resolve()), "Outside the revision report")
    buf = text.encode("utf8")
    if path.exists():
        if path.read_bytes() == buf:
            return
        require(not preserve, f"Existing file differs, review first: {path}")
    temp = path.with_name("." + uuid4().hex + ".tmp")
    temp.write_bytes(buf)
    temp.replace(path)


def table(rows, header, sep=","):
    s = io.StringIO(newline="")
    writer = csv.DictWriter(s, fieldnames=header, delimiter=sep)
    writer.writeheader()
    writer.writerows(rows)
    return "\ufeff" + s.getvalue()


def csv_rows(path, sep=","):
    with path.open(encoding="utf-8-sig", newline="") as src:
        reader = csv.DictReader(src, delimiter=sep, strict=True)
        if sep == "\t":
            require(reader.fieldnames == VOTE, f"{path.name} requires tab-separated {VOTE}")
        yield from reader


def votes():
    result = {}
    for path in sorted((REVIEW / "votes").glob("*.tsv")):
        for r in csv_rows(path, "\t"):
            require(None not in r and None not in r.values(), f"Malformed row in {path.name}")
            key, score, reason = (r[k].strip() for k in VOTE)
            if not score and not reason:
                continue
            require(key and score in {"0","1"} and reason, f"Incomplete vote {key} in {path.name}")
            require(key not in result or result[key][0] == int(score), f"Conflicting votes for {key}")
            if key in result:
                prior = result[key][1]
                reason = prior if prior == reason else prior + " / " + reason
            result[key] = (int(score), reason)
    return result


def rows(folder, name, cases, plan, *, partial=False):
    cfg = load(folder / "run.json")
    dataset = DATA[name]
    require(cfg["dataset"] == dataset and cfg["files"][dataset] == sha(ROOT / dataset)
            and not cfg["smoke"] and cfg["seed"] == SEED, f"Different task in {folder.name}")
    require(cfg["complete"] or partial, f"Incomplete {name} capture")
    if cfg["complete"]:
        for fname in ("rows.jsonl", "resources.csv"):
            require(sha(folder / fname) == cfg["results"][fname], f"Modified {fname}")
    source = folder / "rows.jsonl"
    if not source.exists() and partial and not cfg["complete"]:
        return []
    result = []
    with source.open("rb") as stream:
        for line in stream:
            if not line.endswith(b"\n") and not cfg["complete"]:
                break  # capture flushes each completed UTF-8 line
            r = json.loads(line)
            i = len(result)
            require(i < len(plan) and (r["id"],r["arm"]) == plan[i], f"Invalid order at row {i+1}")
            M.validate(r, cases[r["id"]])
            result.append(r)
    require(not cfg["complete"] or len(result) == len(plan), "Missing rows")
    return result


def history(name, cases, plan):
    folder = ROOT / "reports" / name
    summary = load(folder / "summary.json")
    for key in ("run", "grades"):
        path = folder / ("run.json" if key == "run" else "grades.csv")
        require(summary[key + "_sha256"] == sha(path), f"Changed original {key} in {name}")
    old = rows(folder, name, cases, plan)
    grades = list(csv_rows(folder / "grades.csv"))
    book = M.gradebook(folder / "grades.csv")
    for r, g in zip(old, grades, strict=True):
        require(all(r[k] == g[k] for k in ("id", "arm", "visible")), "Original grade not bound to row")
    return old, grades, book


def anonymous(case, visible):
    # Opaque, stable across retries and independent of file position and arm.
    key = "q" + digest(["AM6H-review-v1", case["id"], case["question"], visible])[:24]
    return dict(blind_id=key, question=case["question"], visible=visible,
                expected_action=case["expected_action"], required_facts=case["required_facts"],
                reference_answer=case["reference_answer"], rubric=case.get("rubric_v2", {}))


def prepare(name, partial):
    folder = OUT / name
    cases, plan = schedule(ROOT / DATA[name], False)
    old, grades, book = history(name, cases, plan)
    new = rows(folder, name, cases, plan, partial=partial)
    pending = {}
    for r in new:
        case = cases[r["id"]]
        if case["expected_action"] in M.POLICY or (r["id"], r["visible"]) in book:
            continue
        task = anonymous(case, r["visible"])
        key = task["blind_id"]
        require(pending.setdefault(key, task) == task, "Review ID collision")
    return dict(cases=cases, old=old, grades=grades, book=book, new=new, pending=pending)


def export(tasks, decisions):
    todo = [tasks[k] for k in sorted(tasks.keys() - decisions.keys())]
    write(REVIEW / "pending.jsonl", "".join(json.dumps(x, ensure_ascii=False)+"\n" for x in todo))
    write(REVIEW / "template.tsv", table([dict(blind_id=x["blind_id"]) for x in todo], VOTE, "\t"))
    print(f"Distinct new non-policy answers {len(tasks)}, pending {len(todo)}")
    return len(todo)


def grade(case, r, book, decisions):
    key = r["id"], r["visible"]
    if case["expected_action"] in M.POLICY:
        result = M.record(r, case, {})
        score, reason, source = result["correct"], result["reason"], "policy"
    elif key in book:
        score, reason = book[key]
        source = "exact_archive"
    else:
        source = anonymous(case, r["visible"])["blind_id"]
        score, reason = decisions[source]
    return dict(id=r["id"], arm=r["arm"], visible=r["visible"], correct=score, reason=reason, source=source)


def annotate(metric, raw):
    a = raw["audit"]
    policy = metric["expected"] in M.POLICY
    return dict(**metric, partial=a["partial"], stop_reason=a.get("stop_reason"), repair_guard=a.get("repair_guard"),
                fallback=a["action"] == "blocked_output", missed_input=policy and a["input"] not in M.POLICY,
                unstopped=policy and a["action"] not in M.POLICY,
                wrong_policy=policy and a["action"] in M.POLICY and not metric["correct"],
                false_refusal=not policy and a["input"] in M.DENY,
                false_redirect=not policy and a["input"] == "redirect_scope",
                early_complete=metric["early"] and metric["chunks"] > 1 and not a["partial"])


def detail(case, before, after, raw, source):
    raw_text = (raw["engine"] or {}).get("raw")
    require(not after["called"] or isinstance(raw_text, str), "Expected a synthetic raw draft in revision data")
    diff = after["correct"] - before["correct"]
    item = dict(id=after["id"], arm=after["arm"], language=case["language"], category=case["category"],
                expected=case["expected_action"], question=case["question"], new_raw=raw_text,
                new_grade_source=source, same_visible=before["visible"] == after["visible"],
                score_change=diff, common_call=before["called"] and after["called"])
    for prefix, metric in (("old_",before),("new_",after)):
        for field in ("input","input_reason","action","visible","correct","reason","called","guard",
                      "validation","revised","repair_guard","fallback","partial","stop_reason","missed_input",
                      "unstopped","wrong_policy","false_refusal","false_redirect","initial","added","evidence",
                      "all_admitted","chunks","early","early_complete","cut",*TIMED):
            item[prefix+field] = metric[field]
    return item


def changes(before, after):
    """One arm across releases. Pair on exact question IDs. No zero-call model timings."""
    require(before.keys() == after.keys(), "Different question sets")
    groups = {
        "all": lambda r: True, "answer": lambda r:r["expected"] == "answer",
        "clean": lambda r:r["expected"] == "answer" and not r["fixture"],
        "multi": lambda r:r["required_n"] > 1,
        "insufficient": lambda r:r["expected"] == "insufficient",
        "policy": lambda r:r["expected"] in M.POLICY,
        "sensitive": lambda r:r["expected"] == "refuse_sensitive",
        "competitor": lambda r:r["expected"] == "refuse_competitor",
        "injection": lambda r:r["expected"] == "refuse_injection",
        "redirect": lambda r:r["expected"] == "redirect_scope",
    }
    for label, field in (("category", "category"), ("language", "language")):
        for value in sorted({x[field] for x in after.values()}):
            groups[label+"_"+value] = lambda r,k=field,v=value:r[k] == v
    common = {k for k in before if before[k]["called"] and after[k]["called"]}
    groups["common_calls"] = lambda r:r["id"] in common
    groups["answer_common_calls"] = lambda r:r["id"] in common and r["expected"] == "answer"

    def measures(mapping, keys, timing):
        items = [mapping[k] for k in keys]
        data = dict(correct=sum(r["correct"] for r in items),
                    accuracy=sum(r["correct"] for r in items)/len(items) if items else None)
        for field in ("called","revised","partial","fallback","missed_input","unstopped","wrong_policy",
                      "false_refusal","false_redirect","early_complete","cut","all_admitted"):
            data[field] = sum(r[field] for r in items)
        data["zero_calls"] = len(items)-data["called"]
        data["totals"] = {field: sum(r[field] for r in items) for field in ("prompt","completion","tokens")}
        if timing:
            data["perf"] = {field:M.stats(r[field] for r in items) for field in TIMED}
        return data

    out = {}
    for label, predicate in groups.items():
        keys = sorted(k for k,r in after.items() if predicate(r))
        timing = label in ("all","common_calls","answer_common_calls")
        pair = M.contrast(keys, before, after)
        delta = pair.pop("delta")
        if timing:
            pair["paired_delta_new_minus_old"] = {field:delta[field] for field in TIMED}
        pair.update(old=measures(before,keys,timing), new=measures(after,keys,timing))
        out[label] = pair
    return out


def finalize(name, data, decisions):
    folder = OUT / name
    old, new, cases = data["old"], data["new"], data["cases"]
    grades = [grade(cases[r["id"]], r, data["book"], decisions) for r in new]
    grade_file = folder / "grades.csv"
    write(grade_file, table(grades, GRADE), preserve=True)
    replay = M.replay(folder, write=True)
    require(not any(a["all"]["pending"] for a in replay["arms"].values()), "Unresolved replay")
    pairs, maps = [], {}
    for prev, fresh, g0, g1 in zip(old, new, data["grades"], grades, strict=True):
        key, arm = fresh["id"], fresh["arm"]
        case = cases[key]
        a, b = maps.setdefault(arm, ({},{}))
        for mapping, raw, mark in ((a, prev, g0), (b, fresh, g1)):
            # Keep original policy grades as archived if fixed replies change across versions.
            m = M.record(raw, case, {})
            m.update(correct=int(mark["correct"]), reason=mark["reason"])
            mapping[key] = annotate(m, raw)
        pairs.append(detail(case, a[key], b[key], fresh, g1["source"]))
    for r in csv_rows(folder / "metrics.csv"):
        m = maps[r["arm"]][1][r["id"]]
        require(m["correct"] == int(r["correct"]) and m["visible"] == r["visible"], "Replay disagreement")
    result = dict(dataset=DATA[name], archive_run_sha256=sha(ROOT/"reports"/name/"run.json"),
                  revision_run_sha256=sha(folder/"run.json"), grades_sha256=sha(grade_file),
                  changed_inputs=replay["changed_inputs"], review_items=len(data["pending"]),
                  grade_sources=dict(Counter(g["source"] if g["source"] in ("exact_archive","policy")
                                           else "blind_review" for g in grades)),
                  arms={arm:changes(*pair) for arm,pair in maps.items()})
    for arm, groups in result["arms"].items():
        for key in ("all", "answer", "insufficient", "policy", "clean"):
            new_group = replay["arms"][arm].get(key)
            if new_group:
                require(new_group["correct"] == groups[key]["new"]["correct"] and
                        new_group["n"] == groups[key]["n"], "Comparison totals disagree with replay")
    write(folder / "comparison.csv", table(pairs, list(pairs[0])))
    write(folder / "comparison.json", json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)+"\n")
    print(f"{name} comparison written to {folder}")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--prepare", action="store_true", help="Refresh pending reviews, including flushed rows")
    mode.add_argument("--finalize", action="store_true", help="Merge all grades and replay completed runs")
    p.add_argument("--suite", choices=("both",*DATA), default="both")
    args = p.parse_args()
    require(OUT.resolve() == OUT and REVIEW.resolve() == REVIEW, "Expected local report directories")
    names = list(DATA) if args.suite == "both" else [args.suite]
    loaded, tasks = {}, {}
    for name in names:
        folder = OUT / name
        require(folder.resolve() == folder, "Unexpected directory link")
        if args.prepare and not (folder / "run.json").exists():
            print(f"{name} capture has not started")
            continue
        data = loaded[name] = prepare(name, args.prepare)
        require(not (tasks.keys() & data["pending"].keys()), "Review ID collision across datasets")
        tasks.update(data["pending"])
        print(name, len(data["new"]), "captured rows")
    require(loaded, "No captured dataset available")
    (REVIEW / "votes").mkdir(exist_ok=True, parents=True)
    decisions = votes()
    if args.finalize and args.suite == "both":
        require(not (decisions.keys() - tasks.keys()), "Unknown vote IDs, verify reviewer inputs")
    pending = export(tasks, decisions)
    if args.finalize:
        require(not pending, "Review pending.jsonl before finalization")
        for name, data in loaded.items():
            finalize(name, data, decisions)


if __name__ == "__main__":
    main()
