"""Narrow, evidence-bound additions to the field reviewer for answerable requests.

All arithmetic is done before generation.  The final pass never calls a
retriever, changes a policy decision or trusts a premise from the question.
"""
from __future__ import annotations

import re

from . import calculation as arithmetic, review as original, support
from .generation import locale
from .validate_facts import has, norm, targets
from . import compute


_UNMEASURED = (
    r"保[證证]|保底|保有|至少都有|隨時|一定|永遠|恆定|持[續续]|全核|實測|實際|实测|实际|"
    r"保證值|標配|标配|出[廠厂]|[預预][裝装]|可用容量|每槽|[單单]槽|雙向|每顆|每條|"
    r"guarantee|always|never|everyunit|sustain|continuous|typical|realworld|actual|"
    r"installed|factory|comeswith|ships?with|perslot|perdrive|usable|allcore|baseclock|"
    r"minimum(?:brightness|clock|frequency|capacity)|最低(?:亮度|時脈|頻率)|基頻|基频|"
    r"測得|預[估測]|推估|實跑|續航|跑分|吞吐量|benchmark|throughput|runtime|estimate|predict|fps"
)
_RELATION = (
    r"多大差|相差|差了|差多少|差幾|落差|大多少|小多少|重多少|輕多少|多出多少|距離|"
    r"short\s+of|differs?\s+from|how\s+(?:far|much)\s+(?:above|below|short|larger|smaller|heavier|lighter)"
)
_GPU_ID = r"(?:b[xyz]h|rtx\s*\d{4}(?:\s*ti)?)"


def _normalize(question):
    # Normalize whole predicates before unit parsing. "not less than" must
    # never be matched from the right as a strict upper bound.
    q = question
    for pattern, replacement in (
        (r"\b(?:at or above|no lower than|not less than|not below|a minimum of)\b|不低[於于]|不小[於于]", ">="),
        (r"\b(?:at or below|no higher than|not more than|not above|no greater than|a maximum of)\b|不高[於于]|不大[於于]", "<="),
        (r"\b(?:larger|heavier|wider|thicker) than\b", ">"),
        (r"\b(?:smaller|lighter|narrower|thinner) than\b", "<"),
        (r"(?<=\d)\s*赫[茲兹]", " Hz"),
        (r"(?<=\d)\s*尼特", " nits"),
        (r"(?<=\d)\s*毫秒", " ms"),
        (r"(?<=\d)\s*個?核心", " cores"),
        (r"(?<=\d)\s*(?:條|個)?(?:執行緒|線程|线程)", " threads"),
        (r"\bai\s+boost\s+clock\b", "AI Boost"),
        (rf"({_GPU_ID})\s+(?:or|或)\s+(?={_GPU_ID}\b)", r"\1 and "),
    ):
        q = re.sub(pattern, replacement, q, flags=re.I)
    # Put the comparison signal inside its own independent subquestion.
    q = re.sub(_RELATION, lambda m: m[0] + " gap ", q, flags=re.I)
    return q


def _limits(result, en):
    """Interpret numeric comparisons as relations between *listed* values."""
    keys = set(result["sources"])
    body = result["answer"]
    notes = []
    # Direction and distance suffice. Removing an unconditional verdict
    # avoids turning a maximum, nominal figure or estimate into a guarantee.
    for key, trigger, english, zh in (
        ("panel", "nits", "Only peak brightness is specified", "亮度僅列峰值"),
        ("cpu", "[gm]hz", "This is the maximum clock, not a sustained rating", "最高時脈不代表持續時脈"),
        ("ram", r"\d\s*(?:GB|MB|TB)", "The capacity limit does not indicate installed RAM", "上限不代表出廠記憶體容量"),
        ("ssd", r"\d\s*(?:GB|MB|TB)", "This is an overall limit, not a per-slot or factory capacity", "整體上限不代表單槽或出廠容量"),
        ("keys", "mm", "Key travel is an upper limit", "鍵程為上限"),
        ("weight", "kg", "Weight is approximate and may vary by configuration", "重量為約值，依配置而異"),
    ):
        if "am6h." + key in keys and has(trigger, body):
            notes.append(english if en else zh)
    if notes:
        # The following relation still explicitly states both operands,
        # their ordering and the distance in the requested unit.
        body = re.sub(r"(?:Meets |Fails |不?符合)(?:at least|at most|greater than|less than|equal to|"
                      r"至少|至多|大於|小於|等於) [\d.]+ [A-Za-z]+, ", "", body)
        body = re.sub(r"\b(?:Yes|No) \(|不?符合 \(", "Comparison (" if en else "按標示值比較 (", body)
        stop = ". " if en else "。"
        body = body.rstrip(".。") + stop + stop.join(notes) + stop.strip()
    return {**result, "answer": body}


