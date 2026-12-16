"""Verify draft facts, bind values to requested fields and guard every proposed edit."""
import re

from . import facts, fields, gaps, missing
from .binding import resolve
from .gate import checked
from .local_edits import repair
from .retain import retain, recover_gap, role_fix
from .review import review as original_review


def calculate(question, selected):
    item = facts.calculations(question, dict(selected))
    if not item or not item.get("answer"):
        return None
    if not item.get("steps") or not item.get("sources") or not set(item["sources"]) <= selected.keys():
        raise ValueError("Unverified operand")
    action, text, reason = checked("A|" + item["answer"], question, list(selected))
    return {**item, "answer": text} if (action, reason) == ("answer", "protocol") else None


def verify_fields(question, selected, result, calc, committed):
    """Only facts from admitted rows or checked calculations can replace a draft."""
    ids = list(selected)
    raw, cut = result["raw"], result["finish"] != "stop"
    action, text, reason = checked(raw, question, ids, cut)
    checks = {"guard": reason}
    # Do not display an unsafe comparison or convert a refusal. An already
    # computed result can be shown independently of a draft containing only
    # a disallowed mathematical inequality. Recheck the residual envelope
    # to exclude control text, topic violations, non-math tags or retraction.
    if (reason == "output_format_or_policy" and calc and not cut and not committed
            and raw.startswith("A|") and not missing.hold(question, selected)
            and not gaps.hold(question, selected)):
        clean = re.sub(r"(?<=\w)\s*(?:<=?|>=?|≥|≤)\s*(?=\d)", " vs ", raw)
        if clean != raw and checked(clean, question, ids)[:1] == ("answer",):
            action, text, reason = checked("A|" + calc["answer"], question, ids)
            checks["math_redraft"] = True
    if reason != "protocol" or action not in ("answer", "insufficient"):
        return action, text, checks
    base = original_review(question, action, text, selected, calc, committed=committed)
    fact_check = facts.review(question, selected, action, text, calc, committed, base)
    # Both gap checks project independent known facts from the same rows.
    # Choose one rendering owner. A confirmed gap must survive field repairs.
    docs = missing._sources(selected)
    extra = missing._gaps(question, docs)
    attrs = gaps._detect(question, docs) if not committed else {}
    prior = (missing.review(question, selected, action, text, calc, committed, fact_check, extra)
             if extra and not attrs else fact_check)
    def changed(old, new):
        return (old["action"], old["answer"]) != (new["action"], new["answer"])
    precise = prior if attrs else fields.review(question, selected, action, text, calc, committed, prior)
    verdict = (gaps.review(question, selected, action, text, calc, committed, precise, attrs, extra)
               if attrs else precise)
    if committed and not verdict["answer"].startswith(committed):
        verdict = prior
        checks["protected_prefix"] = True
    proposed = verdict["action"], verdict["answer"]
    checks.update(validation=verdict["reason"], revised=proposed != (action, text),
                  calc_used=verdict["calc_used"], flag_count=len(verdict["flags"]),
                  original_check=base["reason"], prior_check=prior["reason"],
                  field_check=precise["reason"], fields_changed=changed(prior, precise),
                  gaps_changed=changed(precise, verdict), facts_changed=changed(base, fact_check),
                  missing_changed=changed(fact_check, prior))
    if checks["revised"]:
        tag = {"answer": "A|", "insufficient": "M|"}[verdict["action"]]
        action, text, checks["repair_guard"] = checked(tag + verdict["answer"], question, ids)
    return action, text, checks


def bind_fields(question, selected, result, calc, committed, verified):
    action, text, checks = verified
    checks["binding"] = "kept"
    if (committed or not selected or result["finish"] != "stop" or calc
            or checks["guard"] != "protocol" or action not in {"answer", "insufficient"}
            or checks.get("validation") in {"untrusted_quote", "policy", "unsupported_verdict",
                                            "attribute_partial", "attribute_gap", "missing_partial",
                                            "missing_attribute", "overview"}
            or checks.get("repair_guard", "protocol") != "protocol"):
        return action, text, checks
    replacement = resolve(question, selected, action, text, calc)
    if not replacement:
        return action, text, checks
    mode, body, source = replacement
    prefix = {"answer": "A|", "insufficient": "M|"}[mode]
    if checked(prefix+body, question, list(selected)) != (mode, body, "protocol"):
        checks["binding"] = "rejected"
        return action, text, checks
    checks.update(binding=source, prior_validation=checks.get("validation"),
                  validation=source, revised=True, repair_guard="protocol")
    return mode, body, checks


def repair_answer(question, selected, result, calc, committed):
    args=(question,selected,result,calc,committed)
    verified = verify_fields(*args)
    action,text,checks=bind_fields(*args, verified)
    checks.update(local="kept",local_changed=False)
    if (calc or not selected or result["finish"]!="stop" or checks["guard"]!="protocol"
            or checks.get("repair_guard","protocol")!="protocol"
            or checks.get("validation") in {"policy","unsupported_verdict","untrusted_quote"}
            or action not in ("answer","insufficient") or not text.startswith(committed)):
        return action,text,checks
    mode,body=action,text
    reasons=[]
    if "prior_validation" in checks and action=="answer":
        old_mode,previous,_=verified
        if old_mode=="answer":
            body=retain(question,selected,previous,text)
            if body!=text:
                reasons.append("preserve")
    if mode=="answer":
        revised=role_fix(question,selected,body,committed)
        if revised!=body:
            body=revised
            reasons.append("value_role")
        extra=recover_gap(question,selected,result["raw"],body)
        if extra:
            mode,body="insufficient",extra
            reasons.append("restore_missing")
    candidate=repair(question,selected,mode,body,committed)
    if candidate:
        mode,body,operation=candidate
        reasons.append(operation)
    if not reasons or (action,text)==(mode,body):
        return action,text,checks
    tag={"answer":"A|","insufficient":"M|"}[mode]
    if (not body.startswith(committed) or len(body)>900 or
            checked(tag+body,question,list(selected))!=(mode,body,"protocol")):
        checks["local"]="abstained"
        return action,text,checks
    checks.update(local="+".join(reasons),local_changed=True,before_local=checks.get("validation"),
                  validation="local",revised=True,repair_guard="protocol")
    return mode,body,checks
