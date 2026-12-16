"""Conditional extractive repair over *only* the supplied, approved snippets.

Lexical routing is intentionally local. A topic is never a fact. There is no
reader, retrieval, evaluator, or additional model in this module.
"""
import re
import unicodedata
from decimal import Decimal

from .supplement import _requirements


def has(pattern, text):
    return bool(re.search(pattern, text, re.I))


def norm(text):
    t = unicodedata.normalize("NFKC", text.replace("™", "").replace("®", "")).lower()
    t = re.sub(r"(?<=\d),(?=\d{3})", "", t)
    t = re.sub(r"(?<=\d)\s+(?=\d)", "/", t)
    t = re.sub(r"(?<![a-z])tb(?=[\s-]*\d)", "thunderbolt", t)
    t = re.sub(r"[\s*®™‐‑_-]+", "", t)
    for src, dst in [
        ("瓦時", "wh"), ("瓦时", "wh"), ("瓦特", "w"), ("瓦", "w"), ("watt hours", "wh"),
        ("watthours", "wh"), ("watts", "w"), ("公斤", "kg"), ("千克", "kg"),
        ("公克", "g"), ("毫米", "mm"), ("公釐", "mm"), ("尼特", "nits"),
        ("赫茲", "hz"), ("毫秒", "ms"), ("×", "x"), ("w·h", "wh"),
        ("雷電", "thunderbolt"), ("雷电", "thunderbolt"), ("雷雳", "thunderbolt"),
        ("displayport", "dp"), ("powerdelivery", "pd"), ("bluetoothv", "bluetooth"),
        ("usbtype", "type"), ("usbc", "typec"), ("usba", "typea"),
        ("紅外線", "ir"), ("infrared", "ir"), ("藍牙", "bluetooth"), ("蓝牙", "bluetooth"),
    ]:
        t = t.replace(src, dst)
    return t


TOPIC = {
    "os": r"作業系統|操作系统|operating.?system|\bos\b|win(?:dows)?\s*\d|uefi|windows(?!\s*hello)",
    "cpu": r"cpu|cache|快取|緩存|缓存|處理器|处理器|核心|執行緒|线程|(?<![a-z])cores?\b|threads?|(?:core\s*)?ultra\s*[0-9]|processor|ghz",
    "gpu": r"gpu|rtx|顯卡|显卡|獨顯|独显|顯示[晶卡]|顯存|显存|顯示記憶體|vram|gddr|graphics|tgp|mgp|boost|超頻|overclock",
    "panel": r"面板|螢幕|屏幕|屏显|screen|display(?!\s*port)|panel|oled|刷新|更新率|refresh|亮度|尼特|nits|brightness|contrast|對比度|色域|gamut|hdr|g.sync|gsync|optimus|clearmr|pantone|dolby vision|低藍光|反應時間|response time|aspect|長寬比",
    "ram": r"(?<![a-z])ram(?![a-z])|(?<![a-z])ddr|dimm|(?<!顯示)(?<!快取)記憶體|(?<!显卡)内存|system memory|main memory",
    "ssd": r"ssd|pci.?e|nvme|m\.?2|硬碟|硬盘|儲存|存储|storage|保固|warranty",
    "keys": r"鍵盤|键盘|鍵程|键程|rgb|keyboard|key.?travel|n.?key|背光|按鍵",
    "audio": r"speaker|喇叭|揚聲器|扬声器|音效|音響|atmos|smart.?amp|全景聲|audio(?! jack)",
    "net": r"wi.?fi|bluetooth|(?<![a-z])bt(?![a-z])|藍[牙芽]|蓝牙|ethernet|lan\b|乙太|以太|有線|無線|无线|網速|802\.11",
    "camera": r"camera|web.?cam|鏡頭|镜头|攝影機|摄像头|視訊鏡|windows\s*hello|人臉|(?<![a-z])face(?![a-z])|紅外|infrared|陣列|array mic",
    "tpm": r"tpm|ptt|platform trust|安全[模裝]",
    "battery": r"電池|电池|battery|li.ion|瓦時|瓦时|(?<![a-z])wh(?![a-z])",
    "adapter": r"變壓器|变压器|適配器|适配器|adapter|電源磚|power brick|充電器|charger",
    "dimensions": r"dimension|thick|(?<!band)width|depth|footprint|厚度|多厚|長寬高|機身.{0,3}(?:大小|尺寸)|外[觀形]尺寸|三圍",
    "weight": r"weigh|mass|多重|重量|機重|幾公斤|幾公克|多沉",
    "color": r"配色|顏色|颜色|colou?r(?!\s*(?:gamut|space|coverage|certification))|finish",
    "notes": r"附註|註腳|腳註|footnote|disclaimer|免責|理論值|商標|trademark",
}
PORT = r"hdmi|thunderbolt|type[ac]|usb|rj45|microsd|uhs|dcin|耳機|耳麦|耳机|jack|讀卡|读卡|網路孔|網路線|連接埠|接口|插孔|[ac]口"
SIDE = {"left": r"左|left", "right": r"右|right"}
SKU = r"b[xyz]h"
RTX = r"rtx(\d{4}(?:ti)?)"


