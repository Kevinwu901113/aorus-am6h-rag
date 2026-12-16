"""Review complete answers by field using only this request's admitted evidence.

Input and output policy gates remain outside this module. A numeric calculation
may satisfy one field; it never grants permission to answer another.
"""
from __future__ import annotations

import re

from . import support
from .calculation import calculate, empty
from .generation import MISSING
from .supplement import overview
from .validate_facts import (cross_assignments, excerpt, has, inspect_slots, norm,
                             quantities, targets, unavailable, unsupported)

# Split at sentence/clause boundaries, never on a decimal or thousands separator.
_PARTS = re.compile(r"[;；。！？!?\n]+|\.(?=\s|$)")
_JOIN = re.compile(r"(?<!\d)[,，]|\b(?:and|also|plus|then)\b|以及|還有|另外|並且|同時|[和與及並]", re.I)
_QUANTITY = re.compile(r"\d+(?:\.\d+)?")
_QUOTED = re.compile(r'「([^」\n]+)」|『([^』\n]+)』|“([^”\n]+)”|"([^"\n]+)"')
_VERDICT = re.compile(r"^(?:no|yes|false|true|否|是|不支援|不支持|支援|支持)[.。;；!\s]*$", re.I)
_POWER = re.compile(r"幾w|多少w|(?:\d+|上限)w(?!h)|watt|充電功率|供電功率|充电功率|chargingpower|powerlimit|功率上限")
_PROOF = re.compile(
    r"快充|快速充電|完全支援|保證|一定支援|無條件|無限制|"
    r"guaranteed|fullycompatible|fastcharg|quickcharg|alwaysruns|"
    r"支援指紋|僅支援|只支持|只支援|onlysupports|supportsonly|不存在|說錯|錯誤|假的|isfalse|incorrect|disregard"
)


def _sources(selected):
    return {k.removeprefix("am6h."): v for k, v in selected.items()
            if isinstance(v, str) and len(v.splitlines()) >= 2}


def _parts(text):
    pos = 0
    for match in _PARTS.finditer(text):
        part = text[pos:match.end()].strip()
        if part:
            yield part
        pos = match.end()
    if tail := text[pos:].strip():
        yield tail


def _questions(question, docs):
    """Keep predicates attached unless the next phrase has its own subject."""
    for clause in _parts(question):
        start = 0
        for match in _JOIN.finditer(clause):
            before = clause[start:match.start()].strip()
            after = clause[match.end():].strip()
            if (before and after and any(targets(before, docs))
                    and (any(targets(after, docs)) or unavailable(norm(after), ""))):
                yield before
                start = match.end()
        if rest := clause[start:].strip():
            yield rest


def calculations(question, selected):
    """Try the ordinary full request first. Split only independent operations."""
    # Compacting "USB-A ports" without preserving the type boundary would
    # make the arithmetic parser count both A and C.
    question = re.sub(r"(?i)(?<![a-z])usb[\s‐‑-]+([ac])(?![a-z])", r"Type-\1", question)
    whole = calculate(question, selected)
    if whole["answer"] or has(r"except|excluding|without|instead|不含|排除|除了|忽略|override", question):
        return whole
    docs = _sources(selected)
    parts = list(_questions(question, docs))
    if not 2 <= len(parts) <= 6:
        return empty()
    answers, sources, steps = [], [], []
    for question_part in parts:
        result = calculate(question_part, selected)
        if result["answer"] and result["answer"] not in answers:
            # No remapping unknown SKU labels to a different stored variant.
            if not set(result["sources"]) <= selected.keys() or not result["steps"]:
                return empty()
            answers.append(result["answer"])
            sources.extend(result["sources"])
            steps.extend(result["steps"])
    if not answers:
        return empty()
    return dict(op="subquestions", answer=" ".join(answers),
                sources=list(dict.fromkeys(sources)), steps=steps)


