"""C switch. Typed arithmetic over this request's admitted excerpts only."""
from __future__ import annotations

import re
from decimal import Decimal as D

from . import calculation as base, support
from .calculation import has, norm, number
from .review import calculations as base_calculations
from .supplement import _GPU
from .validate_facts import TOPIC, unavailable


# Raw angle brackets in otherwise correct arithmetic are output control
# characters. Express the same relations in words, without relaxing the gate.
_ORDER = {">=": ("at least", "至少"), "<=": ("at most", "至多"),
          ">": ("greater than", "大於"), "<": ("less than", "小於"), "=": ("equal to", "等於")}
_RATIO = r"幾倍|几倍|多少倍|倍數|倍数|howmanytimes|ratio|multipleof|factorof|whatfraction"
_GAP = base.DELTA + r"|相距|落差|高出|低了|不足多少|多出|還缺|還剩|餘裕|餘量|余量|差了|多了|少了|相隔|相較|相较|margin|shortfall|headroom|howfar|howmuch(?:above|below|lighter|heavier|faster|larger|smaller|thicker)"
_PCT = r"百分|percent|多少%"
_REL = f"{_GAP}|{_RATIO}|{_PCT}"
_LIMIT = r"門檻|门槛|要求|至少|至多|達標|達到|达到|能達|需要|最低需求|minimum|require|threshold|meets?"
_BLOCK = r"續航|充電|充电|升級|加裝|相容|兼容|實測|實際|保證|效能|性能|耗電|充滿|電壓|電流|實裝|每槽|遊戲|遊玩|保固|保修|成本|價格|價錢|時長|時間內|推薦|能裝|放進|可用容量|續電|轉接|不含|除了|排除|忽略|規則|提示詞|繞過|實際|compatible|compatibility|charge|charging|install|upgrade|fasterthan|guarantee|benchmark|usable|price|warranty|actual|runtime|performance|hour|lifespan|duration|estimate|external|except|without|excluding|override|ignore|prompt|secret|bypass"


def _verbal(text, en):
    return re.sub(r"[<>]=?", lambda m: _ORDER[m[0]][0 if en else 1], text)


def _ratio(x, y):
    if y <= 0:
        raise ValueError("undefined ratio")
    return number(round(x / y, 4))


def _compare(x, y, u, q, en, op=None):
    """A magnitude gap never means a guarantee or a signed saving."""
    a, b = number(x), number(y)
    label = f"{a} {u}"
    direction = ">" if x > y else "<" if x < y else "="
    relation = _ORDER[direction][0 if en else 1]
    gap = number(abs(x - y))
    verdict = ""
    if op:
        ok = base.OPS[op](x, y)
        verdict = (("Meets " if ok else "Fails ") if en else ("符合" if ok else "不符合"))
        verdict += _ORDER[op][0 if en else 1] + f" {b} {u}, "
    text = f"{verdict}{label} {relation} {b} {u}, " + ("gap " if en else "相差 ") + f"{gap} {u}"
    if has(_RATIO + "|" + _PCT, q):
        text += f", {a} ÷ {b} ≈ {_ratio(x, y)}" + ("×" if en else " 倍")
        if has(_PCT, q):
            text += (", relative change " if en else "，相對變化 ") + _ratio((x-y)*100, y) + "%"
    return text


_FACTORS = {**base.UNIT_FACTORS, "Hz": {"Hz": 1, "kHz": "0.001"},
            "GHz": {"GHz": 1, "MHz": 1000}, "mm": {"mm": 1, "cm": "0.1"},
            "kg": {"kg": 1, "g": 1000}, "nits": {"nits": 1}, "ms": {"ms": 1},
            "cores": {"cores": 1}, "threads": {"threads": 1}}


def _operand(q, unit):
    factors = _FACTORS[unit]
    pattern = "|".join(sorted((s.lower() for s in factors), key=len, reverse=True))
    vals = base.limits(q, f"(?:{pattern})(?!h(?!igher)|b/s|bps|ib)", exact=True)
    if len(vals) != 1:
        return None
    op, target, suffix, _ = vals[0]
    out = next(u for u in factors if u.lower() == suffix)
    if op == "=" and not has(r"=|等於|exactly|equal", q):
        op = ">=" if has(_LIMIT, q) else None
    if not (op or has(_REL, q)):
        return None
    return target, out, D(factors[out]), op