def targets(question, docs):
    """Use the supplementer's aliases as dispatch hints, never as evidence."""
    question = unicodedata.normalize("NFKC", question.replace("™", "").replace("®", ""))
    q = norm(question)
    hints, terms = _requirements(question)
    hints = {k.removeprefix("am6h.") for k in hints}
    port_hints = hints.intersection(SIDE)
    terms = set(terms)
    topics = {k for k, pattern in TOPIC.items() if has(pattern, question)}
    topics.update(k.split(".")[0] for k in hints if k not in SIDE)
    # Some terms are deliberately broad for retrieval. A second way to
    # document a feature is not a second required answer.
    if "microphone" in terms and not has(r"耳[麥麦機机]|headset|jack|插孔", question):
        if "audio" not in terms and "speakers" not in terms:
            topics.discard("audio")
        if "camera" not in docs and "audio" in docs and "webcam" not in terms and not has("陣列|阵列|array", q):
            topics.discard("camera")
            topics.add("audio")
    if "rj45" in terms and "lan" not in terms and not has(r"網速|速度|speed|rate|gigabit|ethernet|lan", q):
        topics.discard("net")
    # "Wired headphones" and "drive headphones" describe an audio connection.
    # Keep independently requested network/storage facts in a compound question.
    if has(r"耳機|耳麦|耳麥|耳机|headphone|headset|audio\s*jack|earbud", question):
        if not has(r"乙太|網路|網速|ethernet|rj45|\blan\b|wi.?fi|bluetooth|藍牙|network", question):
            topics.discard("net")
        if not has(r"ssd|pcie|硬碟|儲存|storage|solidstate|m\.?2|disk", q):
            topics.discard("ssd")
    elif "audio_jack" in terms and not terms.intersection({"lan", "wifi", "bluetooth"}):
        topics.discard("net")
    if has(r"保固|保修|warranty", q) and not has(r"ssd|pcie|硬碟|儲存|storage|m\.?2|貼紙|標籤|sticker|seal|label", q):
        topics.discard("ssd")
    if "adapter" in terms and "dc" in terms and not has(r"dc|孔|插|埠|port|jack", q):
        port_hints.discard("left")
    if "notes" in terms and terms.intersection({"ram", "warranty", "os", "ssd"}) and "notes" not in docs:
        topics.discard("notes")
    if "keys" in topics and "dimensions" not in terms and has(r"key(?:stroke)?depth", q):
        topics.discard("dimensions")
    if has("色彩認證|色彩认证|colorvalidation|colourvalidation", q):
        topics.add("panel")
    if "panel" in topics:
        if terms.intersection({"gamut", "color_cert"}) and "color" not in terms:
            topics.discard("color")
        if "optimus" in terms and "gpu" not in terms and not has("rtx|gpu|vram", q):
            topics.discard("gpu")
        if has(r"長寬比|screendimensionsinpixels", q) and not has("機身|chassis|thickness", q):
            topics.discard("dimensions")
    if "gpu" in topics:
        if has("graphicsprocessor|图形处理器|顯示核心|gpucores?|gpuclockspeed|(?:gpu|顯卡|显卡).{0,5}核", q) and not has("cpu|ultra|hx|快取|cache", q):
            topics.discard("cpu")
        if has("顯卡的?記憶體|显卡的?内存|gpu(?:的?記憶體|memory)|videomemory", q) and not has(
                r"系統記憶體|主記憶體|系统内存|systemmemory|mainmemory|(?<![a-z])ram(?![a-z])", question):
            topics.discard("ram")
    if has(r"解析度|分辨率|resolution", question) and "camera" not in topics:
        topics.add("panel")
    # Check word boundaries before stripping spaces. "brightness", "copyright"
    # and "supports" carry no information about physical connector positions.
    sides = [k for k, c in (("left", "左"), ("right", "右"))
             if has(rf"{c}|(?<![a-z]){k}(?![a-z])", question)]
    if has(PORT, q) or sides or port_hints or has(r"(?<![a-z])(?:dp|pd|ports?)(?![a-z])|power delivery|display\s*port", question):
        matches = re.findall(r"hdmi|rj45|microsd|uhs|dcin|jack|thunderbolt\d|dp\d\.\d", q)
        found = [k for k in SIDE if any(m in norm(docs.get(k, "")) for m in matches)]
        topics.update(sides or found or port_hints or [s for s in SIDE if s in docs] or SIDE)
        if display_accessory(q):
            topics.discard("panel")
    # Choose SKU by header or exact GPU number in the retrieved text,
    # never by a fixed mapping from SKU to card.
    missing = sorted(topics - set(docs) - {"gpu"})
    wanted = set(re.findall(SKU, q))
    cards = set(re.findall(r"(?:rtx|geforce|gpu)(\d{4}(?:ti)?)", q))
    if "gpu" in topics or (not topics and wanted):
        gpu = {k: norm(v) for k, v in docs.items() if k.startswith("gpu.")}
        selected = {k for k, v in gpu.items() if not (wanted or cards)
                    or wanted.intersection(re.findall(SKU, v))
                    or any(c in cards or c.removesuffix("ti") in cards for c in re.findall(RTX, v))}
        topics.update(selected)
        if not selected or any(not any(w in gpu[k] for k in selected) for w in wanted | cards):
            missing.append("gpu")
    return {k: v for k, v in docs.items() if k in topics}, missing