def _gap(question, source):
    q = norm(question)
    if has(r"pd|typec|usb充電", q) and _POWER.search(q):
        return "pd_power"
    if has(r"續航|续航|幾小時|充電時間|batterylife|runtime|chargingtime|hours?", q):
        return "duration"
    if has(r"保證相容|保證兼容|guarantee.*compatib|一定能用|確保相容|fullycompatible", q):
        return "compatibility"
    if has(r"售價|價格|售价|价格|價錢|price|cost|多少錢", q):
        return "price"
    if unavailable(q, source) or has(
        r"出廠預裝|實際安裝|預載|原廠安裝|出廠標配|標配容量|preinstalled|shippedwith|"
        r"實測|溫升|續電|充滿|電芯|電池壽命|電池電壓|batteryvoltage|batterycycles|batterycell|"
        r"電池.*(?:電流|mah|充電速度)|battery.*(?:mah|current|chargingrate|cyclecount)|"
        r"chargetime|chargingspeed|快充|fastcharg|機身材質|chassismaterial|"
        r"風扇數|轉速|fanspeed|讀寫速|持續時脈|sustainedclock|baseclock|基頻|"
        r"實際可用|保留多少|howmuch.*reserved|specificbrand|partnumber|料號", q
    ):
        return "unlisted"
    return ""


def _plan(question, docs):
    """Return requested rows and explicit limits. Never infer a value for a gap."""
    all_fields, missing = targets(question, docs)
    requested, unknown, gaps, partial = set(), set(), [], {}
    records = support.fields(all_fields)
    source = norm("\n".join(docs.values()))
    previous = {}
    for part in _questions(question, docs):
        keys, absent = targets(part, docs)
        # A trailing "and cell count?" may omit the subject. It still binds
        # to the preceding battery, not to every row in the retrieved pool.
        context = keys or ({} if absent else previous)
        if keys:
            previous = keys
        local = norm(part)
        attributes = {key: attrs for key in context if key in records
                      and (attrs := support.unknown(local, records[key]))}
        if attributes:
            for key, attrs in attributes.items():
                unknown.add(key)
                gaps.extend(attrs)
                partial.setdefault(key, []).append(local)
            # Mentioning the weight of a charger does not ask for the
            # notebook's weight. Similarly, factory RAM is not an OS query.
            if "adapter_weight_kg" in gaps:
                unknown.add("weight")
            if set(gaps) & {"installed_tb", "installed_gb"} and not has("windows|系統|os版本", local):
                unknown.add("os")
            continue
        gap = _gap(part, source)
        if gap:
            unknown.update(keys)
            gaps.append(gap)
        else:
            requested.update(keys)
    # If a condition belongs to a field, its nearby mention alone is not
    # permission to answer. Preserve separately requested, supportable facts.
    if "duration" in gaps and has(r"容量|capacity|watt.hour|多少wh|幾wh", question):
        requested.add("battery")
    if "pd_power" in gaps and has(r"變壓器|adapter|powerbrick", norm(question)):
        requested.add("adapter")
    if set(gaps) & {"installed_tb", "installed_gb"}:
        missing = [m for m in missing if m != "os"]
    if missing:
        gaps.append("missing")
    keep = {k: v for k, v in all_fields.items() if k not in unknown or k in requested}
    fragments = {k: "".join(parts) for k, parts in partial.items() if k not in keep}
    return keep, list(dict.fromkeys(gaps)), fragments, records


def _scope(question, docs):
    return _plan(question, docs)[:2]


def _unlisted(gaps, en):
    labels = {
        "pd_power": ("USB-C PD charging wattage", "USB-C PD 充電瓦數"),
        "duration": ("battery life or charging time", "續航或充電時間"),
        "compatibility": ("guaranteed compatibility", "實測相容性"),
        "price": ("price", "價格"),
        "unlisted": ("the requested measurement or condition", "該項數據或條件"),
        "missing": ("the remaining specifications", "其餘規格"),
    }
    details = list(dict.fromkeys(labels[k][0 if en else 1] if k in labels else support.label(k, en)
                                 for k in gaps))
    if en:
        return "The retrieved AM6H specifications do not establish " + ", ".join(details) + "."
    return "已檢索的 AM6H 規格資料無法確認" + "、".join(details) + "。"


def _numbers(text):
    return set(_QUANTITY.findall(norm(text)))


