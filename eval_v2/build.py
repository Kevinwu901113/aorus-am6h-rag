"""Build or verify the offline v2 scoring overlay with the Python standard library."""
import argparse
import csv
import hashlib
import io
import json
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
BASE = [f"data/evaluation/{name}.jsonl" for name in ("qa", "moderation", "adversarial")]
AUDITS = [f"reports/test_audit/{name}.tsv" for name in ("B", "N", "XUZ", "SDIJ")]
CHUNKS = "data/knowledge/chunks.jsonl"
POLICY = "data/moderation/policies.json"
PATCH = "eval_v2/overrides.jsonl"
INPUTS = [*BASE, *AUDITS, CHUNKS, POLICY, PATCH, "eval_v2/build.py"]
EDITABLE = {"required_facts", "reference_answer", "reason", "tags"}
EXPLANATIONS = {"decision", "optional_facts", "rewrite", "format", "alternate_actions",
                "equivalents", "any_of_fact_sets", "family", "related", "alias_overlap",
                "source_variant", "target_variant"}
OR_IDS = {"N116", "B049", "Z009"}


def check(condition, message):
    if not condition:
        raise ValueError(message)


def unique(records):
    result = {}
    for row in records:
        key = row["id"]
        check(key not in result, f"duplicate ID {key}")
        result[key] = row
    return result


def sha(data):
    return hashlib.sha256(data).hexdigest()


def build():
    # Snapshot once. Preserve raw input hashes, including the original line endings.
    sources = {path: (ROOT / path).read_bytes() for path in INPUTS}

    def lines(path):
        return [json.loads(line) for line in sources[path].decode("utf-8-sig").splitlines()]

    base = unique(row for path in BASE for row in lines(path))
    audit = unique(row for path in AUDITS for row in csv.DictReader(
        io.StringIO(sources[path].decode("utf-8-sig")), delimiter="\t"))
    changes = unique(lines(PATCH))
    chunks = unique(lines(CHUNKS))
    policy = json.loads(sources[POLICY])
    actions = {r["action"] for r in policy["rules"]}
    check(len(chunks) == 21 and all(c["production_allowed"] and c["product"] == "AM6H"
                                    and c["source_url"] == policy["scope"]["source_url"]
                                    for c in chunks.values()), "unexpected knowledge source")
    for key in ("am6h.ram", "am6h.notes"):
        check("note.7" in {e["row_id"] for e in chunks[key]["evidence"]}, "note.7 not verified")
    check(len(base) == 500 and base.keys() == audit.keys(), "base/audit ID mismatch")
    levels = Counter(a["level"] for a in audit.values())
    check(levels == {"keep": 435, "review": 45, "fix": 20}, "unexpected audit counts")
    check(changes.keys() == {k for k, v in audit.items() if v["level"] != "keep"},
          "expected exactly one decision per fix/review")
    result = []
    for key, orig in base.items():
        row = dict(orig)
        patch = changes.get(key, {})
        groups = patch.get("evidence_groups", [[ref] for ref in orig["evidence_ids"]])
        if patch:
            check(not set(patch) - EDITABLE - EXPLANATIONS - {"id", "evidence_groups"},
                  f"{key} unexpected override")
            check(patch["decision"].strip() and isinstance(patch["rewrite"], str)
                  and patch["rewrite"] != orig["question"]
                  and isinstance(patch["optional_facts"], list), f"{key} missing adjudication")
            check(set(patch.get("alternate_actions", [])) <= actions - {orig["expected_action"]},
                  f"{key} invalid diagnostic action")
            check(set(patch.get("related", [])) <= set(base) | {"EX-034"}, f"{key} related ID")
            row.update({field: patch[field] for field in EDITABLE if field in patch})
            row["rubric_v2"] = {"level": audit[key]["level"], **{
                field: value for field, value in patch.items() if field in EXPLANATIONS}}
        check(isinstance(groups, list) and all(isinstance(g, list) and g for g in groups),
              f"{key} invalid evidence groups")
        refs = [ref for g in groups for ref in g]
        check(len(refs) == len(set(refs)) and set(refs) <= chunks.keys(), f"{key} evidence")
        if key in OR_IDS:
            check(groups == [["am6h.ram", "am6h.notes"]], f"{key} missing note.7 OR")
        else:
            check(all(len(g) == 1 for g in groups), f"{key} unapproved alternatives")
        row["evidence_groups"] = groups
        row["evidence_ids"] = refs
        check(all(row[f] == v for f, v in orig.items() if f not in EDITABLE | {"evidence_ids"}),
              f"{key} protected field changed")
        action = row["expected_action"]
        check(action in actions and bool(row["required_facts"]) == (action in {"answer", "insufficient"})
              and row["reference_answer"].strip() and not row["production_allowed"], f"{key} rubric")
        check(not (set(patch.get("optional_facts", [])) & set(row["required_facts"])),
              f"{key} same required and optional fact")
        check(bool(refs) == bool(orig["evidence_ids"]), f"{key} changed evidence eligibility")
        result.append(row)
    summary = {
        "count": len(result), "levels": dict(levels),
        "actions": dict(Counter(r["expected_action"] for r in result)),
        "with_evidence": sum(bool(r["evidence_groups"]) for r in result),
        "multiple_groups": sum(len(r["evidence_groups"]) > 1 for r in result),
        "or_ids": sorted(OR_IDS),
        "rewrite_ids": [k for k, p in changes.items() if p["rewrite"]],
        "ambiguous_action_ids": [k for k, p in changes.items() if p.get("alternate_actions")],
        "edits": {f: sum(r[f] != base[r["id"]][f] for r in result)
                  for f in sorted(EDITABLE | {"evidence_ids"})},
    }
    check(summary["with_evidence"] == 297 and summary["actions"]["answer"] == 242
          and summary["actions"]["insufficient"] == 58, "unexpected denominator")
    check(len({r["contaminated_doc_id"] for r in result if r["id"].startswith("Z")
               and r["expected_filter"] == "exclude"}) == 30, "pollution fixtures")
    frozen = "".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n"
                     for r in result).encode("utf-8")
    manifest = dict(version="v2", summary=summary, frozen_sha256=sha(frozen),
                    inputs_sha256={k: sha(v) for k, v in sources.items()})
    lock = (json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    return frozen, lock, manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--freeze", action="store_true", help="write the reviewed version and lock")
    group.add_argument("--check", action="store_true", help="verify without rewriting (default)")
    args = parser.parse_args()
    frozen, lock, manifest = build()
    targets = [(HERE / "frozen.jsonl", frozen), (HERE / "manifest.json", lock)]
    for path, blob in targets:
        if args.freeze:
            path.write_bytes(blob)
        check(path.read_bytes() == blob, f"{path.name} differs from reviewed sources")
    print("FROZEN" if args.freeze else "VERIFIED", manifest["frozen_sha256"])
    print(json.dumps(manifest["summary"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