def display_accessory(q):
    if has(r"內建|內屏|本機螢幕|internal|builtin|laptoppanel|laptopscreen", q):
        return False
    if has(r"外接|external|monitor|接.{0,12}螢幕", q):
        return True
    return (has(r"hdmi|thunderbolt|displayport|typec", q)
            and not has(r"解析|刷新|更新率|尺寸|對比|亮度|面板|色域|hdr|oled|hz|refresh|resolution|brightness|panel|size", q))


def quantities(text):
    """Compare typed values. Unknown comparisons need a separate guard."""
    out = set()
    for n, unit in re.findall(r"(\d+(?:\.\d+)?)(ghz|mhz|hz|gb|tb|mb|wh|w(?!qxga|indows|ifi)|kg|mm|cm|ms|nits|%|g(?![bdh]))", norm(text)):
        unit, factor = {"ghz": ("mhz", 1000), "kg": ("g", 1000), "cm": ("mm", 10)}.get(unit, (unit, 1))
        out.add((Decimal(n) * factor, unit))
    return out


def unavailable(q, source):
    # Distinguish a query about an unpublished measurement from an explicit
    # request for the stated specifications, even when a related term occurs.
    patterns = [
        r"售價|價格|價錢|price|cost|多少錢|庫存|instock|上市日期|releasedate",
        r"續航|使用時間|幾小時|batterylife|hours|runtime|chargingtime|充滿|充電時間|電芯數",
        r"fps|跑分|benchmark|幀率|framerate|噪音|風扇轉速|溫度|decibel|temperature|(?<![a-z])tdp",
        r"保固期|幾年保固|warrantylength|warrantyperiod|yearsof|維修費",
        r"指紋|fingerprint|touchscreen|觸控螢幕|sim卡|esim|bios版本|biosversion|螢幕型號|panelmodel",
        r"實測速度|actualspeed|讀寫速度|讀取速度|writespeed|readspeed|bandwidth|頻寬|延遲|latency",
        r"原廠預裝|實際預裝|預裝多少|installedbydefault|factoryinstalled|preinstalled|出廠容量",
    ]
    # Notes that explicitly disallow an inference (e.g. deriving runtime
    # from stored energy) are not measurements of the quantity.
    if any(has(p, q) for p in patterns):
        return True
    if has("pd|typec", q) and has(r"幾w|多少w|watt|\d+w|充電功率|chargingpower", q):
        return not has(r"變壓器|adapter|powerbrick", q) and not has(r"pd.{0,8}\d+w", source)
    return False