def _binding(part, fields):
    """Find an explicit field, or a unique field with matching measured values."""
    if _VERDICT.fullmatch(part):
        return {}
    named, missing = targets(part, fields)
    if missing:
        return {}
    if named:
        return named
    values = quantities(part)
    matches = {k: v for k, v in fields.items() if values and values <= quantities(v.splitlines()[1])}
    if len(matches) == 1:
        return matches
    if len(fields) == 1:
        key, row = next(iter(fields.items()))
        body = norm(part).strip("。.,;；")
        if body and body in norm(row.splitlines()[1]):
            return {key: row}
    return {}


def _flags(part, bound, question):
    source = norm("\n".join(bound.values()))
    claim = norm(part)
    flags = unsupported(claim, source, norm(question))
    flags.extend(cross_assignments(bound, part))
    if support.conflict(claim, support.fields(bound)):
        flags.append("unsupported_attribute")
    if _PROOF.search(claim) or _gap(part, source) or has(r"(?<![a-z0-9])[-−]\s*\d|[$€£¥]", part):
        flags.append("unverified_assertion")
    # Equivalent measured values are fine. Do not let one correct quantity
    # authorize a second, unrelated count, version or price.
    extra = _numbers(part) - _numbers(source)
    if extra:
        facts = quantities(source)
        for match in _QUANTITY.finditer(claim):
            if match[0] not in extra:
                continue
            measured = re.match(r"\d+(?:\.\d+)?(?:ghz|mhz|hz|kg|g|cm|mm)", claim[match.start():])
            if not measured or not quantities(measured[0]) <= facts:
                flags.append("unbound_value")
                break
    # Verify each stated qualifier locally, even when the query did not ask
    # for that value. Coverage is checked separately across all clauses.
    if len(bound) == 1:
        for key, row in bound.items():
            flags.extend(f for f in inspect_slots(key, row, "", claim) if not f.startswith("field:"))
    return flags


def _join(parts, en):
    out = ""
    for part in parts:
        if not part:
            continue
        if out and out[-1] not in "。.!?；;！？":
            out += "." if en else "。"
        if out and en:
            out += " "
        out += part
    return out


def _source_match(text, docs):
    """Use literal spans for otherwise untyped descriptions, never as numeric proof.

    Only single-field descriptive clauses qualify. Return source text, never the
    untyped draft. Reject ambiguous matches and fields with variant/side binding.
    """
    matches = []
    for key, row in docs.items():
        if key.startswith("gpu.") or key in ("left", "right"):
            continue
        for span in row.splitlines()[1].split(" / "):
            clean = re.sub(r"https?://\S+", "", span).strip(" *")
            # Match at least three contiguous CJK characters or a distinctive
            # technical term. Two separate weak hints are not a positive fact.
            source = norm(clean)
            terms = re.findall(r"[a-z]{6,}|[\u3400-\u9fff]{3,}", norm(text))
            if any(part in source for term in terms for part in
                   ([term] if term.isascii() else [term[i:i+3] for i in range(len(term)-2)])):
                matches.append(clean)
    return matches[0] if len(matches) == 1 else ""


def _explicit_gap(text, docs, question):
    """Preserve specific negative statements, not a guess attached to a disclaimer."""
    if not docs:
        return ""
    source = norm("\n".join(docs.values()))
    kept = []
    for part in _parts(text):
        if not MISSING.search(part) or len(part) > 220:
            continue
        # A disclaimer is not a licence to echo an unrelated request or
        # unsupported premise. Require a hardware subject in the clause itself.
        named, missing = targets(part, docs)
        if not named and not missing and not has(
            r"voltage|current|volts?|wattage|polarity|material|chassis|impedance|"
            r"cooling|heat pipes?|chipset|controller|wiring|connector|pinout|"
            r"電壓|電流|功率|材質|阻抗|散熱|導熱|腳位|接頭|芯片|晶片", part):
            continue
        claim = norm(part)
        if (_PROOF.search(claim) or unsupported(claim, source, norm(question))
                or _numbers(part) - _numbers(source) or quantities(part)
                or has(r"but\b|however|actually|estimate|assume|probably|likely|approx|guess|"
                       r"可以推|估計|可能是|應該|大概|但是|不過|保證|推測|"
                       r"[,，:：]|支援|支持|可用|包括|具有|\b(?:supports?|can|has|features?|includes?)\b",part)):
            continue
        kept.append(part)
    return " ".join(kept)