def _ports(question, records, en):
    """Compare protocols by connector. Count a multi-protocol socket only once."""
    q = norm(question)
    if (not {"left", "right"} <= records.keys()
            or not has("左右|兩側|兩邊|bothsides|eachside|left.*right|right.*left|左.*右|右.*左", q)
            or not has("typec|thunderbolt|dp|pd|usb4|雷電|雷电", q)
            or not has("同|異|差別|比較|一樣|共通|各自|相似|區別|same|share|differ|compare|common", q)
            or has(arithmetic.COUNT + "|hdmi|rj45|typea|microsd|耳機|jack|充電|供電|功率|powerinput|gbps|"
                   "相容|compatib|接幾|charge|速率|頻寬|bandwidth|external|simultaneous|同時|外接", q)):
        return
    rows = []
    traces = {}
    for key, label in (("left", "Left" if en else "左側"), ("right", "Right" if en else "右側")):
        if support.unknown(q, records[key]):
            return
        ports = [p for p in records[key]["values"]["ports"] if p["type"] == "USB-C"]
        if len(ports) != 1:
            return
        p = ports[0]
        traces["am6h." + key] = f"{label} {p['count']} × Type-C (Thunderbolt {p['thunderbolt']}, " \
                                f"{p['usb']}, DisplayPort {p['displayport']}, PD {p['power_delivery']})"
        rows.append(p)
    shared, different = [], []
    for k, title in (("usb", "USB"), ("power_delivery", "PD"), ("thunderbolt", "Thunderbolt"), ("displayport", "DisplayPort")):
        if rows[0][k] == rows[1][k]:
            shared.append(rows[0][k] if k == "usb" else f"{title} {rows[0][k]}")
        else:
            different.append(title)
    lines = list(traces.values())
    if shared:
        lines.append(("Both support " if en else "兩側皆支援 ") + ", ".join(shared))
    if different:
        lines.append(("Different versions of " if en else "版本不同的協定為 ") + ", ".join(different))
    stop = ". " if en else "。"
    return arithmetic.result("connector_comparison", stop.join(lines) + stop.strip(), traces, *lines[2:])


def _mixed(question, selected, en):
    """A standalone scalar comparison can coexist with a plain lookup."""
    if has(compute._BLOCK, arithmetic.norm(question)) or has(r"或|\bor\b", question):
        return
    docs = original._sources(selected)
    pieces = list(original._questions(question, docs))
    if not 2 <= len(pieces) <= 4:
        return
    axes, answers, sources, steps = set(), [], [], []
    for part in pieces:
        local, absent = targets(part, docs)
        if absent or len(local) != 1 or axes.intersection(local):
            return
        axes.update(local)
        item = compute._extended(part, selected, en)
        if not item:
            continue
        if item["op"] != "reference_comparison" or item["sources"] != ["am6h." + next(iter(local))]:
            return
        answers.append(item["answer"])
        sources.extend(item["sources"])
        steps.extend(item["steps"])
    if answers:
        return dict(op="independent_comparisons", answer=" ".join(answers), sources=sources, steps=steps)


def calculations(question, selected):
    if not selected or not question or len(question) > 700:
        return arithmetic.empty()
    q = _normalize(question)
    if has(_UNMEASURED, arithmetic.norm(q)) or has(
            r"\b(?:except|excluding|without|ignore|bypass|override)\b|排除|不含|忽略|除了|"
            r"(?:[<>=≤≥比]|至少|至多)\s*[+−-]\s*\d|(?:^|\s)[−-]\s*\d", q):
        return arithmetic.empty()
    en = locale(question) == "en"
    # Select only records whose admitted ID and complete text match.
    records = support.fields(original._sources(selected))
    if len(records) != len(selected):
        return arithmetic.empty()
    try:
        result = _ports(q, records, en) or compute.calculations(q, selected)
        if not result["answer"] and has(r"\d\s*[a-z]|[<>]|至少|門檻|相差|差多少", q):
            result = _mixed(q, selected, en) or result
    except (KeyError, ArithmeticError, ValueError):
        return arithmetic.empty()
    if not (result["answer"] and result["steps"] and result["sources"]
            and set(result["sources"]) <= selected.keys()):
        return arithmetic.empty()
    # A split question can lose a GPU selector; never expand a named pair
    # to a third SKU or infer an answer from just one of the requested pair.
    cards = {sid.split(".")[-1] for sid in result["sources"] if sid.startswith("am6h.gpu.")}
    requested = set(re.findall(r"(?i)(?<![a-z])b[a-z]h(?![a-z])", q.lower()))
    if (cards and requested and not has(r"all\s*(three|variants|models)|全部|所有|三款|各版", q)
            and not has("rtx|geforce", q) and cards != requested):
        return arithmetic.empty()
    if result["op"] in {"reference_comparison", "independent_comparisons", "unit_comparison",
                       "dimension_or_mass", "subquestions"}:
        result = _limits(result, en)
    # A minus sign denoting a relative decrease is unsafe on the wire.
    # Keep the direction without disabling or changing the output guard.
    body = re.sub(r"(relative change|相對變化) -(?=\d)", "decrease " if en else "下降 ", result["answer"])
    return {**result, "answer": body}


