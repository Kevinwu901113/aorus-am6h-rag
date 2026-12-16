"""Last-mile edits of individual AM6H claims. No lookup beyond admitted rows."""
import re

from . import review, support
from .generation import locale
from .validate_facts import has, norm, targets, TOPIC
from .fields import _SIDES
from .binding import _COMPARE, _OMIT


_GAP = (r"無法|不能|未(?:列|載|提|說|標|知|提供|明|確認)|沒有|不足|不代表|不保證|"
        r"\b(?:unlisted|no|not|cannot|unknown|unclear|insufficient|unavailable|undocumented)\b")
_BOUND = r"最高|最大|上限|峰值|最多|至多|可達|高達|upto|max|limit|peak|ceiling"
_DEC = r"(?<![\d.])\d+(?:\.\d+)?"
_BREAK = re.compile(r"[；;。\n，、]|,(?!\d{3})|\.(?=\s|$)|\band\b|以及|和|與", re.I)
_CARD = r"b[xyz]h|rtx[™\s]*\d{4}(?:\s*ti)?"
_LIMIT = (r"保證|相容|兼容|測試|幾倍|估算|換算|總共|加總|換成|假設|若是|比較快|"
          r"compatib|guarantee|convert|calculate|combined|benchmark|hypothetical")


def _sub(part, pattern, value):
    """A unique local slot is editable. Never choose between two candidates."""
    matches = list(re.finditer(pattern, part, re.I))
    if len(matches) != 1:
        return part
    m = matches[0]
    if norm(m[0]) == norm(value):
        return part
    return part[:m.start()] + value + part[m.end():]


def _quantity(part, unit, value, en, bound=False):
    pattern = _DEC + r"\s*(?:" + unit + r")(?![A-Za-z])"
    if bound and not has(_BOUND, norm(part)):
        value = ("up to " if en else "最高 ") + value
    return _sub(part, pattern, value)


def _device(part, rows, en):
    """Bind physical values within one clause, never through a neighbouring SKU."""
    if has(_GAP, part) or has(r"每槽|單槽|出廠|預裝|per\s*slot|installed|sustained|持續|典型|typical|基頻|base\s*clock", part):
        return part
    owners = {k for k in ("battery", "adapter", "audio", "gpu", "cpu", "ram", "ssd", "keys", "panel", "weight")
              if has(TOPIC[k], part)}
    q = norm(part)
    if "adapter" in owners and not has(r"電池|电池|battery|liion", q):
        owners.discard("battery")  # Wh alone is not a second component.
    if "battery" in rows and "battery" in owners and not owners & {"adapter", "audio", "gpu"}:
        if not has(r"充電|供電|charge|power|功率|輸出|pd", q):
            part = _quantity(part, r"wh|w|瓦時?|watt.hours?", f'{rows["battery"]["values"]["capacity_wh"]} Wh', en)
    if "adapter" in rows and "adapter" in owners and not owners & {"battery", "audio", "gpu"}:
        if not has(r"pd|typec|usb|dock|轉接", q):
            part = _quantity(part, r"wh|w|瓦時?|watts?", f'{rows["adapter"]["values"]["rated_w"]} W', en)
    if "cpu" in rows and "cpu" in owners and "gpu" not in owners:
        v = rows["cpu"]["values"]
        for role, unit in (("cores", r"cores?\b|個?核心|核"), ("threads", r"threads?\b|條?執行緒|線程")):
            part = _sub(part, _DEC + rf"(?=\s*(?:{unit}))", str(v[role]))
        part = _quantity(part, "mb", f'{v["cache_mb"]} MB', en)
        part = _quantity(part, "ghz", f'{v["max_ghz"]} GHz', en, True)
    if "ram" in rows and "ram" in owners and not owners & {"gpu", "ssd"} and not has(r"保留|偵測|reserved|usable|detected", q):
        v = rows["ram"]["values"]
        part = _quantity(part, "gb", f'{v["max_gb"]} GB', en, True)
        part = _quantity(part, "mhz", f'{v["rate_mhz"]} MHz', en)
    if "ssd" in rows and "ssd" in owners:
        part = _quantity(part, "tb", f'{rows["ssd"]["values"]["listed_max_tb"]} TB', en, True)
    if "keys" in rows and "keys" in owners and not has(r"厚|thick|尺寸|dimensions", q):
        part = _quantity(part, "mm", f'{rows["keys"]["values"]["max_travel_mm"]} mm', en, True)
    if "panel" in rows and not has(r"外接|external|hdmi|typec|dp\d", q):
        v = rows["panel"]["values"]
        if "panel" in owners or has(r"刷新|refresh", q):
            part = _quantity(part, "hz", f'{v["refresh_hz"]} Hz', en)
            part = _quantity(part, "ms", f'{v["response_ms"]} ms', en)
        if has(r"nits?|尼特", q):
            peak = "" if has(_BOUND, q) else ("peak " if en else "峰值 ")
            part = _quantity(part, "nits?|尼特", f'{peak}{v["peak_nits"]} nits', en)
    if "weight" in rows and owners == {"weight"} and not has(r"含|with|包裝|shipping|package", q):
        approx = "" if has(r"約|近|~|≈|about|around|approx", q) else ("about " if en else "約 ")
        part = _quantity(part, "kg|公斤", f'{approx}{rows["weight"]["values"]["approx_kg"]} kg', en)
    return part