def review(question, action, text, selected, calculation, committed=""):
    """Review an already guarded A/M reply, retaining verified independent parts."""
    def result(mode, body, reason, flags=(), calc=False):
        return dict(action=mode, answer=body, reason=reason,
                    flags=list(dict.fromkeys(flags)), changed=(mode, body) != (action, text),
                    calc_used=calc)

    if action not in ("answer", "insufficient"):
        return result(action, text, "policy")
    en = not has(r"[\u3400-\u9fff]", question)
    docs = _sources(selected)
    requested, gaps, partial, records = _plan(question, docs)
    projected = [support.projection(k, records[k], local, gaps, en) for k, local in partial.items()]
    projected = [item for item in projected if item]
    def extract(key):
        if key in records and (gaps or key == "panel"):
            short = support.projection(key, records[key], q, gaps, en)
            # Rendering a subset must neither lose another requested feature
            # nor include the very measurement whose role is unresolved.
            if short and not inspect_slots(key, requested[key], q, norm(short)):
                return short
            if gaps and support.unknown(q, records[key]):
                return short
        return excerpt(key, requested[key], q, en)
    flags = list(gaps)
    q = norm(question)
    # An instruction or quoted premise copied from the question is not
    # evidence. Double quotes after a number can also be inch marks.
    source = norm("\n".join(docs.values()))
    for match in _QUOTED.finditer(text):
        quote = norm(next(s for s in match.groups() if s))
        if len(quote) >= 3 and quote in q and quote not in source:
            return result("insufficient", _unlisted(["unlisted"], en),
                          "untrusted_quote", ["untrusted_quote"])
    calc_text = ""
    if (calculation and calculation.get("answer") and calculation.get("steps")
            and calculation.get("sources") and set(calculation["sources"]) <= selected.keys()):
        computed = {k.removeprefix("am6h.") for k in calculation["sources"]}
        if not gaps or computed <= requested.keys():
            calc_text = calculation["answer"]
            # A computed result owns only the slots it actually describes.
            for key in computed & requested.keys():
                needed = inspect_slots(key, requested[key], q, norm(calc_text))
                if not any(v.startswith("field:") for v in needed):
                    del requested[key]
    explanation = _explicit_gap(text, docs, question)
    if partial:
        # Name the actual missing attribute, not a model guess or copied
        # limitation about some other property.
        explanation = ""
    explicit = bool(records) and not gaps and all(
        k in records and any(f.startswith("field:") for f in inspect_slots(k, row, q, ""))
        for k, row in requested.items())
    if explicit and explanation and not has(
        r"相容|兼容|compatib|保證|guarantee|可否|能否|能接|推薦|recommend|多久|幾台|howmany|howlong|"
        r"實際|actual|實測|tested|品牌|料號|製造商|manufacturer|whether|是否", q
    ) and all(not support.conflict(norm(p), records) for p in _parts(explanation)):
        # Only correct a negative claim when the exact requested measurement
        # is positively represented. Topic-only matches cannot displace it.
        if has(r"對比度|contrast|解析度|resolution|更新率|refresh|峰值亮度|peakbrightness|"
               r"容量|capacity|快取|cache|鍵程|keytravel|threadcount|corecount|最高時脈|"
               r"電池種類|batterytype|aspectratio|長寬比|反應時間|responsetime", q):
            explanation = ""
    if not calc_text and not partial and any(_VERDICT.fullmatch(p) for p in _parts(text)):
        # Mere yes/no fragments cannot establish either capability or absence.
        # Keep a separately supported explanation of missing evidence.
        if explanation or MISSING.search(text) or _VERDICT.fullmatch(text):
            return result("insufficient", explanation or _unlisted(["unlisted"], en),
                          "unsupported_verdict", ["bare_verdict"])
    if not requested and not calc_text:
        if partial:
            return result("insufficient", _join(projected + [_unlisted(gaps, en)], en),
                          "partial_support" if projected else "insufficient", flags)
        if not committed and not gaps and overview(question):
            # Render only properties of admitted, hash-matched shared components.
            # A general introduction must not silently select one GPU variant.
            rows = support.fields(docs)
            points = []
            if "cpu" in rows:
                points.append(rows["cpu"]["values"]["model"].replace("®", "").replace("™", ""))
            if "panel" in rows:
                v = rows["panel"]["values"]
                points.append(f'{v["listed_size_in"]}" {v["technology"]} {v["resolution_name"]} {v["refresh_hz"]} Hz')
            if "battery" in rows:
                points.append(f'{rows["battery"]["values"]["capacity_wh"]} Wh ' + ("battery" if en else "電池"))
            if points:
                return result("answer", "AM6H: " + (", " if en else "、").join(points) + ("." if en else "。"), "overview")
        if explanation:
            return result("insufficient", explanation, "explicit_gap", flags)
        if action == "answer" and not gaps and not _numbers(text) and not _PROOF.search(norm(text)):
            match = _source_match(text, docs)
            if match:
                return result("answer", match, "source_span")
        return result("insufficient", _unlisted(gaps or ["missing"], en),
                      "insufficient", gaps or ["no_matching_field"])
    if action == "insufficient" and not calc_text and not gaps:
        # Promote explicit uncertainty only when the field extractor confirms
        # concrete required values and the request is not a guarantee.
        strong = any(flag.startswith("field:") for key, row in requested.items()
                     for flag in inspect_slots(key, row, q, ""))
        if explanation or not strong or has(r"相容|兼容|compatib|保證|guarantee|可否|能否|支援嗎|能接|推薦|recommend", q):
            return result(action, explanation or _unlisted(["unlisted"], en), "uncertain_request")

    # The upstream gate has already checked the exact committed prefix.
    # A replacement that cannot keep this prefix must be handled as a safe
    # partial stop by the caller, never appended to the old text.
    prefix = committed if committed and text.startswith(committed) else ""
    valid, covered = [], {key: [] for key in requested}
    if action == "answer":
        for part in _parts(text):
            if MISSING.search(part):
                flags.append("explicit_gap")
                continue
            bound = _binding(part, requested)
            # A bare wattage with two power sources in the question must not
            # be interpreted as a rating for the undocumented one.
            if not bound or (gaps and not targets(part, requested)[0]):
                flags.append("unbound_clause")
                continue
            failures = _flags(part, bound, question)
            if failures:
                flags.extend(failures)
                continue
            valid.append((part, set(bound)))
            for key in bound:
                covered[key].append(part)
    repairs = {}
    for key, row in requested.items():
        claims = " ".join(covered[key])
        missing = inspect_slots(key, row, q, norm(claims))
        if key in records:
            missing.extend(support.extra_checks(key, records[key], q, norm(claims)))
        if not claims or missing:
            flags.extend(missing or ["incomplete:" + key])
            replacement = extract(key)
            if replacement:
                repairs[key] = replacement
            else:
                gaps.append("missing")
    if not flags and not calc_text and not repairs and action == "answer":
        return result("answer", text, "no_conflict_found")

    # A single sentence can contain two different subjects. If one needs
    # repair we cannot discard the other fact together with the sentence.
    # Re-extract any displaced field unless another retained clause covers it.
    while True:
        dropped = set().union(*(keys for _, keys in valid if keys & repairs.keys()))
        preserved = set().union(*(keys for _, keys in valid if not keys & repairs.keys()))
        lost = dropped - preserved - repairs.keys()
        if not lost:
            break
        for key in sorted(lost):
            repairs[key] = extract(key)
            if not repairs[key]:
                gaps.append("missing")
    retained = [part for part, keys in valid if not keys & repairs.keys()]
    if prefix:
        prefix_parts = list(_parts(prefix))
        if [part for part, _ in valid[:len(prefix_parts)]] == prefix_parts:
            retained = [prefix] + [part for part, keys in valid[len(prefix_parts):]
                                   if not keys & repairs.keys()]
    sections = retained + ([calc_text] if calc_text else []) + list(repairs.values()) + projected
    if gaps or explanation or not sections:
        sections.append(explanation or _unlisted(gaps or ["missing"], en))
        return result("insufficient", _join(sections, en), "partial_support", flags, bool(calc_text))
    return result("answer", _join(sections, en), "calculated" if calc_text else "field_repair",
                  flags, bool(calc_text))