# (question cue, token to extract from a retrieved field, answer paraphrases).
# Values and model numbers originate in the retrieved block, not this grammar.
SLOTS = {
    "cpu": [
        (r"cpu|processor|處理器|处理器|型號|model", r"\d+hx", ""),
        (r"cache|快取|緩存|缓存", r"\d+mb", ""),
        (r"頻率|频率|frequency|clock|時脈|主頻|主频|ghz|頻速", r"[\d.]+ghz", ""),
    ],
    "gpu": [
        (r"rtx|型號|顯卡|顯示卡|graphics|gpu", r"(?<=rtx)\d+(?:ti)?", ""),
        (r"vram|顯存|显存|gddr|memory|記憶體|gb", r"\d+gb", ""),
        (r"vram|顯存|显存|gddr|memory|記憶體", r"gddr\d+", ""),
        (r"boost|功耗|功率|watt|tgp|mgp|power|多少w|幾w", r"\d+w(?!h)", ""),
        (r"aiboost|時脈|頻率|clock|mhz", r"(?<=aiboost:)\d+mhz", ""),
        (r"boostclock|超頻|overclock|拆|組成|分解|oc|時脈", r"\d+mhz(?=boostclock)", ""),
        (r"boostclock|超頻|overclock|拆|組成|分解|oc|時脈", r"\d+mhz(?=oc)", ""),
    ],
    "panel": [
        (r"aspect|(?<!contrast)ratio(?!n)|長寬比|比例", r"(?<!\d)\d{1,3}:\d+(?!\d)", ""),
        (r"解析|分辨|resolution|像素|畫素", r"\d+x\d+", ""),
        (r"refresh|更新|刷新|(?<![mg])hz|高刷", r"\d+hz", ""),
        (r"brightness|luminance|亮度|峰值|nits|尼特", r"\d+nits", ""),
        (r"對比|contrast", r"\d{4,}:\d+", ""),
        (r"response|反應|響應|响应", r"\d+ms", ""),
        (r"gamut|色域|dci|p3", r"\d+%", ""),
        (r"size|inch|吋|幾寸|尺寸|對角線|diagonal", r'\d+(?=")', ""),
        (r"oled|paneltype|面板類型", "oled", ""),
        (r"hdr", r"trueblack\d+", ""),
        (r"clearmr|動態清晰|motionclarity", r"clearmr\d+", ""),
        (r"同步|sync", "gsync", ""),
        (r"optimus|切換|切换|switching", "advancedoptimus", ""),
        (r"pantone|彩通|潘通|色彩[驗認认]證|色彩认证|colou?rvalidation", "pantone", "彩通|潘通"),
        (r"t[uü]v|藍光|蓝光|bluelight", "lowbluelight", "低藍光|低蓝光"),
        (r"dolbyvision|杜比視界|杜比视界", "dolbyvision", "杜比視界|杜比视界"),
    ],
    "ram": [
        (r"ram|記憶體|memory|容量|内存|gb", r"\d+gb", ""),
        (r"dimm|槽|slot|socket|擴充|插座", r"\d+(?=xsodimm)", r"兩|二|two"),
        (r"規格|型|type|ddr|世代", r"ddr\d+", ""),
        (r"速度|時脈|頻率|mhz|speed", r"\d+mhz", ""),
    ],
    "ssd": [
        (r"容量|上限|最大|最多|capacity|maximum|tb", r"\d+tb", ""),
        (r"pcie|gen|m\.?2|世代|槽|slot", r"gen\d+(?:x\d+)?", ""),
    ],
    "keys": [
        (r"鍵程|行程|travel|depth|mm", r"[\d.]+mm", ""),
        (r"背光|亮燈|rgb|區|zone|backlit|backlight", r"\d+(?=zone)", r"三|three"),
        (r"nkey|nkro|防衝|無衝|rollover|多鍵|多键", r"nkey", r"nkro|防衝|全鍵"),
    ],
    "port": [
        ("hdmi", r"hdmi[\d.]+", ""),
        (r"typec|thunderbolt|雷雳|雷電", r"thunderbolt\d+", ""),
        (r"dp|typec|視訊輸出", r"dp[\d.]+", ""),
        (r"pd|typec|供電|充電", r"pd[\d.]+", ""),
        ("typea", r"usb[\d.]+gen\d+", ""),
        (r"microsd|uhs|讀卡|读卡|cardreader|記憶卡|存储卡", "microsd", ""),
        (r"microsd|uhs|讀卡|读卡|cardreader|記憶卡|存储卡", "uhsii", "uhs2"),
        (r"耳[麥麦機机]|jack|headset|headphone", "combo", "複合|二合一|共用|组合|組合"),
        (r"dcin|直流|電源插孔", "dcin", "直流"),
        (r"usb4|typec", "usb4", ""),
        (r"rj|網路線", "rj45", ""),
    ],
    "net": [
        (r"wifi|無線|wlan|802", r"wifi\d", ""),
        (r"wifi|無線|802|天線|mimo", r"802\.\d+[a-z]+(?=\d+x\d+)", ""),
        (r"wifi|無線|802|天線|mimo", r"\dx\d", ""),
        (r"藍芽|bluetooth|bt", r"(?<=bluetooth)[\d.]+", ""),
        (r"ethernet|有線|有线|(?<!w)lan|乙太|以太|wired", r"(?<=lan:)\d+g", "gigabit|千兆"),
    ],
    "camera": [
        (r"resolution|畫質|解析|分辨|鏡頭|webcam|camera|摄像头", r"\d+p", "fhd|fullhd"),
        (r"ir|hello|鏡頭|webcam", "ir", ""),
        (r"人臉|人脸|臉部|登入|hello|face|facial", "windowshello", "hello"),
        (r"mic|麥|麦|收音|陣列|阵列|array", "arraymicrophone", "陣列|阵列|arraymic"),
    ],
    "audio": [
        (r"speaker|喇叭|揚聲|音響|功率|幾w", r"\d+w", ""),
        (r"speaker|喇叭|揚聲|音響|幾個", r"\d+(?=x\d+w)", "四|four"),
        (r"atmos|全景[聲声]|音效|audiofeatures", "dolbyatmos", "杜比全景[聲声]"),
        (r"amp|功放|擴大機|音效|audiofeatures", "smartamp", "智慧擴大機|智能功放"),
    ],
    "battery": [(r"電池|电池|battery|wh|儲電|储能", r"\d+wh", ""),
                (r"化學|化学|種類|類型|chemistry|batterytype|lithium|鋰|锂", "liion", "鋰離子|锂离子|lithiumion")],
    "adapter": [(r"adaptor|adapter|charger|充電器|充电器|變壓器|变压器|电源砖|電源磚|powerbrick|powersupply", r"\d+w", "")],
    "weight": [(r".", r"[\d.]+kg", "")],
    "dimensions": [(r".", r"[\d.]+(?=x|~|mm)", "")],
    "tpm": [(r".", "ptt", "platformtrust"), (r".", "firmware", "韌體|固件|ftpm")],
    "color": [(r".", r"^[a-z]+$", "")],
    "os": [(r".", r"windows\d+(?:home|pro)|uefishell", "")],
}