def _ports(part, rows, side):
    if not side or side not in rows or has(_GAP, part):
        return part
    for p in rows[side]["values"]["ports"]:
        slots = []
        if p["type"] == "USB-C":
            slots = [(r"Thunderbolt[™]?|雷電|雷电|(?<![A-Za-z])TB", p["thunderbolt"]),
                     (r"Display\s*Port[™]?|(?<![A-Za-z])DP", p["displayport"]),
                     (r"Power\s*Delivery|(?<![A-Za-z])PD", p["power_delivery"])]
        elif p["type"] == "HDMI":
            slots = [("HDMI", p["version"])]
        for pattern, expected in slots:
            rx = rf"((?:{pattern})\s*(?:版本|v(?:ersion)?|:|：)?\s*)(\d+(?:\.\d+)?)(?!\d|\.\d|\s*(?:W|瓦|Hz))"
            part = re.sub(rx, lambda m: m[1] + str(expected), part, flags=re.I)
    return part


def _card(part, row, en):
    v = row["values"]
    if has(_GAP, part) or has(r"持續|恆定|sustained|constant|without|不含|變壓器|adapter|speaker|系統記憶體|\bRAM\b", part):
        return part
    model = re.search(_CARD, v["model"], re.I)[0].replace("™", "")
    part = _sub(part, r"RTX[™\s]*\d{4}(?:\s*Ti)?", model)
    part = _quantity(part, "gb", f'{v["vram_gb"]} GB', en)
    part = _sub(part, r"GDDR\d+", v["memory_type"])
    if has(r"\d\s*(?:w\b|瓦)", part):
        cond = "" if "dynamicboost" in norm(part) else " (Dynamic Boost)"
        part = _quantity(part, "w|瓦", f'{v["max_graphics_power_with_dynamic_boost_w"]} W{cond}', en, True)
    # An equation can contain three MHz values. Match the name on its
    # conventional side of the operand instead of replacing every MHz value.
    roles = [(r"AI\s*Boost", "ai_boost_mhz"), (r"Boost\s*Clock", "boost_clock_mhz"), ("OC", "oc_mhz")]
    for label, key in roles:
        rx = rf"({label}\s*(?:為|是|:|：|=|is)?\s*)\d+(?=\s*MHz)"
        if has(rx, part):
            part = re.sub(rx, lambda m: m[1] + str(v[key]), part, flags=re.I)
        elif key != "ai_boost_mhz":
            part = _sub(part, _DEC + rf"(?=\s*MHz\s*{label}\b)", str(v[key]))
    return part


