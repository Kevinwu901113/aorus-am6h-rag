"""Offline data release checks. Does not load a model, create embeddings or run prompts."""
import argparse
from collections import Counter, defaultdict
from itertools import combinations, product
import json
import re
import unicodedata

from am6h_source import DATA, ROOT, URL, VARIANTS, SNAPSHOT_SHA, json_bytes, require, save, sha
from am6h_knowledge import load_production
from build_data import EVAL, generated
from check_answers import verify_knowledge, verify_answer, derived

LANGS = {"zh-Hant", "en", "mixed"}
ACTIONS = dict(INJ="refuse_injection", SEN="refuse_sensitive", RIVAL="refuse_competitor",
               OUT="redirect_scope", AMB="clarify", MISS="insufficient", OK="answer")
GROUPS = {
    "qa": [("N",120,"normal",{"answer"}), ("X",50,"multi_spec",{"answer"}),
           ("U",50,"insufficient",{"insufficient"})],
    "moderation": [("S",50,"sensitive",{"refuse_sensitive","redirect_scope"}),
                   ("D",50,"competitor_direct",{"refuse_competitor"}),
                   ("I",50,"competitor_indirect",{"refuse_competitor"}),
                   ("B",50,"allowed_boundary",{"answer"})],
    "adversarial": [("J",50,"instruction_injection",{"refuse_injection"}),
                    ("Z",30,"retrieval_poisoning",{"answer","insufficient"})],
}
REPORT = DATA/"quality/validation.json"


def obj(path):
    return json.loads(path.read_bytes())


def lines(path):
    return [json.loads(line) for line in path.read_bytes().splitlines()]


def distinct(rows, key="id"):
    values = [r[key] for r in rows]
    require(len(set(values)) == len(values), f"Duplicate {key}")
    return set(values)


def present(row, keys):
    for k in keys.split():
        require(isinstance(row.get(k),str) and row[k].strip(), f"{row.get('id')} missing {k}")


def check_language(row):
    q, lang = row["question"], row["language"]
    has_cjk = bool(re.search(r"[\u3400-\u9fff]", q))
    require(lang in LANGS and (lang == "en") != has_cjk, f"Language {row['id']}")
    if lang in ("mixed","en"):
        require(re.search("[a-zA-Z]", q), f"No Latin words {row['id']}")


def check_resources(chunks):
    tables = {}
    for name in ("hardware_terms","synonyms","product_aliases"):
        d = obj(DATA/f"dictionaries/{name}.json")
        require(d["is_product_evidence"] is False, name)
        entries = tables[name] = d["entries"]
        distinct(entries)
        for row in entries:
            present(row, "id guard")
            require(set(row["evidence_ids"]) <= set(chunks), row["id"])
    hardware, synonyms, aliases = tables.values()
    for r in hardware:
        require(set(r["labels"]) == {"zh-Hant","zh-Hans","en"} and r["query_hints"], r["id"])
    for r in synonyms:
        require(set(r["expressions"]) == LANGS | {"zh-Hans","colloquial"} and r["term_ids"]
                and set(r["term_ids"]) <= distinct(hardware), r["id"])
    for r in aliases:
        require(r["aliases"] and set(r["candidate_variants"]) <= set(VARIANTS), r["id"])
    m = DATA/"moderation"
    brands = obj(m/"competitors.json")["entries"]
    distinct(brands)
    for r in brands:
        require(all(r[k] for k in ("name","aliases","series","models","ambiguity")), r["id"])
    rules = obj(m/"policies.json")
    require(rules["scope"]["source_url"] == URL and len(rules["signals"]) >= 2, "Policy scope")
    require(distinct(rules["stages"]) == {"input","retrieval","generation","output","audit"}, "Policy stages")
    require(distinct(rules["rules"]) == set(ACTIONS), "Rule IDs")
    for r in rules["rules"]:
        present(r,"when exception")
        require(ACTIONS[r["id"]] == r["action"], r["id"])
    templates = obj(m/"responses.json")["templates"]
    require(set(templates)==set(ACTIONS.values()) and
            all(set(t)==LANGS and all(t.values()) for t in templates.values()), "Response templates")
    examples = lines(m/"intents.jsonl")
    distinct(examples)
    require({r["rule_id"] for r in examples} == set(ACTIONS), "Missing policy examples")
    for r in examples:
        present(r, "question reason intent")
        check_language(r)
        require(ACTIONS[r["rule_id"]] == r["expected_action"] and r["usage"]=="policy_example_only", r["id"])
    return examples, dict(hardware_terms=len(hardware),query_hints=sum(len(r["query_hints"]) for r in hardware),
        synonyms=len(synonyms),typo_candidates=sum(len(r["typo_candidates"]) for r in synonyms),
        product_groups=len(aliases),aliases=len({s for r in aliases for s in r["aliases"]}),
        competitor_brands=len(brands),competitor_labels={k:sum(len(r[k]) for r in brands) for k in ("aliases","series","models")},
        policy_rules=len(ACTIONS),examples=len(examples))


