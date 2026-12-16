"""Projection of verified AM6H fields for compound lookups.

No text is copied from the request or the draft. The only join is the
production verifier's exact (admitted ID, text digest) join. Arithmetic and
missing-attribute decisions keep their existing owners.
"""
import re

from . import support
from .generation import locale
from .review import _join, _sources
from .validate_facts import ENGLISH, TOPIC, excerpt, has, norm, targets


_ORDER = r"依序|順序|按順|分別|依次|依照|先列|逐項|逐一|respectively|inorder|inthesequence|first.+then"
_ALL = r"完整|全部|所有|各項|整份|全套|fullspec|allspec|complete|everything"
_DP = r"(?<![a-z])dp|dp(?=\d)|displayport"
_PD = r"(?<![a-z])pd|pd(?=\d)|powerdelivery"
_PORTS = {
    "USB-A": r"typea|a[口孔埠型]|usb3",
    "USB-C": rf"typec|c[口孔埠型]|thunderbolt|usb4|{_DP}|{_PD}|供電|視訊輸出",
    "HDMI": r"hdmi",
    "DC in": r"dcin|直流|電源孔|電源插|電源輸入",
    "RJ-45": r"rj45|網路孔|網路線|有線|乙太|ethernet|lanport",
    "MicroSD": r"microsd|讀卡|读卡|記憶卡|uhs|cardreader|sdcard",
    "Audio": r"音源|音訊|耳機|耳麥|耳机|音频|audio|jack|headset|headphone|combo",
}
_SIDES = {"left": r"左|(?<![a-z])left(?![a-z])", "right": r"右|(?<![a-z])right(?![a-z])"}


def _loc(pattern, phrase):
    match = re.search(pattern, phrase, re.I)
    return match.start() if match else len(phrase)


def _pick(q, options, full=False):
    """Keep source order for ties and user order for explicit requests."""
    pairs = [(_loc(pattern, q), value) for pattern, value in options]
    return [v for at, v in sorted(pairs, key=lambda item: item[0]) if full or at < len(q)]


def _panel(q, v, en):
    features = [
        r"sync|同步", r"optimus|切換|切换|switching", r"hdr|trueblack|真黑",
        r"clearmr|動態清晰|motionclarity", r"pantone|彩通|潘通|校色|色彩驗證|colorvalidation",
        r"t[uü]v|低藍|蓝光|bluelight|護眼", r"dolby|杜比",
    ]
    options = [
        (r"尺寸|幾吋|英寸|寸|大小|對角|size|inch|diagonal", f'{v["listed_size_in"]}"'),
        (r"aspect|長寬比|寬高比|比例|畫幅", ("aspect ratio " if en else "長寬比 ") + v["aspect"]),
        (r"類型|技術|種類|材質|type|technology|oled|面板", v["technology"]),
        (r"解析|分辨|畫素|像素|resolution|pixel|wqxga",
         v["resolution_name"] + " " + "×".join(map(str, v["resolution_px"]))),
        (r"更新|刷新|高刷|refresh|(?<![gm])hz", f'{v["refresh_hz"]} Hz'),
        (r"反應|響應|响应|response|幾ms", f'{v["response_ms"]} ms'),
        (r"色域|覆蓋|gamut|coverage|dci|p3", v["gamut_verbatim"]),
        (r"亮度|明亮|nits|brightness|luminance", ("peak " if en else "峰值 ") + f'{v["peak_nits"]} nits'),
        (r"對比|对比|contrast", ("contrast " if en else "對比度 ") + v["contrast"]),
    ]
    broad = r"|features|特色|所有認證|各項認證|allcertification"
    if not any(has(p, q) for p in features):
        broad += r"|認證|认证|certification"
    for pattern, feature in zip(features, v["features"], strict=True):
        options.append((pattern + broad, feature))
    # A generic panel mention alone is not a query just for the technology.
    if not has(_ALL, q) and not any(has(p, q) for p, _ in options):
        return []
    return _pick(q, options, has("完整規格|全部規格|所有規格|螢幕規格|面板規格|displayspec|panelspec|fullspec", q))


def _gpu(q, row, en):
    v = row["values"]
    card = row["variants"][0] + " " + v["model"].replace("®", "").replace("™", "")
    clock = (f'AI Boost {v["ai_boost_mhz"]} MHz = '
             f'{v["boost_clock_mhz"]} MHz Boost Clock + {v["oc_mhz"]} MHz OC')
    power = ("maximum " if en else "最高 ") + str(v["max_graphics_power_with_dynamic_boost_w"])
    items = _pick(q, [
        (r"顯存|显存|記憶體|內存|memory|vram|gddr|gb", f'{v["vram_gb"]} GB {v["memory_type"]}'),
        (r"功率|功耗|耗電|動態加速|幾w|多少w|watt|power|tgp|mgp|dynamicboost", power + " W (Dynamic Boost)"),
        (r"時脈|頻率|频率|超頻|超频|clock|mhz|overclock|aiboost|(?<![a-z])oc|frequency", clock),
    ], has(_ALL + r"|顯卡規格|顯示卡規格|gpuspec|顯卡差異", q))
    if not items:
        return card if has(r"哪[張款一]|型號|顯卡|顯示卡|gpu|graphics|model|顯示晶片", q) else ""
    if v["scenario_dependent"] and any("Boost" in s for s in items):
        items.append("power and clocks may vary by scenario" if en else "功率和時脈依情境而變")
    return card + ", " + ", ".join(items)


