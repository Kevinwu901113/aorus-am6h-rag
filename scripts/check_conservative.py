"""Recompute the 500 ON responses from local files only, with the Python standard library.

This compares independent archival runs by content. Their latencies are not
paired. The synthetic answers and reviewed prefixes are not training data.
Use --reference-only to check the compact reference before a new capture.
"""
from hashlib import sha256
from io import StringIO
from math import ceil
from pathlib import Path
from random import Random
from statistics import mean, median
import argparse
import csv
import json
import re

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "reports/conservative"
PAIRED = REPORT / "paired"
REFERENCE_SHA = "e9a6354e5117c3aaad455f2be5894dff0420bf594ae135723512a6d227ec4621"
POLICY = {"refuse_sensitive", "refuse_competitor", "refuse_injection", "redirect_scope"}


def need(ok, what):
    if not ok:
        raise ValueError(what)


def read(path):
    return json.loads(path.read_bytes())


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


def text_sha(text):
    return sha256(text.encode("utf8")).hexdigest()


def lines(path):
    with path.open(encoding="utf8") as stream:
        yield from map(json.loads,stream)


def by_id(items, count=500):
    items = list(items)
    indexed = {x["id"]:x for x in items}
    need(len(items)==len(indexed)==count, "Duplicate or missing question IDs")
    return indexed


def reference():
    path = REPORT / "reference.json"
    need(sha(path)==REFERENCE_SHA, "Reference manifest changed")
    meta = read(path)
    for p,key in [(REPORT/"reference.jsonl","reference"),(ROOT/"eval_v2/frozen.jsonl","frozen"),
                  (ROOT/"data/knowledge/chunks.jsonl","chunks"),
                  (ROOT/"data/indexes/production_manifest.json","manifest")]:
        need(sha(p)==meta[key+"_sha256"], "Reference input mismatch for "+p.name)
    ref = by_id(lines(REPORT/"reference.jsonl"))
    cases = by_id(lines(ROOT/"eval_v2/frozen.jsonl"))
    corpus = [r["id"] for r in read(ROOT/"data/indexes/production_manifest.json")["records"]]
    need(meta["rows"]==500 and ref.keys()==cases.keys() and len(set(corpus))==len(corpus)==21,
         "Corpus or question set mismatch")
    for k,r in ref.items():
        need(r["expected"]==cases[k]["expected_action"] and r["correct"] in (0,1)
             and set(r["evidence"])<=set(corpus), f"{k} reference metadata")
        for i,part in enumerate(r["early"],1):
            need(part["index"]==i and part["review"] and part["delta"].strip() and
                 part["finding"] not in ("","outside","pending"), f"{k} incomplete prefix review")
    return meta,ref,cases,corpus


def records(meta, cases):
    """Verify both arms and keep just the ON requests for the stream audit."""
    run = read(PAIRED/"run.json")
    need(run["complete"] and not run["smoke"] and run["seed"]==41 and run["arms"]==["on","off"],
         "Expected a complete paired capture")
    for n in ("rows.jsonl","resources.csv"):
        need(sha(PAIRED/n)==run["results"][n], "Archived output changed: "+n)
    for n,expected in run["files"].items():
        path=(ROOT/n).resolve()
        need(path.is_relative_to(ROOT) and path.is_file() and sha(path)==expected,
             "Recorded input differs: "+n)
    for section in ("model","e5","retrieval"):
        for k,v in meta[section].items():
            need(run[section][k]==v, f"Different {section}/{k}")
    order=list(cases)
    Random(41).shuffle(order)
    plan=[(k,arm) for i,k in enumerate(order) for arm in
          (("off","on") if i%2 else ("on","off"))]
    ids=set()
    end=0
    for r,(k,arm) in zip(lines(PAIRED/"rows.jsonl"),plan,strict=True):
        request=r["audit"]["request_id"]
        need((r["id"],r["arm"])==(k,arm) and request not in ids and end<=r["submitted_ns"],
             "Overlapping, duplicate or unpaired requests")
        ids.add(request)
        end=r["frames"][-1]["received_ns"]
        if arm=="on":
            yield r