def _edit(text, rows, en, committed):
    out, start, side, card = [], 0, None, None
    for stop in [*_BREAK.finditer(text), None]:
        part = text[start:stop.start() if stop else None]
        sides = [s for s, cue in _SIDES.items() if has(cue, part)]
        if sides:
            side = sides[0] if len(sides) == 1 else None
        names = re.findall(_CARD, part, re.I)
        if names:
            variants = [n for n in names if n.lower().startswith("b")]
            card = None
            if len(variants) == 1 and len(names) <= 2:
                card = rows.get("gpu." + variants[0].lower())
            elif not variants and len(names) == 1:
                card = next((r for r in rows.values() if r["field"] == "gpu" and
                             norm(names[0]) in norm(r["values"]["model"])), None)
        elif has(r"cpu|系統記憶體|記憶體插槽|(?<!g)ddr\d|\bRAM\b|變壓器|adapter|speaker|電池|battery|SSD|耳機|usb|type.c", part):
            card = None
        if start >= len(committed):
            if not card or not has(r"記憶體|內存|内存", part):
                part = _device(part, rows, en)
            part = _ports(part, rows, side)
            if card:
                part = _card(part, card, en)
        out.append(part)
        if stop:
            out.append(stop[0])
            start = stop.end()
            if stop[0] in ".。；;\n":
                card = side = None
    return "".join(out)


def _port_gaps(question, rows, text, en):
    """A side must be requested explicitly. Never posit an absent connector."""
    q = norm(question)
    sides = [s for s, cue in _SIDES.items() if has(cue, question)]
    if not sides or has(r"哪側|哪邊|在哪|哪一|哪個|which|where|either|充電|瓦數|watt|外接|external", q):
        return
    if len(sides) > 1 and not has(r"左右|兩側|兩邊|both|each|leftandright", q):
        return
    segments = re.split("(" + "|".join(_SIDES.values()) + ")", text, flags=re.I)
    if len(segments) == 1:
        return
    for side in sides:
        if side not in rows:
            continue
        claim = norm(" ".join(v for s, v in zip(segments[1::2], segments[2::2])
                              if has(_SIDES[side], s)))
        if not claim or has(_GAP, claim):
            continue
        for p in rows[side]["values"]["ports"]:
            if p["type"] != "USB-C":
                continue
            terms = [(r"thunderbolt", "Thunderbolt", "thunderbolt")]
            if has(r"Display\s*Port|(?<![a-z])dp(?![a-z])", question):
                terms.append(("dp", "DisplayPort", "displayport"))
            if has(r"Power\s*Delivery|(?<![a-z])pd(?![a-z])", question):
                terms.append(("pd", "Power Delivery", "power_delivery"))
            missing = [label + " " + str(p[field]) for cue, label, field in terms
                       if has(cue, q) and not has(cue + r"(?:版本|version|v|:|：)?\d", claim)
                       and not has(cue + r"(?:版本|version|v|:|：)?\d", q)]
            if missing:
                prefix = side.title() if en else ("左側" if side == "left" else "右側")
                yield prefix + " Type-C " + ", ".join(missing)