def _ports(q, key, rows, en):
    ports = rows[key]["values"]["ports"]
    patterns = dict(_PORTS)
    if "usb" in q and not has(r"type[ac]|usb[34]", q):
        for t in ("USB-A", "USB-C"):
            patterns[t] += "|usb"
    options = []
    for p in ports:
        typ = p["type"].split(" Jack")[0]
        label = p["label"]
        if typ == "USB-C":
            label = (f'Type-C (Thunderbolt {p["thunderbolt"]}, {p["usb"]}, '
                     f'DisplayPort {p["displayport"]}, Power Delivery {p["power_delivery"]})')
        options.append((patterns[typ], f'{p["count"]} × {label}'))
    all_ports = has(_ALL + r"|哪些|還有|其[他餘]|listall|whatother|whatports|whichports", q)
    items = _pick(q, options, all_ports)
    if not items:
        return ""
    side = ENGLISH[key] if en else ("左側" if key == "left" else "右側")
    return side + " " + ", ".join(items)


def _relationship(q, rows, en):
    """Compare like features on the same physical connector only."""
    if not (rows.keys() == {"left", "right"} and has(_PORTS["USB-C"], q)
            and has("同|差異|差別|一樣|比較|共通|share|same|common|contrast|differ|compare", q)):
        return ""
    left, right = ([p for p in rows[k]["values"]["ports"] if p["type"] == "USB-C"]
                   for k in ("left", "right"))
    if len(left) != 1 or len(right) != 1:
        return ""
    common, distinct = [], []
    for k, label in (("usb", "USB"), ("power_delivery", "PD"), ("thunderbolt", "Thunderbolt"),
                     ("displayport", "DisplayPort")):
        if left[0][k] == right[0][k]:
            common.append(str(left[0][k]) if k == "usb" else f"{label} {left[0][k]}")
        else:
            distinct.append(label)
    items = []
    if common:
        items.append(("Both Type-C ports support " if en else "兩側 Type-C 均支援 ") + ", ".join(common))
    if distinct:
        items.append(("Versions differ for " if en else "兩側版本不同的協定為 ") + ", ".join(distinct))
    return _join(items, en)


def _notes(q, v, en):
    cues = {
        "hdmi_marks": r"hdmi|商標|trademark",
        "windows_availability": r"windows|升級|upgrade|功能|應用程式|features?|apps?",
        "regional_shipping": r"地區|出貨|經銷|零售|國家|region|country|shipment|dealer|retailer",
        "actual_product": r"參考|免責|更動|修改|實物|實際產品|不符|actualproduct|reference|change|disclaimer",
        "performance_ceiling": r"理論|效能|性能|最大值|theoretic|performance",
        "trademarks": r"商標|識別|trademark|logos?",
        "reserved_ram": r"保留|偵測|記憶體|memory|ram|reserv",
    }
    # English paraphrases of these exact, digest-verified footnotes only.
    english = {
        "hdmi_marks": "HDMI terms, trade dress and logos are trademarks or registered trademarks of HDMI Licensing Administrator, Inc.",
        "windows_availability": "Upgrade timing varies by device, features and apps by region. Some features require specific hardware.",
        "regional_shipping": "Shipped specifications vary by country and region. Check current local configurations with a dealer or retailer.",
        "actual_product": "Specifications and images are for reference. The actual product prevails. GIGABYTE may make changes and disclaims liability for losses arising from this information.",
        "performance_ceiling": "Figures are theoretical maxima from chip vendors or interface standards bodies. Actual performance varies with specifications and equipment.",
        "trademarks": "Trademarks and logos belong to their respective owners.",
        "reserved_ram": "System-reserved memory reduces detected capacity below installed capacity.",
    }
    choices = []
    for key, cue in cues.items():
        value = re.sub(r"\s*\(請參閱 https?://[^)]+\)", "", v[key]).lstrip("* 1")
        choices.append((cue, english[key] if en else value))
    return _join(_pick(q, choices, has(_ALL, q)), en)


def _position(question, key, row):
    if key.startswith("gpu."):
        model = re.search(r"\d{4}(?:ti)?", norm(row["values"]["model"]))[0]
        return _loc(key.split(".")[1] + "|" + model, norm(question))
    return _loc(_SIDES[key] if key in _SIDES else TOPIC[key], question)