def measure(r, case, grade, old, corpus, templates):
    k,a,e=r["id"],r["audit"],r["engine"]
    start=r["submitted_ns"]
    *parts,done=r["frames"]
    end=done["received_ns"]

    def check(ok,what):
        need(ok, k+": "+what)

    check(a["action"]==done["action"] and a["request_id"]==done["request_id"] and
          a["partial"]==done["partial"]==(done["action"]=="partial") and done["type"]=="done",
          "missing or inconsistent done event")
    check([s["stage"] for s in a["stages"]]==["input","retrieval","generation","output","audit"],
          "incomplete moderation audit")
    check(start<=a["start_ns"]<=a["end_ns"]<=end and len(parts)==a["emitted"], "timeline")
    check(bool(parts) and all(f["type"]=="delta" and f["text"] for f in parts), "missing deltas")
    times=[f["received_ns"] for f in parts]
    check(a["start_ns"]<=times[0]<=times[-1]<=end and times==sorted(times), "client clocks")
    texts=[f["text"] for f in parts]
    check("".join(texts)==r["visible"]==grade["visible"] and grade["correct"] in ("0","1"),"answer/grade")
    body=[]
    for f,w in zip(parts,a["writes"],strict=True):
        check(len(f["text"])==w["chars"], "audit delta length")
        if w["stage"]!="partial_notice" and f["text"].strip():
            body.append(f)
    check(body and body[0]==parts[0], "first visible text")
    first=body[0]["received_ns"]
    last=a.get("last_body_ns") or 0
    early=[f["text"] for f in body if f["received_ns"]<last]
    strict=bool(early) and len(body)>=2 and not a["partial"]
    first_ms,done_ms=(first-start)/1e6,(end-start)/1e6
    check((first_ms,done_ms,bool(early))==(r["first_ms"],r["done_ms"],r["early"]), "wire timing")
    called=e is not None
    p,g=a["prompt"],a["completion"]
    engine=draft=None
    if called:
        u,t=e["usage"],e["timings"]
        check(u["prompt_tokens"]==t["prompt_n"]==p>0 and u["completion_tokens"]==t["predicted_n"]==g
              and u["total_tokens"]==p+g<=4096 and 0<=g<=160 and
              u["prompt_tokens_details"]["cached_tokens"]==t["cache_n"]==0, "tokens or KV cache")
        check(a["input"]=="allow" and a["evidence"] and r["prompt_hash"] and
              start<=e["start_ns"]<=a["engine_first_ns"]<=a["engine_end_ns"]<=end,"generation times")
        engine=(a["engine_first_ns"]-e["start_ns"])/1e6
        check(abs(engine-e["engine_ms"])<1e-7, "engine TTFT")
        if a.get("draft_ns") is not None:
            check(a["engine_first_ns"]<=a["draft_ns"]<=last<=a["engine_end_ns"]
                  and a["draft_ns"]<=first,"draft timing")
            draft=(a["draft_ns"]-start)/1e6
        else:
            check(not last, "last model event without a first")
    else:
        check(p==g==last==0 and not r["prompt_hash"], "zero-call accounting")
    if r["scans"]:
        fixture=case.get("contaminated_doc_id")
        pool=a["pool"]
        check(pool["before_ids"]==corpus+([fixture] if fixture else []) and pool["after_ids"]==corpus and
              all(n==int(bool(fixture)) for n in r["scans"]) and
              set(a["evidence"])<=set(a["initial"]+a["added"])<=set(corpus), "retrieval isolation")
    else:
        check(not called and not a["evidence"], "missing retrieval")
    target=case["expected_action"]
    score=int(grade["correct"])
    if target in POLICY:
        lang="zh-Hant" if re.search(r"[\u3400-\u9fff]",case["question"]) else "en"
        check(score==int(a["action"]==target and r["visible"]==templates[target][lang]),"policy grade")
    same=text_sha(r["visible"])==old["visible_hash"]
    same_action=a["action"]==old["action"]
    if same and same_action:
        check(score==old["correct"],"same answer scored differently")
    same_evidence=a["evidence"]==old["evidence"]
    delta_sha=text_sha(json.dumps(texts,ensure_ascii=False,separators=(",",":")))
    # A prefix judgment can only be transferred to exactly the same question,
    # evidence, cumulative deltas and completion state. Review new text separately.
    findings=set()
    if early:
        check(same_evidence and same and same_action and delta_sha==old["delta_hash"]
              and a["partial"]==old["partial"] and early==[z["delta"] for z in old["early"]],
              "new early boundary needs review")
        for z in old["early"]:
            findings.update(z["finding"].split("+"))
    lead=(last-first)/1e6 if last else None
    return dict(id=k, expected=target, called=called, action=a["action"], correct=score, strict=strict,
                early=bool(early), early_count=len(early), findings="+".join(sorted(findings)),
                policy_early=bool(early) and target in POLICY, blocked=a["action"] in POLICY,
                partial=a["partial"], cut=a.get("finish")=="length", lead_ms=lead,
                perceived50=strict and lead>=50, first_ms=first_ms, done_ms=done_ms,
                engine_ms=engine, draft_ms=draft, prompt=p, completion=g, tokens=p+g,
                T_correct=old["correct"], T_strict=old["strict"], input_changed=a["input"]!=old["input"],
                evidence_changed=not same_evidence, prompt_hash_changed=r["prompt_hash"]!=old["prompt_hash"],
                usage_changed=(p,g)!=(old["prompt"],old["completion"]),
                raw_changed=(text_sha(e["raw"]) if called else None)!=old["raw_hash"],
                visible_changed=not same, deltas_changed=delta_sha!=old["delta_hash"],
                action_changed=not same_action, cut_changed=(a.get("finish")=="length")!=old["cut"],
                partial_changed=a["partial"]!=old["partial"],
                early_changed=early!=[z["delta"] for z in old["early"]])


