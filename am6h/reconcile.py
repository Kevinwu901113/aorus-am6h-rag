"""Post-review reconciliation. A draft can identify a loss, never supply a fact.

Rows are joined by ID and digest. Evidence selection, model calls, streaming
decisions and policy refusals belong to the main pipeline.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from . import review, support
from .gate import checked
from .generation import MISSING, locale
from .validate_facts import TOPIC, has, norm, targets
from . import fields
from .binding import _OMIT
from .verification import repair_answer


_GAP = r"未列|無法確認|未提供|無法確定|沒有提供|不足|notlisted|notprovided|notdocumented|cannotconfirm|donotestablish|doesnotestablish|unknown"
_BOUND = r"上限|最大|最高|最多|峰值|可達|高達|至多|upto|max|peak|limit|ceiling"
_LIMIT = r"換算|轉成|換成|改用|假設|合計|乘以|加總|converted|convertto|expressin|incentimeters|ingrams|hypothetical"
_REL = r"最高|最低|最大|最小|最多|最少|哪款|哪個|哪一|高於|較高|較低|比較|差異|相同|一樣|highest|lowest|most|least|largest|smallest|higher|lower|greater|same|compare|differ"
_CARD = r"b[a-z]h|rtx\d{4}(?:ti)?"
_NEG = r"沒有|不支援|無法|未|不含|without|doesnot|notlisted|unsupported"


@dataclass(frozen=True)
class Fact:
    name: str
    value: str
    pattern: str
    bound: bool = False

    def found(self, compact):
        return has(self.pattern, compact) and (not self.bound or has(_BOUND, compact))


def _literal(value):
    return r"(?<!\d)" + re.escape(norm(str(value))) + r"(?!\d)"


def _requests(key, row, q, en):
    """A closed set of independently renderable attributes and their units."""
    v = row["values"]
    cap = "up to " if en else "最高 "
    options = []

    def add(cue, role, value, pattern=None, bound=False):
        if has(cue, q):
            options.append(Fact(key + "." + role, value, pattern or _literal(value), bound))

    if key == "cpu":
        add(r"處理器型號|哪款處理器|cpu型號|cpumodel|whichcpu|processor(?:model|name)", "model",
            v["model"], _literal(v["model"].split()[-1]))
        add("快取|緩存|缓存|cache", "cache", f'{v["cache_mb"]} MB cache', _literal(f'{v["cache_mb"]} MB'))
        for name, cue, label in (("cores", "核心|核數|cores", "核心"), ("threads", "執行緒|線程|线程|threads", "執行緒")):
            if name == "cores" and has(r"cuda|tensor|[pe]核|大小核|效能核|效率核|performancecores|efficiencycores", q):
                continue
            token = _literal(v[name])
            add(cue, name, f'{v[name]} {name if en else label}',
                rf"{token}(?:個|條)?(?:{cue})|(?:{cue})(?:數|count)?(?:是|為|:|=|is)?{token}")
        add(r"最高時脈|最高頻率|最大時脈|max(?:imum)?(?:cpu)?(?:clock|frequency)|turbo", "max",
            cap + f'{v["max_ghz"]} GHz', _literal(f'{v["max_ghz"]} GHz'), True)
    elif key == "panel" and (not has(r"外接|external|螢幕輸出|monitor", q) or has("內建|內屏|internal|builtin", q)):
        if has("典型|typical|平均|最低亮|minimumbrightness|持續亮|fullwhite|sdr亮", q) and not has("峰值|peak|最高亮", q):
            q = re.sub("亮度|明亮|nits|brightness|luminance", "", q)
        if has("camera|webcam|鏡頭", q) and not has("螢幕解析|面板解析|screenresolution|displayresolution", q):
            q = re.sub("解析|分辨|畫素|像素|resolution|pixel", "", q)
        for i, value in enumerate(fields._panel(q, v, en)):
            if value == v["technology"] and not has("類型|技術|種類|材質|type|technology|oled", q):
                continue
            token = value
            if value.endswith(" nits") or value.endswith(v["contrast"]) or value.endswith(v["aspect"]):
                token = value.split(" ")[-1] if not value.endswith(" nits") else " ".join(value.split()[-2:])
            elif v["resolution_name"] in value:
                token = value.split()[-1]
            add(".", "spec" + str(i), value, _literal(token), value.endswith(" nits"))
    elif key == "battery":
        add("電池容量|電量|幾wh|多少wh|batterycapacity|capacity|watthour|儲能|能量", "capacity",
            f'{v["capacity_wh"]} Wh')
        add("化學|種類|類型|鋰|chemistry|batterytype|liion|lithium", "chemistry", v["chemistry"],
            "liion|鋰離子|lithiumion")
    elif key == "adapter" and not has("轉接|dock|hub|wireless", q):
        add("功率|額定|幾w|多少w|watt|ratedpower|powerrating|powerbrick|adapterpower", "rating",
            f'{v["rated_w"]} W AC', _literal(f'{v["rated_w"]} W'))
    elif key == "keys":
        add("鍵程|行程|travel|keystrokedepth", "travel", cap + f'{v["max_travel_mm"]} mm', _literal(f'{v["max_travel_mm"]} mm'), True)
        add("背光|rgb|zone|backli", "zones", f'{v["rgb_zones"]}-zone RGB', rf'{_literal(v["rgb_zones"])}(?:區|zone)')
        add("nkey|多鍵|rollover|防衝|nkro", "rollover", v["rollover"], "nkey|nkro")
    elif key == "net":
        add("無線|wifi|wlan|802", "wifi", f'Wi-Fi {v["wifi_gen"]} ({v["standard"]} {v["configuration"]})',
            _literal(v["standard"]) + r".*?" + _literal(v["configuration"]))
        add("藍芽|bluetooth|bt版", "bt", "Bluetooth " + v["bluetooth"], r"bluetooth(?:version|版本|:|為|是|is)?" + _literal(v["bluetooth"]))
        add("有線|乙太|ethernet|(?<!w)lan", "wired", "LAN " + v["lan"], r"(?:ethernet|lan|有線|乙太).{0,12}" + _literal(v["lan"]))
    elif key == "audio":
        add("喇叭|揚聲|speaker", "speakers", f'{v["speakers"]} × {v["watts_each"]} W',
            rf'{_literal(v["speakers"])}(?:x|個|speakers?).{{0,12}}{_literal(str(v["watts_each"]) + " W")}')
        for i, cue in enumerate(("麥克風|microphone", "atmos|全景聲|音效技術", "smartamp|擴大機|功放|音效技術")):
            add(cue, str(i), v["features"][i])
    elif key == "camera":
        add("視訊|解析|紅外|camera|webcam|鏡頭|resolution|infrared", "webcam", v["webcam"])
        add("麥克風|陣列|收音|microphone|arraymic", "mic", v["microphone"], "arraymic|陣列")
        add("人臉|登入|hello|facial|face|login", "login", v["authentication"], "windowshello")
    elif key == "ram":
        add("速度|時脈|頻率|speed|mhz|frequency", "speed", f'{v["rate_mhz"]} MHz')
        add("類型|世代|ddr|memorytype|ramtype", "type", v["memory_type"], "(?<!g)" + _literal(v["memory_type"]))
        add("插槽|插座|sodimm|slots|sockets", "sockets", f'{v["sockets"]} × {v["form_factor"]} sockets',
            _literal(v["sockets"]) + r"(?:x|個)?" + _literal(v["form_factor"]))
        if not has(support._SLOT, q) or has("整體|總上限|overall|total", q):
            add("最大|最高|上限|最多|maximum|maxram|maxmemory|limit", "max", cap + f'{v["max_gb"]} GB',
                _literal(f'{v["max_gb"]} GB'), True)
    elif key == "ssd":
        add("介面|協定|nvme|interface|storagetype", "interface", v["storage_type"], "nvme")
        for slot in v["slots"]:
            lanes = f'x{slot["lanes"]}' if slot["lanes"] else ""
            gen = f'Gen{slot["pcie_gen"]}{lanes}'
            add("槽|slots|世代|generation|各代", gen, f'{slot["count"]} × PCIe {gen} {slot["form"]}', _literal(gen))
    elif key in fields._SIDES:
        for p in v["ports"]:
            kind = p["type"].split(" Jack")[0]
            if kind != "USB-C":
                add(fields._PORTS[kind], kind, p["label"])
            else:
                for attribute, label, cue in (("thunderbolt", "Thunderbolt", "thunderbolt"),
                                              ("displayport", "DisplayPort", fields._DP),
                                              ("power_delivery", "Power Delivery", fields._PD)):
                    add(cue + "|typec", attribute, f'Type-C {label} {p[attribute]}', _literal(label + str(p[attribute])))
                add("usb4|typec", "usb", "Type-C " + p["usb"], _literal(p["usb"]))
    elif key.startswith("gpu."):
        add(r"顯卡|顯示卡|型號|gpu|rtx|model|graphics", "model", v["model"], _literal(re.search(r"rtx\d+(?:ti)?", norm(v["model"]))[0]))
        add(r"顯存|顯示記憶體|vram|gddr|gpumemory|graphicsmemory", "vram", f'{v["vram_gb"]} GB {v["memory_type"]}',
            _literal(str(v["vram_gb"]) + " GB") + ".*?" + _literal(v["memory_type"]))
        if not has("tdp|基頻|baseclock|持續|sustained|withoutdynamicboost|不含dynamicboost", q):
            suffix = " (may vary by scenario)" if en else "（依情境而異）"
            w = f'{v["max_graphics_power_with_dynamic_boost_w"]} W'
            add("功率|功耗|幾w|watt|power|tgp|mgp|dynamicboost", "power", cap + w + " (Dynamic Boost)" + suffix,
                _literal(w) + ".*?dynamicboost|dynamicboost.*?" + _literal(w), True)
            clock = f'AI Boost {v["ai_boost_mhz"]} MHz = {v["boost_clock_mhz"]} MHz Boost Clock + {v["oc_mhz"]} MHz OC'
            add(r"時脈|頻率|超頻|aiboost|boostclock|overclock|mhz|oc值", "clock", clock + suffix,
                "aiboost[:=為是]?" + _literal(str(v["ai_boost_mhz"]) + "MHz") + ".*?" +
                _literal(str(v["boost_clock_mhz"]) + "MHz") + ".*?" + _literal(str(v["oc_mhz"]) + "MHz"))
    return options


def _scope(text, key, row):
    """Numerals are useful only inside a named, affirmative subject."""
    if key.startswith("gpu."):
        model = re.search(r"rtx\d+(?:ti)?", norm(row["values"]["model"]))[0]
        buckets = re.split("(" + _CARD + ")", norm(text))
        names = {model, key.split(".")[1]}
        return "".join(n + s for n, s in zip(buckets[1::2], buckets[2::2]) if n in names and not has(_NEG, s))
    if key in fields._SIDES:
        buckets = re.split("(" + "|".join(fields._SIDES.values()) + ")", text, flags=re.I)
        return norm(" ".join(s for n, s in zip(buckets[1::2], buckets[2::2]) if has(fields._SIDES[key], n)))
    # Isolate disclaimers after a positive statement. The adapter's watts
    # must never fill the battery slot even in a single compound sentence.
    parts = []
    for sentence in review._parts(text):
        for phrase in re.split(r"[,，]|\band\b|以及|和|與", sentence, flags=re.I):
            fragment = re.split(_GAP, norm(phrase), maxsplit=1)[0]
            if not fragment or has(_NEG, fragment) and not re.search(r"\d", fragment):
                continue
            owners = {k for k in ("battery", "adapter", "cpu", "ram", "gpu", "audio", "ssd", "panel", "camera")
                      if has(TOPIC[k], phrase)}
            if "adapter" in owners and not has("電池|battery|liion", fragment):
                owners.discard("battery")
            if owners and key not in owners and key in {"battery", "adapter", "cpu", "ram", "audio", "ssd", "panel", "camera"}:
                continue
            parts.append(fragment)
    return " ".join(parts)


def _correct(text, groups, committed, en, changes):
    """Edit an explicitly labelled scalar, never an unbound number, operand,
    example, or value belonging to an unretrieved variant."""
    rules = []
    cap = "up to " if en else "最高 "

    def rule(cue, unit, field, role, suffix, bound=False):
        if field in groups:
            value = str(groups[field]["values"][role]) + " " + suffix
            rules.append((cue, unit, value, bound, field + "." + role))

    rule("快取|緩存|cpu cache|cache", "mb|gb|mhz|ghz", "cpu", "cache_mb", "MB")
    rule("電池容量|電池電量|battery capacity|battery energy", "wh|w|瓦時?", "battery", "capacity_wh", "Wh")
    rule("變壓器(?:額定)?功率|ac adapter(?: rating| wattage)?", "wh|w|瓦時?", "adapter", "rated_w", "W")
    rule("反應時間|響應時間|response time", "ms|hz|毫秒", "panel", "response_ms", "ms")
    rule("刷新率|更新率|refresh rate", "ms|hz|毫秒", "panel", "refresh_hz", "Hz")
    rule("螢幕峰值亮度|峰值亮度|peak brightness", "nits?|尼特", "panel", "peak_nits", "nits")
    rule("鍵程|key travel", "mm|毫米", "keys", "max_travel_mm", "mm", True)
    rule("ram speed|記憶體速度", "mhz|ghz|gb", "ram", "rate_mhz", "MHz")
    rule("ram 上限|記憶體上限|maximum ram", "mhz|gb", "ram", "max_gb", "GB")
    for cue, units, value, bound, name in rules:
        pattern = (rf"(?<![a-z])({cue})(\s*(?:為|是|達|:|：|=|is|of)?\s*(?:最高|至多|up to)?\s*)"
                   rf"(\d+(?:\.\d+)?\s*(?:{units}))(?![a-z0-9])")

        def edit(m):
            if m.start(3) < len(committed):
                return m[0]
            context = re.split(r"[;；。!?，,]|\.(?=\s)", text[:m.start()])[-1]
            if has(_NEG + "|典型|假設|非|如果|外接|每槽|出廠|actual|per slot|installed|example|external|typical|if |each|not ", context):
                return m[0]
            new = (cap if bound and not has(_BOUND, norm(context + m[2])) else "") + value
            if norm(m[3]) == norm(new):
                return m[0]
            changes.append("correct:" + name)
            return m[1] + m[2] + new

        text = re.sub(pattern, edit, text, flags=re.I)
    return text


def _title(key, row, en):
    if key.startswith("gpu."):
        return row["variants"][0] + " GPU"
    if key in fields._SIDES:
        return key.title() if en else ("左側" if key == "left" else "右側")
    return key.upper() if key in {"cpu", "ram", "ssd"} else (key.title() if en else row["label"])


def _relation(question, groups, en):
    """Compare only one explicitly requested scalar across named variants."""
    q = norm(question)
    if len(groups) < 2 or not has(_REL, q) or has(r"排序|差多少|多少倍|差幾|至少|算|轉換|排序|atleast|howmuch|differencein|sort|rank|[<>]|\d+(?:gb|mhz|w)", q):
        return ""
    if set(groups) == set(fields._SIDES):
        return fields._relationship(q, groups, en)
    if not all(k.startswith("gpu.") for k in groups):
        return ""
    requested = set(re.findall(_CARD, q))
    valid = {k.split(".")[-1] for k in groups}
    valid.update(re.search("rtx\\d+(?:ti)?", norm(r["values"]["model"]))[0] for r in groups.values())
    if not requested <= valid or (len(requested) < 2 and len(groups) != 3):
        return ""
    axes = [(attr, role, unit) for cue, attr, role, unit in (
        ("顯存|顯示記憶體|vram|gpumemory", "vram_gb", "VRAM", "GB"),
        ("aiboost", "ai_boost_mhz", "AI Boost", "MHz"),
        ("boostclock", "boost_clock_mhz", "Boost Clock", "MHz"),
        ("功率|功耗|power|tgp|mgp|dynamicboost", "max_graphics_power_with_dynamic_boost_w", "Max GPU power (Dynamic Boost)" if en else "最高顯卡功率（含 Dynamic Boost）", "W"),
    ) if has(cue, q)]
    if len(axes) != 1:
        return ""
    attr, role, unit = axes[0]
    values = {}
    for row in groups.values():
        values.setdefault(row["values"][attr], []).append(row["variants"][0])
    ordered = sorted(values, reverse=True)
    parts = [" / ".join(values[n]) + f" {n} {unit}" for n in ordered]
    label = ("equal" if en else "相同") if len(values) == 1 else ("highest to lowest" if en else "由高至低")
    note = "" if unit == "GB" else (" (may vary by scenario)" if en else "（依情境而異）")
    return f"{role} ({label}) " + ", ".join(parts) + note


def finalize(question, selected, result, calc, committed):
    action, text, checks = repair_answer(question, selected, result, calc, committed)
    changes, lost = [], []
    checks.update(lp_changed=False, lp_status="skipped", lp_reasons=changes, lp_lost=lost)
    if (not selected or result["finish"] != "stop" or checks["guard"] != "protocol"
            or checks.get("repair_guard", "protocol") != "protocol"
            or action not in ("answer", "insufficient") or not text.startswith(committed)
            or checks.get("original_check") in {"policy", "unsupported_verdict", "untrusted_quote"}
            or _OMIT.search(question) or has(_LIMIT, norm(question))):
        return action, text, checks
    docs = review._sources(selected)
    rows = support.fields(docs)
    if len(selected) != len(rows) or not all(k.startswith("am6h.") for k in selected):
        return action, text, checks
    wanted, absent = targets(question, docs)
    groups = {k: rows[k] for k in wanted if not (k.startswith("gpu.") and "gpu" in absent)}
    q, en = norm(question), locale(question) == "en"
    draft = result["raw"].partition("|")[2].strip()
    safe_edit = not calc and action == "answer" and not has(_REL + r"|如果|假設|實際|實測|外接|guarantee|compatib|example|比較|差多少|差幾|[<>]", q)
    revised = _correct(text, groups, committed, en, changes) if safe_edit else text
    parts = [revised]
    computed = set(calc["sources"]) if calc else set()
    for key in sorted(groups, key=lambda k: fields._position(question, k, groups[k])):
        if "am6h." + key in computed:
            continue
        row = groups[key]
        old, new = _scope(draft, key, row), _scope(revised, key, row)
        extras = []
        for fact in _requests(key, row, q, en):
            if fact.found(new):
                continue
            restored = fact.found(old)
            if restored:
                lost.append(fact.name)
            # Do not expand an unresolved or hypothetical request from a
            # topical overlap. Only replace actually lost, evidenced slots.
            if not restored and (action == "insufficient" or calc or
                    has("相容|兼容|外接|compatib|guarantee|實測|預裝|保證|安裝|installed|只有|只要|只列|only", q)):
                continue
            extras.append(fact.value.replace("™", "").replace("®", ""))
            changes.append(("restore:" if restored else "complete:") + fact.name)
        if extras:
            parts.append(_title(key, row, en) + " " + ", ".join(extras))
    if not calc and action == "answer" and not absent:
        comparison = _relation(question, groups, en)
        if comparison and norm(comparison) not in norm(text) and not has(r"由高至低|highesttolowest|兩側版本不同|versionsdiffer", norm(text)):
            parts.append(comparison)
            changes.append("comparison")
    mode = action
    if not calc and action == "answer" and MISSING.search(draft) and not has(_GAP, norm(text)):
        gaps = [g for g in review._plan(question, docs)[1] if g in support.ABSENT or g in support.OTHER]
        if gaps:
            parts.append(review._unlisted(gaps, en))
            changes.extend("unknown:" + g for g in gaps)
            mode = "insufficient"
    if not changes:
        checks["lp_status"] = "kept"
        return action, text, checks
    body = review._join(parts, en)
    if not body.endswith((".", "。")):
        body += "." if en else "。"
    tag = "A|" if mode == "answer" else "M|"
    if (len(body) > 900 or not body.startswith(committed)
            or checked(tag + body, question, list(selected)) != (mode, body, "protocol")):
        checks["lp_status"] = "abstained"
        return action, text, checks
    checks.update(lp_changed=True, lp_status="reconciled", before_lp=checks.get("validation"),
                  validation="slot_reconciliation", revised=True, repair_guard="protocol")
    return mode, body, checks