def _missing(q, rows, text, en):
    """Only extend an answer for explicit, independently requested properties."""
    a = norm(text)
    for key, row in rows.items():
        v = row["values"]
        if key == "cpu":
            for cue, value in [(r"核心|cores", f'{v["cores"]} cores' if en else f'{v["cores"]} 核心'),
                               (r"執行緒|線程|线程|threads?", f'{v["threads"]} threads' if en else f'{v["threads"]} 執行緒'),
                               (r"快取|緩存|cache", f'{v["cache_mb"]} MB cache')]:
                if has(cue, q) and not has(cue + (r"|\d+mb" if "cache" in cue else ""), a):
                    yield "CPU " + value
        elif key == "panel" and not has(r"外接|external|monitor|hdmi|輸出", q):
            options = [
                (r"刷新|更新率|refresh", r"\d+hz", f'{v["refresh_hz"]} Hz'),
                (r"反應時間|響應時間|responsetime", r"\d+ms", f'{v["response_ms"]} ms'),
                (r"長寬比|寬高比|aspectratio", r"\d+:\d+", v["aspect"]),
                (r"峰值亮度|最高亮度|peakbrightness", r"nits?", ("peak " if en else "峰值 ") + f'{v["peak_nits"]} nits'),
                (r"色域|gamut|dcip?3", r"p3|色域|gamut", v["gamut_verbatim"]),
            ]
            values = [val for cue, role, val in options if has(cue, q) and not has(role, a)]
            if values:
                yield ("Display " if en else "螢幕 ") + ", ".join(values)
        elif key == "ssd" and has(r"\d+tb", a) and v["regional_variation"] and not has(r"地區|國家|region|country", a):
            yield "SSD capacity may vary by region" if en else "SSD 容量依地區而異"
        elif key == "ram" and has(r"保留|偵測|reserv|detect", q) and not has(r"保留|reserv", a):
            yield "System-reserved RAM reduces detected capacity" if en else "系統保留部分記憶體，偵測容量會較少"
        elif key == "battery" and has(r"電池容量|電量|多少wh|batterycapacity|watt.hours?", q) and not has(r"\d+wh", a):
            yield ("Battery " if en else "電池容量 ") + f'{v["capacity_wh"]} Wh'
        elif key == "adapter" and has(r"變壓器.{0,5}(?:功率|幾w)|adapter(?:wattage|rating|power)", q) and not has(r"adapter|變壓器", a):
            yield ("AC adapter " if en else "AC 變壓器 ") + f'{v["rated_w"]} W'
    if any(row["field"] == "gpu" and row["values"]["scenario_dependent"] for row in rows.values()):
        if has(r"(?:rtx\d+|b[xyz]h|gpu)[^。;；]{0,70}\d+(?:mhz|w(?!h))", a) and not has(r"情境|場景|而異|scenario|vary|depend", a):
            yield "GPU power and clocks may vary by scenario" if en else "顯卡功率與時脈依情境而異"


def repair(question, selected, action, text, committed):
    if (action not in {"answer", "insufficient"} or not text or not selected or
            not text.startswith(committed) or not all(k.startswith("am6h.") for k in selected)):
        return None
    docs = review._sources(selected)
    admitted = support.fields(docs)
    if len(docs) != len(selected) or admitted.keys() != docs.keys():
        return None
    q = norm(question)
    if has(_COMPARE + "|" + _LIMIT, q) or _OMIT.search(question):
        return None
    wanted, _ = targets(question, docs)
    rows = {k: admitted[k] for k in wanted}
    if not rows:
        return None
    en = locale(question) == "en"
    body = _edit(text, rows, en, committed)
    additions = list(_missing(q, rows, body, en))
    if action == "answer" and rows.keys() & _SIDES.keys():
        additions.extend(_port_gaps(question, rows, body, en))
    if action == "answer" and not has(_GAP, body):
        # Bind the missing property to its own subject, never globally to all
        # admitted documents (e.g. adapter wattage is not a PD power claim).
        gaps = [g for g in review._plan(question, wanted)[1] if g in {
            "runtime_hours", "charging_minutes", "cells", "typical_nits", "base_ghz",
            "sustained_ghz", "gen5_lanes", "free_slots", "privacy_shutter", "codec_model",
            "per_slot_max_tb", "per_slot_max_gb", "switch_type", "tpm_version"}]
        if gaps:
            additions.append(review._unlisted(gaps, en))
            action = "insufficient"
    if additions:
        body = review._join([body, *additions], en).rstrip("。.") + ("." if en else "。")
    if body == text or not body.startswith(committed) or len(body) > 900:
        return None
    return action, body, "local_completion" if body.startswith(text) else "local_correction"