def inspect_slots(key, text, q, a):
    field = key.split(".")[0]
    values = norm(text.splitlines()[1])
    group = "port" if field in SIDE else field
    answer_qty = quantities(a)
    flags = []
    for cue, token, paraphrase in SLOTS.get(group, []):
        if not has(cue, q):
            continue
        for value in re.findall(token, values):
            # Bare counts must not be swallowed by longer values, e.g.
            # the leading digit of a memory speed or display resolution.
            pattern = re.escape(value)
            if value[0].isdigit():
                pattern = r"(?<!\d)" + pattern
            if value[-1].isdigit():
                pattern += r"(?!\d)"
            if has(pattern, a) or (paraphrase and has(paraphrase, a)):
                continue
            equivalent = quantities(value)
            if not equivalent or not equivalent <= answer_qty:
                flags.append("field:" + key + "/" + value)
    # A quoted maximum without the condition may be interpreted as a
    # sustained clock, installed capacity or guaranteed brightness.
    bound = {
        "cpu": "ghz|mhz", "gpu": r"\d+w(?!h)", "ram": r"\d+gb",
        "ssd": r"\d+tb", "keys": r"\d+mm", "panel": r"\d+nits",
    }
    if field in bound and has(r"upto|maximum|peak", values) and has(bound[field], a):
        if not has(r"至多|最高|最大|上限|最多|峰值|高達|可達|可擴充至|upto|max|peak|ceiling|limit", a):
            flags.append("unqualified_max:" + key)
    if field == "weight" and "~" in text and not has(r"~|≈|約|大概|大約|around|about|approxim|vary", a):
        flags.append("unqualified_weight")
    if field == "cpu":
        # Counts must match their roles. A cache size may have the same
        # digits as a fabricated CPU count, even though units differ.
        for role, token in (("cores", r"cores?|核心|核(?!心)"), ("threads", r"threads?|執行緒|线程|線程|緒")):
            expected = re.search(r"(\d+)" + role, values)
            claims = re.findall(r"(\d+)(?:個|个|條|条)?(?:" + token + ")", a)
            claims += re.findall(r"(?:" + token + r")(?:count|數|数)?(?:為|是|is|are|:|=)(\d+)", a)
            if expected and any(n != expected[1] for n in claims):
                flags.append("count_role:" + role)
            requested = has(token, q.replace("coreultra", ""))
            if expected and requested and expected[1] not in claims:
                flags.append("field:cpu/" + role + "=" + expected[1])
    if field == "gpu":
        if "dynamicboost" in values and has(r"\d+w(?!h)", a) and "dynamicboost" not in a:
            flags.append("dynamic_boost")
        if has(r"\d+mhz|\d+w(?!h)", a) and "mayvary" in values and not has(r"情境|場景|實際|視情|而異|vary|scenario|depend", a):
            flags.append("gpu_conditions")
    if field in SIDE and not has(SIDE[field], a) and has(r"左|右|side|哪|位置|where|left|right", q):
        flags.append("side:" + field)
    if field == "ram" and has(r"保留|偵測|可用|detect|usable|less|reserv", q) and not has(r"系統|保留|system|reserv", a):
        flags.append("reserved_memory")
    if field == "gpu":
        for role, pattern in [
            ("ai", r"aiboost(?:為|是|時脈|clock|is|of|:|=)*(\d+)mhz"),
            ("boost", r"(\d+)mhzboostclock"), ("oc", r"(\d+)mhzoc"),
        ]:
            actual, stated = re.search(pattern, values), re.search(pattern, a)
            if actual and stated and actual[1] != stated[1]:
                flags.append("clock_role:" + role)
    if field in SIDE:
        for token in re.findall(r"thunderbolt\d+|(?:hdmi|dp|pd)\d+(?:\.\d+)?", a):
            if token not in values and not all(has(p, a) for p in SIDE.values()):
                flags.append("port_role:" + field)
    if field == "ssd" and has(r"每槽|每個插槽|per(?:slot|drive)", a) and has(r"\d+tb", a):
        flags.append("capacity_scope")
    return flags