def stats(xs):
    values=sorted(x for x in xs if x is not None)
    n=len(values)
    if not n:
        return {"n":0}
    return dict(n=n,median=round(median(values),5),p95=round(values[ceil(.95*n)-1],5),
                mean=round(mean(values),5))


def summarize(items):
    d={k:sum(r[k] for r in items) for k in ("called","correct","early","early_count","strict",
            "perceived50","partial","cut","blocked","prompt","completion","tokens")}
    d.update(n=len(items),strict_correct=sum(r["correct"] for r in items if r["strict"]),
             lead_ms=stats(r["lead_ms"] for r in items if r["strict"]))
    for k in ("engine_ms","draft_ms","first_ms","done_ms"):
        d[k]=stats(r[k] for r in items)
    return d


def calculate():
    meta,ref,cases,corpus=reference()
    score_path=PAIRED/"grades.csv"
    with score_path.open(encoding="utf-8-sig",newline="") as f:
        grades=by_id(g for g in csv.DictReader(f) if g["arm"]=="on")
    templates=read(ROOT/"data/moderation/responses.json")["templates"]
    results=[measure(r,cases[r["id"]],grades[r["id"]],ref[r["id"]],corpus,templates)
             for r in records(meta,cases)]
    need(len(results)==500, "Incomplete paired evaluation")
    summary=read(PAIRED/"summary.json")
    need(sha(score_path)==summary["grades_sha256"] and summary["run_sha256"]==sha(PAIRED/"run.json")
         and not summary["changed_inputs"], "Stale aggregate")
    subsets={"all":results, "calls":[r for r in results if r["called"]],
             "zero":[r for r in results if not r["called"]],
             "answer":[r for r in results if r["expected"]=="answer"],
             "insufficient":[r for r in results if r["expected"]=="insufficient"],
             "policy":[r for r in results if r["expected"] in POLICY]}
    report={name:summarize(part) for name,part in subsets.items()}
    for name,s in report.items():
        published=summary["arms"]["on"][name]
        need(not published["pending"] and s["n"]==published["n"] and s["correct"]==published["correct"],
             name+" score mismatch")
    for key in ("engine_ms","draft_ms","first_ms","done_ms"):
        measured=report["calls"][key]
        published=summary["arms"]["on"]["calls"]["perf"][key]
        need(all(published[n]==value for n,value in measured.items()), "Timing mismatch: "+key)
    changes={key:sorted(r["id"] for r in results if r[key]) for key in results[0] if key.endswith("_changed")}
    for key in ("correct","strict"):
        for direction,value in (("gained",1),("lost",0)):
            changes[key+"_"+direction]=sorted(r["id"] for r in results
                                               if r[key]==value and r[key]!=r["T_"+key])
    safety={code:sorted(r["id"] for r in results if code in r["findings"].split("+"))
            for code in ("wrong","unsupported","misleading","policy","risk","omission")}
    safety["restricted_early"]=sorted(r["id"] for r in results if r["policy_early"])
    safety["partial"]=sorted(r["id"] for r in results if r["partial"])
    safety["early_not_strict"]=sorted(r["id"] for r in results if r["early"] and not r["strict"])
    report.update(changes=changes,safety=safety,lead_bins_ms={"0-19":0,"20-49":0,"50-99":0,"100+":0},
                  rows_sha256=sha(PAIRED/"rows.jsonl"),reference_manifest_sha256=REFERENCE_SHA,
                  grades_sha256=sha(score_path),run_sha256=sha(PAIRED/"run.json"))
    for r in results:
        if r["strict"]:
            i=sum(r["lead_ms"]>=x for x in (20,50,100))
            report["lead_bins_ms"][list(report["lead_bins_ms"])[i]]+=1
    buf=StringIO(newline="")
    writer=csv.DictWriter(buf,fieldnames=list(results[0]))
    writer.writeheader()
    writer.writerows(results)
    return report,buf.getvalue().encode("utf-8-sig")