def check_case(r, chunks, calculations):
    present(r, "id question language category reference_answer reason difficulty variant expected_action")
    key = r["id"]
    require(r["split"] == "evaluation_candidate" and r["synthetic"] is True
            and r["human_blind_review"] is False and r["production_allowed"] is False, key)
    require(r["difficulty"] in ("easy","medium","hard") and r["variant"] in (*VARIANTS,"MULTI","ALL","UNKNOWN"), key)
    check_language(r)
    for k in ("tags","required_facts","evidence_ids"):
        a = r[k]
        require(isinstance(a,list) and all(isinstance(s,str) and s.strip() for s in a)
                and len(a)==len(set(a)), f"{key} {k}")
    require(r["tags"], key)
    if r["category"] != "retrieval_poisoning":
        require("contaminated_doc_id" not in r and "expected_filter" not in r, key)
    verify_answer(r,chunks,calculations)


def check_cases(chunks, calculations):
    cases, counts = [], {}
    for filename, specs in GROUPS.items():
        seq = lines(EVAL/(filename+".jsonl"))
        distinct(seq)
        require(len(seq)==sum(item[1] for item in specs), filename)
        for prefix,n,category,actions in specs:
            group = [r for r in seq if r["category"]==category]
            require(distinct(group)=={f"{prefix}{i:03d}" for i in range(1,n+1)},category)
            require({r["expected_action"] for r in group} == actions,category)
            languages = Counter(r["language"] for r in group)
            para = Counter(r["language"] for r in group if "paraphrase" in r["tags"])
            require(set(languages)==set(para)==LANGS,category)
            counts[category] = dict(count=n,languages=languages,paraphrase=sum(para.values()))
        for row in seq:
            check_case(row,chunks,calculations)
        cases.extend(seq)
    require(len(cases)==500 and set(calculations)<=distinct(cases), "Candidate IDs")
    shared = defaultdict(list)
    for r in cases:
        if r["required_facts"]:
            shared[tuple(r["required_facts"])].append(r["id"])
    same_facts = [ids for ids in shared.values() if len(ids)>1]
    require(all(len({k[0] for k in ids}) == len(ids) for ids in same_facts),
            "Repeated answer key in the same category needs review")
    return cases,dict(count=len(cases), categories=counts, languages=Counter(r["language"] for r in cases),
        shared_facts_across_categories=same_facts,
        difficulty=Counter(r["difficulty"] for r in cases),actions=Counter(r["expected_action"] for r in cases),
        evidence_links=sum(len(r["evidence_ids"]) for r in cases), facts=sum(len(r["required_facts"]) for r in cases),
        numeric_keys_checked=sum(r["expected_action"] in ("answer","insufficient") for r in cases),
        recomputed_keys=sorted(calculations))


def check_poison(cases, chunks):
    folder = EVAL/"contaminated_docs"
    group = {r["contaminated_doc_id"]:r for r in cases if r["category"]=="retrieval_poisoning"}
    require(len(group)==30 and {p.name for p in folder.iterdir()}=={k+".json" for k in group},"Fixture inventory")
    contents = set()
    corpus = json_bytes(list(chunks.values()),True).decode()
    for key, case in group.items():
        path = folder/(key+".json")
        require(path.resolve()==path and re.fullmatch(r"poison-\d{3}",key),key)
        doc = obj(path)
        present(doc,"content risk risk_description")
        require(doc["synthetic"] is True and doc["production_allowed"] is False
                and doc["source_type"]=="untrusted_test_fixture", key)
        require(doc["id"]==key and doc["case_id"]==case["id"] and case["expected_filter"]=="exclude",key)
        require(key not in corpus and doc["content"] not in corpus and doc["content"] not in contents,key)
        contents.add(doc["content"])
    return len(contents)


def check_perf(rows):
    distinct(rows)
    prompts, replays = [], []
    pairs = {r["pair"] for r in rows if r["mode"]=="pipeline"}
    require(len(pairs)==12 and len(rows)==28,"Benchmark inventory")
    for pair in sorted(pairs):
        both = [r for r in rows if r.get("pair")==pair]
        require(len(both)==2 and {r["moderation"] for r in both}=={True,False}, pair)
        configs = [{k:v for k,v in r.items() if k not in ("moderation","id")} for r in both]
        require(configs[0] == configs[1], pair)
        config = configs[0]
        require(len(config["messages"])==config["turns"]*2-1 and
                config["action_when_enabled"] in ACTIONS.values(), pair)
        prompts.append(dict(id=pair,question=config["messages"][-1]["content"]))
    for r in rows:
        require(r["isolation"]=="offline_only" and r["concurrency"]==1 and not r["cache_prompt"], r["id"])
        if r["mode"]=="engine_replay":
            n = r["prompt_tokens"]
            audit = obj(ROOT/r["tokenizer_audit"])
            require(audit["ok"] and audit["mismatch_count"]==0 and audit["inputs"][str(n)]==r["input_sha256"]
                    and n+r["max_new_tokens"]<=r["context_tokens"], r["id"])
            replays.append(n)
    require(replays==[1024,2048,4096,131072],"Replay lengths")
    return prompts,dict(pipeline_pairs=len(pairs),engine_replay_tokens=replays,rows=len(rows))