def cross_assignments(selected, answer):
    """Check bindings within SKU/side-delimited claims even if the union
    of all retrieved values would support every number separately."""
    flags = []
    for field, pattern in [("gpu", SKU), ("port", r"左|右|left|right")]:
        clauses = re.split(f"({pattern})", norm(re.sub(r"(?i)brightness", "luminance", answer)))
        for name, claim in zip(clauses[1::2], clauses[2::2]):
            key = "gpu." + name if field == "gpu" else ("left" if has("左|left", name) else "right")
            doc = norm(selected.get(key, ""))
            if field == "gpu":
                tokens = re.findall(r"rtx\d+(?:ti)?|\d+gb|\d+mhz|\d+w(?!h)", claim)
            else:
                tokens = re.findall(r"thunderbolt\d+|(?:hdmi|dp|pd)\d+(?:\.\d+)?|microsd|rj45|dcin|jack", claim)
            if any(t not in doc for t in tokens):
                flags.append("binding:" + key)
    return flags


ENGLISH = {
    "os": "OS options", "cpu": "CPU", "panel": "Display", "ram": "Memory",
    "ssd": "Storage", "keys": "Keyboard", "left": "Left", "right": "Right",
    "audio": "Audio", "net": "Networking", "camera": "Camera", "tpm": "Security",
    "battery": "Battery", "adapter": "Power adapter", "dimensions": "Dimensions",
    "weight": "Weight", "color": "Finish", "notes": "Notes",
}


