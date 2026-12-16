"""Attribute-level gaps beyond the ordinary field and conditional checks.

Predicates describe a requested property, never an answer or a product fact.
Only project values from the current request's authenticated source rows.
"""
import re

from . import review as base, support
from .generation import locale
from .validate_facts import excerpt, has, norm, targets
from . import missing


# Scope, request, public label. Empty scope is reserved for unambiguous
# measurements which have no dedicated row (e.g. chassis composition).
_ATTRS = {
    "core_split": ("cpu", r"performancecores?|efficien(?:t|cy)cores?|corepartition|[pe]核|大小核|效能核|效率核|性能核|能效核",
                   "the breakdown by core type", "不同類型核心的數量"),
    "cpu_power": ("cpu", r"處理器功耗|处理器功耗|cpu(?:的)?(?:功率|功耗|瓦數|power|watt)|(?:pl1|pl2)(?!\d)|processorbasepower|max(?:imum)?turbopower",
                  "CPU power ratings", "處理器功耗"),
    "compute": ("gpu cpu", r"cudacores?|cuda核心|tensorcores?|rtcores?|流處理器|運算單元數|算力|\d+tops|ail?tops|tflops|npu(?:效能|性能|速度|performance)",
                "accelerator core count or compute throughput", "加速核心數或運算效能"),
    "bus": ("gpu", r"位[寬宽]|匯流排寬度|总线宽度|buswidth|memorybus|memorybandwidth|顯存頻寬|显存带宽|gddr\d*(?:速度|速率|speed)",
            "graphics memory interface width or speed", "顯示記憶體位寬或速率"),
    "gpu_base": ("gpu", r"基礎時脈|基頻|基准频率|基礎頻率|base(?:clock|frequency)|stockclock",
                 "GPU base frequency", "GPU 基礎時脈"),
    "panel_surface": ("panel", r"霧面|雾面|亮面|鏡面|防眩|抗反射|鍍膜|塗層|matte|glossy|antiglare|antireflect|coating",
                      "display surface treatment", "面板表面處理"),
    "panel_dimming": ("panel", r"pwm|調光|调光|閃爍|频闪|flicker|dimming",
                      "dimming or flicker behavior", "調光方式或閃爍表現"),
    "calibration": ("panel", r"deltae|δe|色差|色準數值|校色報告|calibrationreport|colour?error",
                    "measured color error", "色差實測值"),
    "response_mode": ("panel", r"gtg|g2g|graytogray|greytogrey|mprt|灰階響應|灰階反應",
                      "the response time measurement method", "反應時間的測定方式"),
    "mount": ("ram ssd", r"焊[死接]|板載|板载|soldered|onboardmemory|userreplaceable|可自行更換|能否拆卸",
              "mounting or user replacement", "焊接或自行更換條件"),
    "drive_protocol": ("ssd", r"(?<![a-z])sata|sata(?:ssd|drive)|raid(?:$|[?.？]|模式)|nvme(?:版本|version|\d\.\d)",
                       "additional drive protocols or versions", "其他硬碟協定或協定版本"),
    "installed": ("ram ssd os", r"預設(?:有|是|容量|搭載|安裝)|實際搭載|實際裝|內建多少|出貨(?:就有|預設|多少|幾)|買回來|隨附容量|"
                  r"comes?with(?:howmuch|howmany|\d+[gt]b)|(?:default|included|standard|stock|asbuilt)(?:ram|memory|ssd|capacity|storage|os)|"
                  r"howmuch.{0,18}(?:included|standard|preconfigured)|ships?asstandard|preconfiguredwith",
                  "the supplied configuration", "出貨時的實際配置"),
    "order": ("ram ssd", r"(?:幾|多少|哪|怎麼|哪種|[0-9]+)[支條条顆].{0,6}(?:組成|配置|出貨|預裝)|"
              r"(?:module|stick|drive)(?:configuration|arrangement)|\d+x\d+[gt]b|\d+[gt]bx\d+",
              "the supplied module configuration", "預裝模組的組合"),
    "service": ("battery", r"可拆|可換|自行更換|可替換|removable|replaceable|hotswap",
                "battery removability", "電池是否可拆換"),
    "charge": ("battery adapter left right", r"快充|快速充[電电]|fastcharg|quickcharg|充電曲線|充電速度|充电速度|charg(?:ing|e)rate",
               "fast charging support or charging rate", "快充支援或充電速率"),
    "pd_watts": ("left right", r"(?:typec|pd|usb充電).{0,14}(?:能供多少|[支接]援多少|最大輸入|電力上限|能充多少|多少功率|能帶動|wattage|powerrating|powerbudget|powerlimit)|"
                 r"(?:wattage|powerrating|最大輸入|功率上限).{0,12}(?:typec|pd)",
                 "USB-C PD wattage", "USB-C PD 充電瓦數"),
    "output": ("left right", r"(?:hdmi|thunderbolt|dp|外接|external).{0,17}(?:[48]k(?:[?.？]|$|輸出|螢幕|顯示)|\d+hz|輸出上限|最高更新率|最大刷新率|outputmode)|"
               r"(?:[48]k@?\d+hz|[48]k輸出).{0,16}(?:hdmi|dp|typec)|同時(?:驅動|輸出|外接).{0,8}(?:螢幕|顯示器)",
               "external display output modes", "外接顯示器的輸出模式"),
    "jack": ("right audio", r"\d+(?:\.\d+)?mm(?:耳|音|插|jack|audio|headphone)|(?:耳機孔|音源孔|audiojack).{0,8}(?:幾mm|多少mm|口徑|直徑|\d+\.\d+mm)",
             "audio jack diameter", "音源孔直徑"),
    "keyboard": ("keys", r"防潑|防泼|防水|spillresistant|waterproof|actuation(?:force|point)|觸發力|按壓力",
                 "keyboard protection or actuation characteristics", "鍵盤防護或按鍵觸發特性"),
    "sensor": ("camera", r"像素數|幾百萬|megapixels?|視角|廣角|fieldofview|autofocus|自動對焦|感光元件",
               "camera sensor, focus or viewing angle", "鏡頭感光元件、對焦或視角"),
    "mic": ("camera audio", r"幾(?:個|支|顆)麥克風|麥克風(?:數量|個數|有幾)|howmany(?:array)?mic|mic(?:rophone)?count|降噪|降噪音|noisecancell",
            "microphone count or noise cancellation", "麥克風數量或降噪功能"),
    "radio": ("net", r"天線數|幾根天線|頻段|频段|\d+ghz頻|mhz頻寬|antennacount|howmanyantennas|bandsupport|frequencybands?|bluetoothcodec|藍牙編碼",
              "radio bands, antenna count or codecs", "無線頻段、天線數量或編碼"),
    "build": ("", r"(?:機身|外殼|外壳|上蓋|底殼|机身)(?:是什麼|採用什麼|的|是|用)?(?:材質|材质|材料|金屬|鋁)|"
              r"(?:chassis|case|lid|body)(?:material|madeof|construction)|(?:alumin[ui]+m|metal|plastic)(?:chassis|body|lid)",
              "chassis material", "機身材質"),
    "biometric": ("", r"指[紋纹](?:辨識|解鎖|識別|识别|登入|感測|讀取|模組|登錄)|fingerprint(?:sensor|reader|unlock|login|scanner|recognition)",
                  "fingerprint authentication", "指紋驗證"),
    "firmware": ("", r"bios(?:版本|版號|更新|version|revision)|secureboot|安全開機|安全启动|(?:linux|ubuntu)(?:支援|支持|相容|兼容|support|driver|compatib)",
                 "the requested firmware or OS support details", "所問的韌體或系統支援細節"),
    "thermal": ("", r"(?:滿載|满载|待機|運作|表面|核心|散熱|cpu|gpu)(?:時的?|的)?(?:溫度|温度)|攝氏幾度|幾度c|"
                r"(?:cpu|gpu|operating|load|idle|surface)temp|howhot|degreescel[cs]ius",
                "operating temperature", "運作溫度"),
}
_PATTERNS = {k: re.compile(p) for k, (_, p, *_) in _ATTRS.items()}
_SKIP = re.compile(r"(?:不問|別列|無需|不需要|不用|無關|不要|不討論|不考慮|不在乎|notasking|excluding|ignore|notinterested|dontcareabout).{0,7}$")