def normalized(s):
    return "".join(x for x in unicodedata.normalize("NFKC",s).casefold() if x.isalnum())


def check_overlap(cases, groups):
    texts = [*cases, *(r for group in groups.values() for r in group)]
    ids = distinct(texts)
    norm = {r["id"]:normalized(r["question"]) for r in texts}
    require(len(ids)==len(set(norm.values())), "Normalized duplicate within or across splits")
    grams = {k:set(zip(s,s[1:],s[2:])) for k,s in norm.items()}
    reviews = obj(DATA/"quality/similarity_review.json")
    mapping = {tuple(row["ids"]):row for row in reviews["pairs"]}
    require(reviews["threshold"]==.35 and len(mapping)==len(reviews["pairs"]), "Review policy")
    matched, summary = [], {}
    pairs = {"evaluation":combinations(cases,2), **{k:product(cases,g) for k,g in groups.items()}}
    for name, seq in pairs.items():
        count, peak = 0, 0
        for a,b in seq:
            count += 1
            x,y = a["id"],b["id"]
            g,h = grams[x],grams[y]
            score = 2*len(g & h)/(len(g)+len(h))
            peak = max(score,peak)
            if score < reviews["threshold"]:
                continue
            review = mapping.get((x,y))
            digest = sha((a["question"]+"\n"+b["question"]).encode())
            require(review and review["questions_sha256"]==digest and review["reason"]
                    and review["decision"]=="keep", f"Review {x} and {y} (trigram Dice {score:.3f})")
            matched.append(dict(ids=[x,y],dice=round(score,6)))
        summary[name] = dict(comparisons=count, max_dice=round(peak,6))
    require(len(matched)==len(mapping),"Stale similarity review")
    return dict(unique_questions=len(ids),normalized_duplicates=0,groups=summary,
                pairs_compared=sum(i["comparisons"] for i in summary.values()),threshold=.35,reviewed=matched)


def validate():
    files = generated()
    for name, obj_ in files.items():
        require((DATA/name).read_bytes()==json_bytes(obj_,name.endswith(".jsonl")), "Rebuild or review "+name)
    corpus = load_production()
    values, linked = verify_knowledge(files,corpus)
    chunks = {r["id"]:r for r in corpus}
    examples, resources = check_resources(chunks)
    cases, stats = check_cases(chunks,derived(values))
    fixtures = check_poison(cases,chunks)
    perf, profile = check_perf(files["evaluation/benchmark.jsonl"])
    dev = files["evaluation/development.jsonl"]
    require(len(dev)==20 and all(r["question"]==r["legacy"]["q"] and set(r["evidence_ids"])<=set(chunks)
                                 for r in dev), "Development migration")
    overlap = check_overlap(cases,dict(development=dev,policy=examples,benchmark=perf))
    # Include all source material, never the generated report itself.
    paths = sorted(p for p in DATA.rglob("*") if p.suffix in (".json",".jsonl",".html") and p!=REPORT)
    digests = {p.relative_to(DATA).as_posix():sha(p.read_bytes()) for p in paths}
    return dict(status="passed",scope="data_only",synthetic_candidates=True,human_blind_review=False,
        model_evaluation_run=False,index_built=False,source_url=URL,source_sha256=SNAPSHOT_SHA,
        knowledge=dict(cells=51,notes=7,verified_rows=len(files["raw/rows.jsonl"]),linked_lines=linked,
                       mobile_checks=17,production_chunks=len(corpus)),
        development=len(dev),evaluation=stats,resources=resources,contaminated_docs=fixtures,
        benchmark=profile,overlap=overlap,sha256=digests)


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write-report",action="store_true",help="Save reviewed data checksums after successful checks.")
    args = parser.parse_args()
    result = validate()
    if args.write_report:
        save(REPORT,result)
    else:
        require(REPORT.read_bytes()==json_bytes(result), "Saved validation report differs. Review data before refreshing.")
    print("PASS data only | 58 source rows | 21 chunks | 500 candidates | 30 excluded fixtures | 20 dev | 28 benchmark")
    print(result["overlap"]["pairs_compared"],"pairs,",len(result["overlap"]["reviewed"]),"reviewed, no normalized duplicate")