def _compose(question, docs, rows):
    en = locale(question) == "en"
    q = norm(question)
    parts = []
    for key in sorted(rows, key=lambda k: _position(question, k, rows[k])):
        row = rows[key]
        v = row["values"]
        if key.startswith("gpu."):
            part = _gpu(q, row, en)
        elif key in _SIDES:
            part = _ports(q, key, rows, en)
        elif key == "panel":
            values = _panel(q, v, en)
            if not values or values == [v["technology"]]:
                return ""
            part = ("Display " if en else "螢幕 ") + ", ".join(values)
        elif key == "notes":
            part = _notes(q, v, en)
        elif key == "os":
            part = (("Options " if en else "系統選項 ") + ", ".join(v["options"])
                    + (". GIGABYTE recommends " if en else "。商務用途推薦 ") + v["business_recommendation"]
                    + (" for business. Regional options do not guarantee preinstallation" if en else "，推薦不代表預裝，出貨依地區而異"))
        elif key == "ssd":
            slots = [f'{p["count"]} × PCIe Gen{p["pcie_gen"]}' + (f'x{p["lanes"]}' if p["lanes"] else "")
                     + " " + p["form"] for p in v["slots"]]
            part = (", ".join(slots) + ", " + v["storage_type"] + (" up to " if en else " 整體上限 ")
                    + f'{v["listed_max_tb"]} TB' + (" overall, capacity varies by region" if en else "，容量依地區而異"))
            if has("保固|warranty", q):
                part = _join([part, v["warranty_note"].split("More info")[0].strip("* ")], en)
        else:
            part = excerpt(key, docs[key], q, en)
        if not part:
            return ""
        parts.append(part.replace("™", "").replace("®", ""))
    parts.append(_relationship(q, rows, en))
    if set(rows) & _SIDES.keys() and has(r"pd|供電|充電|deliverpower|charging", q):
        parts.append("The PD version does not establish charging wattage or tested accessory compatibility"
                     if en else "PD 版本不能推定充電瓦數或配件實測相容性")
    return _join(parts, en).rstrip(".。") + ("." if en else "。")


def hold(question, selected):
    """Buffer an ordered, multi-entity binding, never a routine scalar lookup."""
    return bool(selected and (has(_ORDER, norm(question))
                or len(re.findall(r"b[a-z]h|rtx\s*\d{4}", question, re.I)) > 1
                or all(has(p, question) for p in _SIDES.values())))


def review(question, selected, action, text, calc, committed, prior):
    if (not selected or committed or prior["action"] != "answer" or prior["calc_used"]
            or (calc and calc.get("answer")) or action not in {"answer", "insufficient"}
            or prior["reason"] in {"policy", "untrusted_quote", "unsupported_verdict"}):
        return prior
    q = norm(question)
    if has(r"換算|轉成|改用|以公|幾公分|convert|expressin|incentimeters|inmillimeters|ingrams|inkwh|"
           r"升冪|降冪|排名|由[高低]|從[高低]|排序|ascending|descending|sortby|rankby|"
           r"相容|兼容|保證|快充|同時接|compatib|guarantee|recommendwhich|howmuchmore|"
           r"大於|小於|至少|至多|差多少|差幾|多出|算出|合計|共幾|加總|atleast|atmost|combined|"
           r"percent|平均|倍數|不要列|不包含|排除|except|excluding|without|[<>≤≥]", q):
        return prior
    docs = _sources({k: v for k, v in selected.items() if k.startswith("am6h.")})
    wanted, missing = targets(question, docs)
    if missing or not wanted:
        return prior
    rows = support.fields(wanted)
    if rows.keys() != wanted.keys() or support.conflict(q, rows):
        return prior
    if rows.keys() & _SIDES.keys() and has(r"幾個|幾孔|多少個|數量|合共|total|howmany|count", q):
        return prior
    cards = [key for key in rows if key.startswith("gpu.")]
    if cards:
        names = set(re.findall(r"b[a-z]h", q))
        if names and not names <= {k.split(".")[1] for k in cards}:
            return prior
        if len(cards) < 3 and has(r"三款|三種|三個|全部|所有|allthree|allvariants", q):
            return prior
    # Avoid replacing a successful concise scalar answer. Prefer a projection
    # where ordering is material or the earlier pass repaired a partial draft.
    specialized = {"panel", "os", "left", "right", "notes", "ssd"}.intersection(rows) or cards
    if not specialized and (len(rows) < 2 or not hold(question, selected)):
        return prior
    if (not hold(question, selected) and prior["reason"] == "no_conflict_found"
            and not has(r"及|和|與|、|還有|各|同|and|both|[,+/]|註|note|商務|business|why|為何", q)):
        return prior
    body = _compose(question, docs, rows)
    if not body or body == prior["answer"]:
        return prior
    return {**prior, "answer": body, "reason": "bound_fields",
            "changed": (action, text) != ("answer", body), "flags": [*prior["flags"], "bound_fields"]}