def _cue(text):
    # Keep P-core distinct from "the cores" after whitespace normalization.
    return norm(re.sub(r"(?i)(?<![a-z])[pe][\s‐‑-]*cores?(?![a-z])", "corepartition", text))


def _detect(question, docs):
    """Bind a condition to the nearest explicit subject, including ellipsis."""
    whole = _cue(question)
    candidates = [k for k, p in _PATTERNS.items() if p.search(whole)]
    if not candidates:
        return {}
    found, previous = {}, set()
    for clause in base._questions(question, docs):
        # Avoid reading the middle of "dimming" as the RAM acronym DIMM.
        rows, absent = targets(re.sub(r"(?i)\bdimming\b", "調光", clause), docs)
        scope = {k.split(".")[0] for k in (*rows, *absent)} - {"notes"}
        previous = scope or previous
        q = _cue(clause)
        for key in candidates:
            for match in _PATTERNS[key].finditer(q):
                if _SKIP.search(q[:match.start()]):
                    continue
                fields = set(_ATTRS[key][0].split())
                if fields and not fields.intersection(previous):
                    continue
                if key == "installed" and has(r"因地|依地|不同|而異|vary|differ", q):
                    continue
                found.setdefault(key, set()).update(fields & previous)
    return found


def hold(question, selected):
    return bool(selected and _detect(question, base._sources(selected)))