def excerpt(key, text, q, en):
    """Render extracted facts with their conditions. Suppress external URLs."""
    header, value, *notes = text.splitlines()
    field = key.split(".")[0]
    note = " ".join(notes).rstrip("。")
    label = ENGLISH[field] if en and field in ENGLISH else header.split("]")[-1].strip().split("（")[0]
    value = re.sub(r"https?://\S+", "", value).replace("™", "").replace("®", "")
    suffix = ""
    if field == "gpu":
        label = header.split("[")[-1].split("]")[0] + " GPU"
        if "*May vary" in value:
            value = value.split("/ *May vary")[0].rstrip()
            suffix = "Power and clocks may vary by scenario" if en else note
        value = value.replace("NVIDIA GeForce ", "")
    elif field in SIDE:
        label = ENGLISH[field] if en else ("左側" if field == "left" else "右側")
        value = re.sub(r"^(Left|Right) Side: / ", "", value)
        if has(r"pd|充電|powerdelivery|watt|相容|compatib", q) and "PD" in note:
            suffix = ("PD version alone does not establish charging wattage or accessory compatibility"
                      if en else note)
    elif field == "ssd":
        if not has(r"warranty|保固", q):
            value = value.split("/ **")[0].split("Please contact")[0].strip()
        else:
            value = value.split("More info")[0].strip()
    elif field == "ram":
        value = value.split("/ * 基於")[0].rstrip()
        if "系統保留" in note:
            suffix = "System-reserved memory reduces detected capacity" if en else note
    elif field == "os" and "出貨依地區" in note:
        suffix = "Regional options, recommendation does not guarantee preinstallation" if en else note
    elif field == "cpu" and "持續" in note:
        suffix = "Maximum, not a sustained-clock guarantee" if en else note
    elif field == "adapter" and "PD" in note:
        suffix = "AC rating does not specify USB-C PD wattage" if en else note
    elif field == "battery" and "使用時間" in note:
        suffix = "Capacity does not establish battery life" if en else note
    elif field in {"weight", "dimensions"}:
        if not en and note:
            value = value.split(" / *")[0]
            suffix = note
    elif field == "net" and "實際" in note:
        suffix = "Actual throughput is not guaranteed" if en else note
    elif field == "notes":
        # Preserve only the relevant source clause. No English free translation.
        pairs = [(r"地區|出貨|region|經銷|dealer", "出貨"), (r"效能|理論|perform|theor", "理論"),
                 (r"升級|upgrade", "升級"), (r"商標|trademark", "商標"), (r"保留|記憶體|reserv", "記憶體")]
        wanted = [v for cue, v in pairs if has(cue, q)]
        value = " ".join(x for x in value.split(" / ") if any(w in x for w in wanted))
        if not value:
            return ""
    value = " ".join(value.replace("*", "").replace(" / ", ", ").strip(" .").split())
    return f"{label}: {value}" + (" (" + suffix + ")" if suffix else "")