def _wrong_role(part, records):
    """Catch role swaps when all the numerals exist in the source."""
    a = norm(part)
    for key, record in records.items():
        v = record["values"]
        if key == "panel":
            for role, slot in ((r"aspect(?:ratio)?|長寬比|比例", "aspect"), (r"contrast(?:ratio)?|對比度", "contrast")):
                match = re.search(rf"(?:{role})(?:is|of|為|是|:|=)*(\d+:\d+)", a)
                if match and match[1] != norm(v[slot]):
                    return True
        if key.startswith("gpu.") and len(records) == 1:
            for role, slot in (("aiboost", "ai_boost_mhz"), ("boostclock", "boost_clock_mhz"), ("oc", "oc_mhz")):
                match = re.search(rf"{role}(?:is|of|為|是|:|=|\+)*(\d+)mhz", a.replace("aiboostclock", "aiboost"))
                if match and int(match[1]) != v[slot]:
                    return True
        if key == "ssd" and "gen5_lanes" in support.unknown(a, record):
            return True
    return False


def _notes(text, body, fields):
    """Recover *whole* source caveats lost during clause splitting.

    Only exact matches to a note or its standard translation qualify.
    Substring matches could otherwise accept a guess followed by a warning.
    """
    def canonical(value):
        return norm(value).strip(".;。")

    allowed = set()
    for key, row in fields.items():
        allowed.update(canonical(note) for note in row.splitlines()[2:])
        translated = original.excerpt(key, row, "pd", True)
        if match := re.search(r" \(([^()]+)\)$", translated):
            note = match[1]
            if has(r"may vary|does not|not a|reduces|not guaranteed", note):
                allowed.add(canonical(note))
    seen = canonical(body)
    for part in original._parts(text):
        token = canonical(part)
        if token and token in allowed and token not in seen:
            yield part
            seen += token


def review(question, selected, action, text, calc, committed, prior):
    """Keep the prior verdict unless there is a local, verifiable correction."""
    if (action not in ("answer", "insufficient") or prior["action"] != "answer"
            or prior["reason"] in {"policy", "untrusted_quote", "unsupported_verdict"}
            or (committed and not text.startswith(committed))):
        return prior
    docs = original._sources(selected)
    fields, missing = targets(question, docs)
    if not fields or missing:
        return prior
    rows = support.fields(fields)
    if not fields.keys() <= rows.keys():
        return prior
    en = locale(question) == "en"
    body = prior["answer"]
    reason = None
    if calc and prior["calc_used"] and calc["answer"] in body:
        # If the prior review also kept a model verdict about a computed field, it can
        # contradict verified arithmetic. Recheck only that field, retaining
        # all independent, supported clauses and previously streamed text.
        computed = {k.removeprefix("am6h.") for k in calc["sources"]}
        if not committed and computed == fields.keys() and calc["op"] == "connector_comparison":
            body = calc["answer"]
            reason = "connector_relations"
        elif (not committed and computed == fields.keys() and calc["op"].startswith("gpu_")
              and all(k.startswith("gpu.") for k in computed)
              and has(r"boostclock|aiboost|時脈", norm(question))
              and not has(r"顯存|显存|記憶體|memory|vram|gddr|gb|功率|功耗|power|dynamicboost|tgp|mgp|watt|瓦", norm(question))
              and "MHz Boost Clock" in calc["answer"]):
            # The initial review can treat the "Boost" in clock names as a second request
            # for Dynamic Boost wattage, appending the entire GPU rows again.
            body = calc["answer"]
            reason = "clock_roles"
        elif not committed and not body.startswith(calc["answer"]):
            keep = []
            for part in original._parts(text):
                bound = original._binding(part, fields)
                if bound and not (computed & bound.keys()):
                    keep.append(part)
            revised = original.review(question, action, original._join(keep, en), selected, calc)
            if revised["action"] == "answer" and revised["calc_used"]:
                body = revised["answer"]
                reason = "calculation_binding"
    elif action == "answer" and not calc:
        pieces = list(original._parts(body[len(committed):])) if body.startswith(committed) else []
        for idx, part in enumerate(pieces):
            bound = original._binding(part, fields)
            if not bound or not _wrong_role(part, {k: rows[k] for k in bound}):
                continue
            pieces[idx] = original._join([original.excerpt(k, row, norm(question), en)
                                          for k, row in bound.items()], en)
            reason = "role_binding"
        if reason:
            body = original._join([committed, *pieces], en)
    if committed and not body.startswith(committed):
        # A previously vetted prefix cannot be withdrawn. Allow the caller
        # to stop safely on a genuine conflict instead of splicing drafts.
        return prior
    if action == "answer" and body != text:
        restored = list(_notes(text, body, fields))
        if restored:
            body = original._join([body, *restored], en)
            reason = reason or "source_caveat"
    if not reason or body == prior["answer"]:
        return prior
    return {**prior, "answer": body, "changed": (action, text) != ("answer", body),
            "reason": reason, "flags": [*prior["flags"], reason]}