def _project(key, row, q, en):
    """Keep independently listed specifications. Do not substitute a nearby
    measured quantity for a different role (e.g. clock versus base clock).
    """
    field, v = row["field"], row["values"]
    extra = []
    if field == "cpu":
        q = re.sub(_ATTRS["core_split"][1], "", q)
    if field == "gpu" and has(r"aiboost|boostclock|超頻|oc值", q):
        details = (f'{row["variants"][0]} GPU AI Boost {v["ai_boost_mhz"]} MHz '
                   f'({v["boost_clock_mhz"]} MHz Boost Clock + {v["oc_mhz"]} MHz OC)')
        extra.append(details + (" (may vary by scenario)" if en else "（依情境而異）"))
    if field == "ssd" and has("介面|接口|協定|nvme|interface|storagetype", q):
        extra.append(v["storage_type"])
    if field == "panel":
        if has(r"輸出|外接|external|hdmi|thunderbolt", q) and not has("內建|內屏|internal|builtin", q):
            q = re.sub("解析度|resolution|刷新|更新率|refresh", "", q)
        if has("色域|gamut", q):
            q += "dci"
    if field in ("left", "right"):
        if has(r"pd(?:版本|協定|規格|version)|版本|protocol|thunderbolt", q):
            q += "version"
        if has(r"microsd|讀卡|uhs", q):
            extra.extend(("Right " if en else "右側 ") + p["label"] for p in v["ports"] if p["type"] == "MicroSD")
    if field == "camera" and has("webcam|紅外線|人臉|windowshello|ir鏡頭", q):
        q += "resolution"
    if field == "keys" and has("nkey|防鬼鍵|rollover", q):
        extra.append(v["rollover"])
    if field == "net" and has("wifi|無線網路", q):
        q += "standard"
    if field == "os" and has("商務|business", q):
        extra.append(("Recommended for business " if en else "商務推薦 ") + v["business_recommendation"])
    return base._join([support.projection(key, row, q, (), en), *extra], en)


def review(question, selected, action, text, calc, committed, prior, found, old):
    if (action not in ("answer", "insufficient") or prior["action"] not in ("answer", "insufficient")
            or prior["reason"] in {"policy", "untrusted_quote"} or not selected or committed):
        return prior
    docs = base._sources(selected)
    known, gaps, _, records = base._plan(re.sub(r"(?i)\bdimming\b", "調光", question), docs)
    en = locale(question) == "en"
    q = _cue(question)
    affected = set().union(*found.values())
    if "output" in found:
        affected.add("panel")
    if "thermal" in found:
        affected.update(("cpu", "gpu"))
    if "build" in found:
        affected.update(("dimensions", "weight"))
    parts, computed = [], set()
    if (prior["calc_used"] and calc and calc.get("steps") and calc.get("sources")
            and calc.get("answer") and calc["answer"] in prior["answer"]
            and set(calc["sources"]) <= selected.keys()):
        computed = {s.removeprefix("am6h.") for s in calc["sources"]}
        parts.append(calc["answer"])
    affected.update(set().union(*old.values()))
    for key, row in records.items():
        if key in computed:
            continue
        if row["field"] in affected or key not in known:
            value = _project(key, row, q, en)
        else:
            value = excerpt(key, docs[key], q, en)
        if value:
            parts.append(value)
    idx = -2 if en else -1
    labels = [_ATTRS[k][idx] for k in found]
    labels.extend(missing._RULES[k][idx] for k in old)
    labels.extend(support.label(k, en) for k in gaps if k in support.ABSENT or k in support.OTHER)
    labels = list(dict.fromkeys(labels))
    gap = ("The retrieved AM6H specifications do not confirm " + ", ".join(labels) + "."
           if en else "已檢索的 AM6H 規格資料無法確認" + "、".join(labels) + "。")
    rest = [k for k in gaps if k not in support.ABSENT and k not in support.OTHER and k != "unlisted"]
    if rest:
        gap = base._join([gap, base._unlisted(rest, en)], en)
    body = base._join([*dict.fromkeys(parts), gap], en)
    return dict(action="insufficient", answer=body, reason="attribute_partial" if parts else "attribute_gap",
                flags=list(dict.fromkeys([*prior["flags"], *("missing:" + k for k in found)])),
                changed=(action, text) != ("insufficient", body), calc_used=bool(computed))