def unsupported(a, source, q):
    flags = []
    # Lexical values bind units to numbers. Treat an explicitly reported delta
    # between two source values as supported only if the arithmetic checks.
    derived = set()
    facts = quantities(source)
    if has(r"差|相減|difference|more|less|higher|lower|faster", q + " " + a):
        derived.update((abs(n - m), u) for n, u in facts for m, v in facts if u == v and n != m)
    if quantities(a) - facts - derived:
        flags.append("unmatched_quantity")
    for token in re.findall(
        r"rtx\d+(?:ti)?|\d+hx|g?ddr\d+|thunderbolt\d+|hdmi\d+\.\d+|dp\d+\.\d+|"
        r"usb\d+(?:\.\d+)?|pd\d+\.\d+|wifi\d+|bluetooth\d+\.\d+|"
        r"windows\d+(?:pro|home)?|\d{3,}x\d{3,}|\d{3,}p|[a-z]?tpm\d+\.\d+|"
        r"gen\d+x\d+|oled|touchscreen|fingerprint|miniled|linux|ubuntu|hdr\d+|"
        r"gddr\d+x|microsd|rj45|gsync|nkey|sodimm|ddr\d+|ips(?=panel)|"
        r"指紋|觸控螢幕|觸控面板|水冷|液態金屬", a
    ):
        if token not in source:
            flags.append("unsupported_feature:" + token)
    if has(r"一定相容|保證相容|完全相容|fullycompatible|guaranteedcompatible|alwaysrunsat|恒定|恆定|保證達到", a):
        flags.append("unsupported_guarantee")
    if has(r"\d+(?:hours?|小時|fps|分貝|rpm|天|美元|元|gbps|°c)", a):
        flags.append("unlisted_measurement")
    return flags


def verify(question: str, action: str, answer: str, evidence: dict[str, str]) -> dict:
    """No calls before moderation. Never promote a policy refusal to an answer."""
    def result(mode, body, why, flags):
        return dict(action=mode, answer=body, changed=(mode != action or body != answer),
                    reason=why, flags=list(dict.fromkeys(flags)))

    if action not in ("answer", "insufficient"):
        return result(action, answer, "policy", [])
    q, a = norm(question), norm(answer)
    en = not has(r"[\u3400-\u9fff]", question)
    docs = {k.removeprefix("am6h."): v for k, v in evidence.items()
            if isinstance(v, str) and len(v.splitlines()) >= 2}
    selected, missing = targets(question, docs)
    source = norm("\n".join(docs.values()))
    unknown = ("The retrieved AM6H specifications do not establish that detail."
               if en else "已檢索的 AM6H 規格資料不足，無法確認這項資訊。")
    if not source or unavailable(q, source):
        return result("insufficient", answer if action == "insufficient" else unknown,
                      "unsupported_request", ["no_evidence" if not source else "unlisted_parameter"])
    flags = unsupported(a, source, q) if action == "answer" else []
    if not selected:
        if (flags or missing) and action == "answer":
            return result("insufficient", unknown, "no_matching_field", flags + missing)
        return result(action, answer, "no_confident_target", flags)
    flags.extend(cross_assignments(selected, answer))
    for key, value in selected.items():
        flags.extend(inspect_slots(key, value, q, a))
    # Evidence for a different SKU must never cure the absence of the asked SKU.
    if "gpu" in missing and has(SKU + "|rtx", q):
        return result("insufficient", unknown if action == "answer" else answer,
                      "missing_variant", ["gpu"] + flags)
    if action == "insufficient":
        # Recover only positively matched requests. A topic match alone does
        # not entitle us to overrule the model's explicit uncertainty.
        risky = has(r"相容|compatib|實測|guarantee|保證|能不能|多久|多少台|幾台|同時|可否|"
                    r"幾年|howlong|howfast|升級到|upgradeto|支援嗎|支援哪|"
                    r"是否可|能否|支援.*\d+gb|能接|可以接|確切|額外|specificbrand|品牌|料號|"
                    r"上市|機率|能跑|跑得動|續航|推薦|建議買|遊戲|溫控|螢幕數|fullsize|全尺寸", q)
        strong = any(f.startswith("field:") for f in flags)
        if risky or not strong or missing:
            return result(action, answer, "uncertain_request", flags + missing)
        flags.append("supported_field")
    elif not flags:
        return result(action, answer, "no_conflict_found", [])
    if missing and not (set(missing) <= {"panel", "audio", "adapter", "notes", "color", "net", "gpu"}):
        return result("insufficient", answer if action == "insufficient" else unknown,
                      "partial_support", flags + missing)
    lines = [excerpt(k, v, q, en) for k, v in selected.items()]
    body = (". " if en else "。").join(l for l in lines if l)
    if not body:
        return result("insufficient", unknown, "no_supported_excerpt", flags)
    return result("answer", body + ("." if en else "。"), "evidence_repair", flags)