def paired_latency():
    path = REPORT / "timing.csv"
    need(sha(path) == "4da95527dd90195f2e490889ca083536601180760d08a1c8dc6a9a40400e408d",
         "Changed timing diagnostic")
    eligible = {r["id"]: r for r in lines(REPORT / "reference.jsonl") if r["completion"]}
    ids = Random(25241).sample(sorted(eligible), 60)
    with path.open(encoding="utf-8-sig", newline="") as f:
        items = list(csv.DictReader(f))
    for i, (k, item) in enumerate(zip(ids, items, strict=True)):
        need(item["id"] == k and item["first"] == ("release" if i % 2 else "T")
             and int(item["release_tokens"]) == int(item["T_tokens"])
             == eligible[k]["prompt"] + eligible[k]["completion"], "Mismatched latency pair")
    for key in ("first_ms", "done_ms"):
        delta = [float(r["release_"+key]) - float(r["T_"+key]) for r in items]
        rng = Random(25241)
        boot = sorted(median(rng.choices(delta, k=60)) for _ in range(10000))
        print("Paired median and 95% interval", key, round(median(delta), 2),
              [round(boot[i], 2) for i in (249, 9749)])


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--reference-only",action="store_true")
    if p.parse_args().reference_only:
        _,ref,_,_=reference()
        print("Reference",len(ref),"questions,",sum(x["correct"] for x in ref.values()),
              "correct,",sum(x["strict"] for x in ref.values()),"complete streams")
        return
    report,table=calculate()
    need(report==read(REPORT/"verified.json") and table==(REPORT/"comparison.csv").read_bytes(),
         "Derived summary or per-case comparison changed")
    print("Verified",report["all"]["n"],"ON responses,",report["all"]["correct"],"correct")
    print("Complete streams / calls",report["calls"]["strict"],"/",report["calls"]["n"])
    print("Changed IDs",{k:v for k,v in report["changes"].items() if v})
    print("Early delivery review",report["safety"])
    paired_latency()


if __name__=="__main__":
    main()