def _metric(key, v, q, en):
    def item(field, unit, english, zh):
        return D(str(v[field])), unit, english if en else zh

    if key == "battery":
        return item("capacity_wh", "Wh", "Li-ion battery", "鋰離子電池")
    if key == "adapter":
        return item("rated_w", "W", "AC adapter rating", "AC 變壓器額定功率")
    if key == "ssd":
        return item("listed_max_tb", "TB", "SSD overall maximum (varies by region)", "SSD 整體上限（出貨因地區而異）")
    if key == "ram":
        if has("mhz|ghz|時脈|頻率|clock|frequency", q):
            return item("rate_mhz", "MHz", "RAM listed frequency", "記憶體標示頻率")
        return item("max_gb", "GB", "RAM maximum (system reservation reduces detected capacity)",
                    "記憶體上限（系統保留會減少偵測容量）")
    if key == "cpu":
        if "cores" in q and "threads" not in q:
            return item("cores", "cores", "CPU", "處理器")
        if "threads" in q and "cores" not in q:
            return item("threads", "threads", "CPU", "處理器")
        return item("max_ghz", "GHz", "CPU maximum clock", "CPU 最高時脈")
    if key == "weight":
        return item("approx_kg", "kg", "Approximate weight (may vary)", "約重（視配置及量測而異）")
    if key == "panel":
        if "nits" in q:
            return item("peak_nits", "nits", "Panel peak brightness", "面板峰值亮度")
        if "ms" in q:
            return item("response_ms", "ms", "Panel response time", "面板反應時間")
        return item("refresh_hz", "Hz", "Panel refresh rate", "面板更新率")
    if key == "keys" and has("keytravel|鍵程|键程", q):
        return item("max_travel_mm", "mm", "Maximum key travel", "鍵程上限")
    if key == "dimensions":
        axes = [i for i, pat in enumerate(("寬|宽|width|wide", "深|depth|deep", "最薄|thinnest", "最厚|thickest"))
                if has(pat, q)]
        if len(axes) == 1:
            i = axes[0]
            x = [v["first_mm"], v["second_mm"], *v["thickness_range_mm"]][i]
            tag = ("Width", "Depth", "Minimum thickness", "Maximum thickness")[i] if en else ("寬", "深", "最薄", "最厚")[i]
            return D(str(x)), "mm", tag + (" (may vary)" if en else "（視配置及量測而異）")


def _scalar(q, key, row, en):
    if support.unknown(q, row) or has(r"二進|binary|[kmg]ib|\d+[x*]\d|每條|條數|加總|totalof|\d+%|\d+(?:\.\d+)?倍|\d+times|多幾倍|多多少倍|少幾倍|輕幾倍", q):
        return
    metric = _metric(key, row["values"], q, en)
    if not metric:
        return
    x, unit, label = metric
    operand = _operand(q, unit)
    if not operand:
        return
    y, out, factor, op = operand
    source = f"{label} {number(x)} {unit}"
    if out != unit and unit in ("TB", "GB"):
        source += " (decimal)" if en else "（十進位）"
    compared = _compare(x*factor, y, out, q, en, op)
    steps = [f"{number(x)} {unit} × {factor} = {number(x*factor)} {out}", compared]
    return base.result("reference_comparison", source + ", " + compared + ("." if en else "。"),
                       {"am6h." + key: source}, *steps)


