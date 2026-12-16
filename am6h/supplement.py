"""One bounded, de-duplicated field lookup in the same approved product corpus.

Query hints select keys only. Values are always read from the supplied evidence.
"""
from __future__ import annotations

import json
import re
from time import perf_counter_ns
import unicodedata

from .config import ARCH, DATA


_DICT = DATA / "dictionaries"
_LEFT, _RIGHT = "am6h.left", "am6h.right"
_PORTS = (_LEFT, _RIGHT)
_GPU = ("am6h.gpu.bzh", "am6h.gpu.byh", "am6h.gpu.bxh")


def _normalize(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    return re.sub(r"\s+", " ", re.sub("[‐‑‒–—−]", "-", text)).strip()


def _entries(name):
    return json.loads((_DICT / (name + ".json")).read_bytes())["entries"]


def _compile():
    # Match longer phrases first, so 'video memory' and 'processor cache'
    # do not accidentally expand to system RAM. English boundaries permit
    # adjacent CJK characters. Ambiguous phrases alone cause no extra lookup.
    fields, phrases = {}, {}
    for row in _entries("hardware_terms"):
        term = row["id"][3:]
        fields[term] = row["evidence_ids"]
        for s in [*row["labels"].values(), *row["query_hints"]]:
            phrases.setdefault(_normalize(s), (term,))
    for row in _entries("synonyms"):
        if row["handling"] == "contextual_recall":
            terms = tuple(t[3:] for t in row["term_ids"])
            for s in [*row["expressions"].values(), *row["typo_candidates"]]:
                phrases.setdefault(_normalize(s), terms)

    # Supplement shorter everyday terms and plural forms.
    for term, words in {
        "os": "作業系統|操作系統|作业系统|operating systems|uefi|win 11|預裝|预装",
        "cpu": "cores|threads|cpu model|cache|核心|幾核|时钟|主頻|主频|275hx|275 hx",
        "gpu": "rtx|geforce|gpus|graphics|graphics cards|gddr|graphics processing unit|顯示核心|繪圖卡|显存容量|獨立顯卡|顯卡記憶體",
        "panel": "panel|screen|螢幕|屏幕|螢屏|屏顯|面版|screen diagonal|refresh|pixel density|pixel count|gamut|brightness|luminance|optimus|tüv|tuv|藍光|蓝光|幾吋|幾寸|反應時長|色準|色准|高刷|aspect ratio",
        "ram": "memory|dimm|dimms|so-dimms|sodimms|ddr|記憶體條",
        "ssd": "storage|drives|drive|ssds|固態|固态|儲存|存储|磁碟|硬碟機|保固期|質保|gen 5|gen 4",
        "keyboard": "backlighting|backlight|背光|燈效|灯效|键帽|鍵帽|無衝|无冲|rollover",
        "microsd": "card reader|sd card|sd reader|memory card|讀卡器|記憶卡|存储卡|卡槽|讀卡|读卡",
        "audio_jack": "耳機|耳机|耳麥|耳麦|headset|headphones|combo jack|mic jack|headphone jack",
        "audio": "speaker|sound|audio|amp|amplifier|atmos|音質|音质|聲音|声音|擴大機|功放|音箱",
        "webcam": "web cam|webcams|face recognition|facial recognition|face unlock|人臉|人脸|臉部|脸部|視訊|视讯|鏡頭|摄像|攝像|視像|麥克風陣列",
        "wifi": "network|networking|wireless|wi fi|無線|无线|網卡|网卡|網速|网速|通訊|通信",
        "lan": "有線|有线|wired|gigabit",
        "rj45": "網線|网线|網路埠|網路線|水晶頭|水晶头",
        "tpm": "security|ptt|trusted platform|信任平台|安全晶片|安全芯片|安全裝置|安全装置",
        "battery": "續航|续航|鋰電|锂电|watt-hours|watt hours|lithium|li ion",
        "adapter": "power supply|ac power|ac brick|ac adaptor|變壓|适配器|電源磚|電源供應器|電源適配器",
        "dimensions": "dimensions|thick|width|depth|height|長寬|长宽|多厚|多寬|多宽|多長|多长|機身大小|三圍|三围",
        "weight": "weigh|weighs|weighing|heavy|mass|kg|公斤|千克|幾斤|幾公斤",
        "color": "colour|color|colours|colors|finish|色系|外觀|外观|塗裝|涂装|機身色|机身色",
        "notes": "地區|地区|區域差異|各國|各国|country|countries|region|regions|regional|retailer|dealer|經銷商|经销商|實際交付|theoretical|理論值|理论值|trademark|商標|商标|footnote|footnotes",
    }.items():
        for s in words.split("|"):
            phrases.setdefault(s, (term,))
    def pattern(s):
        return (r"(?<![a-z0-9])" if s[0].isascii() else "") + re.escape(s) + (
            r"(?![a-z0-9])" if s[-1].isascii() else "")
    compiled = re.compile("|".join(map(pattern, sorted(phrases, key=len, reverse=True))))
    return fields, phrases, compiled


_FIELDS, _PHRASES, _PATTERN = _compile()


def _requirements(question: str):
    q = _normalize(question)
    terms = list(dict.fromkeys(t for m in _PATTERN.finditer(q) for t in _PHRASES[m[0]]))
    def search(pattern):
        return re.search(pattern, q)
    # Distinguish SKU and GPU designations, including multiple or conflicting
    # designations. They select lookup keys only; the source supplies all values.
    gpu_names = [
        key for (key, name) in zip(_GPU, ("5090", "5080", "5070"))
        if search(r"(?<!\d)" + name + r"(?!\d)")
    ]
    skus = [key for key in _GPU if search(
        r"(?<![a-z0-9])(?:am6h[ -]?)?" + key[-3:] + r"(?![a-z0-9])")]
    gpu_request = any(_FIELDS[t][0] in _GPU for t in terms)
    gpu_request |= bool(search(r"圖形功率|图形功率|繪圖功率|顯示記憶|加速時脈|gddr\s*\d|v-?ram(?![a-z])"))
    specific = list(dict.fromkeys(skus + gpu_names))
    variants = []
    if gpu_request or gpu_names or (skus and (not terms or search(
            r"版本差|差別|差異|差异|不同|比較|比较|compare|differ|boost|功率|瓦數|時脈|時鐘|频率|watt"))):
        variants = specific or list(_GPU)
        if search(r"各款|各版|各型|每款|所有版本|三款|三個版本|全系列|all (?:three|variants|models)|each variant"):
            variants = list(_GPU)

    # Identify side-specific anchors independently of generic USB/DP language.
    # Respect explicit sides. Ask for both where a protocol spans both sides.
    left = bool(search(r"左|(?<![a-z])left(?![a-z])"))
    right = bool(search(r"右|(?<![a-z])right(?![a-z])"))
    both = bool(search(r"兩側|两侧|雙側|双侧|兩邊|两边|both sides|each side|either side"))
    generic = bool(search(r"連接埠|接口|連接孔|插孔|埠|擴充塢|扩展坞|(?<![a-z])(?:ports?(?![a-z])|i/o|dock|usb|type[- ]?[ac]|tb[45]|thunderbolt|dp[12]|pd\d)"))
    supports = bool(set(terms) & {"usb", "usb_a", "usb_c", "pd", "thunderbolt", "displayport"})
    forced = []
    for version, dp, key in (("5", r"2\.1", _LEFT), ("4", r"1\.4", _RIGHT)):
        if search(r"(?:thunderbolt|雷電|雷电|雷雳|tb)[™ -]*" + version + r"(?!\d)"
                  r"|(?:display ?port|dp)[™ -]*" + dp + r"(?!\d)"):
            forced.append(key)
    ids = [*_PORTS] if both else [x for x, flag in zip(_PORTS, (left, right)) if flag]
    if not ids:
        ids = forced
    common, secondary = [], []
    for t in terms:
        mapped = _FIELDS[t]
        if t == "contrast" and not search(r"對比度|对比度|contrast|明暗"):
            continue  # 對比 can also be the verb 'compare'.
        if t == "panel" and search(r"(?:外接|接上?|連接|连接|外部|external).{0,14}(?:螢幕|屏幕|顯示器|display|screen)"):
            continue  # An attached monitor does not describe the built-in panel.
        if mapped[0] in _GPU or t in {"usb", "usb_a", "usb_c", "pd", "thunderbolt", "displayport"}:
            continue
        if t in {"ram", "os"}:
            common.append(mapped[0])
        elif t == "microphone":
            common.append("am6h.camera")
            secondary.append("am6h.audio")
        elif t == "lan":
            common.append("am6h.net")
            if generic:
                secondary.append(_LEFT)
        elif t == "rj45":
            common.append(_LEFT)
            secondary.append("am6h.net")
        else:
            common.extend(mapped)
    if not ids and (supports or (generic and not set(common).intersection(_PORTS))):
        ids = list(_PORTS)
    if search(r"(?<![a-z])ghz|處理器核心|处理器核心"):
        common.append("am6h.cpu")
    if search(r"瓦特小時|瓦特小时|(?<![a-z])w[ -]?h(?![a-z])"):
        common.append("am6h.battery")
    if search(r"(?<![a-z])hz(?![a-z])|解析度|分辨率|resolution") and "am6h.camera" not in common:
        secondary.append("am6h.panel")
    # Prefer exact keys over generic all-variant expansion when capped.
    groups = [variants, ids, common, secondary] if specific else [ids, common, variants, secondary]
    return list(dict.fromkeys(i for group in groups for i in group)), terms


def overview(question):
    """A general introduction, without a particular feature or SKU request."""
    return (bool(re.search(r"特色|亮點|亮点|主要特點|簡介|介绍一下|介紹一下|概[要覽]|"
                           r"\b(?:overview|highlights|(?:key|main|notable) features)\b",
                           question, re.I))
            and not _requirements(question)[0])


def supplement(question: str, initial: list[str], engine, extra: dict | None = None) -> dict:
    """Append at most three distinct field hits; never replace the original Top3."""
    start = perf_counter_ns()
    ids = list(dict.fromkeys(initial))
    if len(ids) > ARCH.top_k or not set(ids).issubset(engine._allow):
        raise ValueError("Expected a trusted Top3")
    needed, terms = _requirements(question)
    if not needed and overview(question):
        needed = ["am6h.cpu", "am6h.panel", "am6h.battery"]
    missing = [key for key in needed if key not in ids]
    audit = dict(before_ids=[], after_ids=[], filtered=0, rejected=[])
    added, filter_ms = [], 0.0
    if missing:
        t = perf_counter_ns()
        audit = engine._filter(extra)
        filter_ms = (perf_counter_ns() - t) / 1e6
        allowed = set(audit["after_ids"])
        if not set(ids).issubset(allowed):
            raise ValueError("Initial pool no longer trusted")
        added = [key for key in missing if key in allowed][:ARCH.max_extra]
    return dict(ids=ids + added, initial=ids, needed=needed, missing=missing,
                added=added, unresolved=[key for key in missing if key not in added],
                attempted=bool(missing), terms=terms, method="field_lookup",
                filter_ms=filter_ms, ms=(perf_counter_ns() - start) / 1e6, **audit)