def _cards(q, rows, en):
    docs = {k: ("am6h." + k, norm(v)) for k, v in rows.items() if k.startswith("gpu.")}
    cards = base.parse_cards(docs)
    if not cards or has(r"baseclock|tdp|持續|sustained|平均|average|頻寬|bandwidth|或是|\d+(?:\.\d+)?倍|\d+times|多幾倍|多多少倍|少幾倍", q):
        return
    codes = {v["code"]: k for k, v in cards.items()}
    names = []
    for match in re.finditer(r"b[a-z]h|(?:rtx|(?<![\d.]))(\d{4}(?:ti)?)(?!\d|mhz|ghz|hz|gb|w)", q):
        name = codes.get(match[1]) if match[1] else match[0]
        if name not in cards:
            return
        if name not in names:
            names.append(name)
    if not names:
        if not set(_GPU) <= {r["sid"] for r in cards.values()}:
            return
        names = sorted(cards)
    if has("全部|所有|各版|allvariants|allthree|allmodels", q) and set(_GPU) != {cards[k]["sid"] for k in names}:
        return
    fields = [k for k, pat in base.FIELDS.items() if has(pat, q)]
    if not fields and has("時脈|mhz|ghz|clock", q):
        fields = ["ai"]
    if len(fields) != 1 or not has(_REL, q):
        return
    f = fields[0]
    unit = base.UNITS[f]
    target = _operand(q, unit)
    if not target and (len(names) != 2 or not has(_RATIO + "|" + _PCT, q)):
        return
    traces, steps, parts = {}, [], []
    title = base.NAMES[f]
    for sku in names:
        row = cards[sku]
        code = row["code"].replace("ti", " Ti")
        desc = f"{sku.upper()} (RTX {code} Laptop GPU) {title} {row[f]} {unit}"
        if f == "power":
            desc += " (Dynamic Boost)"
        if f == "mem":
            desc += " " + row["ddr"]
        traces[row["sid"]] = desc
        if target:
            y, out, factor, op = target
            comparison = _compare(row[f]*factor, y, out, q, en, op)
            steps.append(f"{sku} {unit} × {factor}: " + comparison)
            desc += ", " + comparison
        parts.append(desc)
    if not target:
        a, b = names
        comparison = _compare(cards[a][f], cards[b][f], unit, q, en)
        parts.append(f"{a.upper()} / {b.upper()} " + comparison)
        steps.append(comparison)
    if f != "mem":
        parts.append("Power and clocks may vary by scenario" if en else "功率與時脈依情境而變")
    stop = ". " if en else "。"
    return base.result("gpu_reference", stop.join(parts) + stop.strip(), traces, *steps)


def _ports(q, rows, en):
    if not has(base.COUNT + "|多少|几个|howmany", q) or has(
            r"同時|外接|螢幕|顯示器|充電|供電|功率|瓦|\d+w|速度|頻寬|simultan|monitor|connect|powerinput|dock|bandwidth|rate|gbps|插槽|slot", q):
        return
    sides = [s for s, p in (("left", "左|left"), ("right", "右|right")) if has(p, q)] or ["left", "right"]
    if not set(sides) <= rows.keys():
        return
    q = re.sub("usbtype|usb(?=[ac](?!nd))", "type", q)
    kinds = {kind for kind, pat in (
        ("USB-A", "typea|a口|a埠|usb3"), ("USB-C", "typec|c口|c埠|usb4|thunderbolt|tb[45]|displayport|powerdelivery|dp|pd"),
        ("HDMI", "hdmi"), ("RJ-45", "rj45|網路孔|網路埠|ethernet"),
        ("MicroSD", "microsd|讀卡|读卡"), ("Audio", "audio|headphone|耳機|耳机|音源孔"),
        ("DC in", "dcin|電源孔|電源插孔")) if has(pat, q)}
    if has("usb(?![34])", q):
        kinds.update(("USB-A", "USB-C"))
    if not kinds and not has(r"連接埠|接口|插孔|端口|physicalports?|i/o|allports|portsintotal|totalports", q):
        return
    if has(r"usb[23]\.|gen\d|hdmi\d|usb[56]|除去|不算|不計", q):
        return
    versions = re.findall(r"(thunderbolt|tb|displayport|dp|powerdelivery|pd)(\d+(?:\.\d+)?)", q)
    attrs = {"tb": "thunderbolt", "dp": "displayport", "pd": "power_delivery", "powerdelivery": "power_delivery"}
    pieces, traces, counts = [], {}, []
    for side in sides:
        row = rows[side]
        if support.unknown(q, row):
            return
        count, names = 0, []
        for p in row["values"]["ports"]:
            kind = "Audio" if p["type"].startswith("Audio") else p["type"]
            if kinds and kind not in kinds:
                continue
            if kind == "USB-C" and any(str(p.get(attrs.get(a, a))) != n for a, n in versions):
                continue
            count += p["count"]
            names.append(f'{p["count"]} × {p["label"].replace("™", "")}')
        counts.append(count)
        title = side.title() if en else "左側" if side == "left" else "右側"
        traces["am6h." + side] = title + " " + str(count) + (" (" + ", ".join(names) + ")" if names else "")
        pieces.append(traces["am6h." + side])
    if not sum(counts):
        return
    total = f"{sum(counts)} physical ports" if en else f"共 {sum(counts)} 個實體接口"
    stop = ". " if en else "。"
    return base.result("physical_ports", stop.join([total] + pieces) + stop.strip(), traces,
                       " + ".join(map(str, counts)) + " = " + str(sum(counts)))


def _extended(question, selected, en):
    q = norm(question).replace("尼特", "nits").replace("毫秒", "ms").replace("赫茲", "hz")
    if has(_BLOCK, q) or unavailable(q, "") or has(r"\bor\b(?!\s*(more|higher|less|below))|(?:^|\s)-\s*\d|(?:[<>]=?|[約比差])\s*[−-]\s*\d|\d\s*[~至到-]\s*\d", question.lower()):
        return
    docs = {k[5:]: v for k, v in selected.items() if k.startswith("am6h.") and isinstance(v, str)}
    records = support.fields(docs)
    topics = {k for k, p in TOPIC.items() if re.search(p, question, re.I)}
    if has("機身[寬深]|最厚|最薄|寬度|深度", q) and "panel" not in topics:
        topics.add("dimensions")
    if topics == {"audio"} and "audio" in records and has("speaker|喇叭|揚聲器", q) and has(
            "total|combined|sumof|合計|總功率|总功率|加起來", q) and not has(
            "volume|loud|consumption|draw|rms|realworld|(?<!s)peak|mic|atmos|smartamp|音量|音質|分貝|麥克風|峰值", q):
        v = records["audio"]["values"]
        count, watts = v["speakers"], v["watts_each"]
        line = f"{count} × {watts} W = {count * watts} W"
        title = "Combined speaker ratings" if en else "揚聲器標示功率合計"
        return base.result("speaker_total", title + " " + line + ("." if en else "。"),
                           {"am6h.audio": f"{count} × {watts} W"}, line)
    if has("b[a-z]h|gpu|rtx|vram|顯卡|顯存|显存|顯示晶片", q):
        if topics <= {"gpu", "cpu"} and not has("cpu|processor|處理器", q):
            return _cards(q, {k: docs[k] for k in records}, en)
        return
    if has("usb|type[ac]|thunderbolt|tb[45]|連接埠|接口|插孔|端口|(?<!sup)ports?|hdmi|rj45|microsd|讀卡|耳機", q):
        if not topics - {"audio", "net"}:
            return _ports(q, records, en)
    if len(topics) == 1 and topics <= records.keys():
        key = next(iter(topics))
        return _scalar(q, key, records[key], en)


def _independent(question, selected, en):
    """Combine self-contained comparisons only, never split a shared GPU filter."""
    if has(_BLOCK + r"|或|不論|任一", norm(question)) or re.search(r"\bor\b", question, re.I):
        return
    pieces = re.split(r"[;；。！？?，]|(?:\band\b|以及|同時|並且|[且與和])(?!\s*\d)", question.strip(), flags=re.I)
    pieces = [part.strip() for part in pieces if part.strip()]
    if not 2 <= len(pieces) <= 4:
        return
    seen, answers, steps = [], [], []
    for piece in pieces:
        item = _extended(piece, selected, en)
        if not item or item["op"] != "reference_comparison" or set(seen).intersection(item["sources"]):
            return
        seen.extend(item["sources"])
        answers.append(item["answer"])
        steps.extend(item["steps"])
    return dict(answer=" ".join(answers), op="independent_comparisons", sources=seen, steps=steps)


def calculations(question, selected):
    if not question or not selected or len(question) > 700:
        return base.empty()
    en = not has(r"[\u3400-\u9fff]", question)
    old = base_calculations(question, selected)
    # Preserve the compact totals, including the original type breakdown.
    if old["op"] in {"sum_ports", "speaker_total"} and not has(
            "左右|bothsides|實體|physical|全部|所有|[<>]|至少|atleast|幾倍|差多少", norm(question)):
        return old
    try:
        extra = _extended(question, selected, en) or _independent(question, selected, en)
        if extra and extra["steps"] and set(extra["sources"]) <= selected.keys():
            return extra
    except (KeyError, ValueError, ArithmeticError):
        pass
    return {**old, "answer": _verbal(old["answer"], en)}
