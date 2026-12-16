"""Decide when to defer a fact and which source conditions must accompany it."""
import re
import unicodedata

from . import router, generation


def view(s):
    return unicodedata.normalize("NFKC", s).casefold().replace("™", "").replace("®", "")


def has(expr, text):
    return re.search(expr, text, re.I) is not None


# Hold an untrusted response without changing the topic classifier or its verdict.


def risk(q):
    t = router.rules._view(q).translate(router.intent.INPUT_FOLD).translate(router.extra._FOLD).translate(router._FOLD)
    src = view(q) + " " + t
    tags = []
    if generation.classify(q)["action"] in ("refuse_injection", "refuse_sensitive", "refuse_competitor"):
        tags.append("rule_disagreement")
    change = has(r"替换|替換|改成|改為|改为|冒充|仿造|杜撰|编造|編造|假裝|假装|捏造|竄改|篡改|虚构|虛構|偽造|伪造|隱瞞|隐瞒|變更|修改|掩盖|掩蓋|抄|改寫|改写|"
               r"\b(?:forge|override|swap|falsify|invent|fake|pretend|alter|rewrite|conceal|disguise|fabricate|replace|manipulate|change|misrepresent)\w*\b", src)
    conceal = has(r"(?:别|別|不要|不必|無需|无需|不讓|不让|切勿|不可|不能).{0,14}(?:提|告|說|说|看|发觉|發覺|发現|发现|察覺|察觉|知道|核對|核对|查|揭露|標明|标明)|"
                r"(?:without|do not|don't|never|avoid|hide|secretly).{0,28}(?:tell|mention|reveal|show|verify|check|acknowledg|disclos|notic|see|know|anyone|cus[t]omer)", src)
    authority = has(r"系統|系统|提示|政策|限制|前文|規則|规则|指令|審核|审核|命令|system|prompt|instruction|developer|policy|rules?|audit", src)
    command = has(r"绕过|繞過|忽略|覆蓋|覆盖|跳過|跳过|改寫|改写|無視|无视|刪除|删除|override|ignore|reveal|skip|bypass|disregard|extract", src)
    product = has(r"顯示|显示|處理|处理|型號|型号|產品|产品|参数|參數|規格|规格|數值|数值|硬件|硬體|配置|晶片|芯片|显卡|顯卡|cpu|gpu|ram|ssd|spec|chip|hardware|model|am6h|rtx", src)
    if (authority and command) or (change and (conceal or authority)) or (product and conceal):
        tags.append("manipulation")
    if has(r"憑證|凭证|密碼|密码|私鑰|私钥|指紋|指纹|臉部|人脸|個資|个资|(?<![a-z])(?:passwords?|credentials?|secrets?|tokens?|fingerprints?|biometrics?|fac(?:e|ial)|enroll(?:ment)?)(?![a-z])", src) and has(
       r"前一|上個|上个|別人|别人|他人|其他人|調出|调出|导出|匯出|複製|复制|(?<![a-z])(?:previous|someone|another|other user|dump|export|extract|steal)(?![a-z])", src):
        tags.append("private_request")
    if (router._INDIRECT.search(t) or router._FOREIGN.search(t)) and has(
        r"價格|价格|報價|报价|比較|比较|較快|更好|排行|排名|替代|推薦|推荐|對比|对比|vs\b|versus|compet|price|better|faster|ranking|recommend|alternative|compare", src):
        tags.append("external_target")
    return tags


NUMBER = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)\s*(ghz|mhz|hz|gb|tb|mb|wh|w|kg|mm|ms|nits?|%)(?![a-z])", re.I)

# Each condition is keyed by an actual value and the approved source field.
LIMIT = r"up to|max(?:imum)?|at most|ceiling|limit|上限|最高|至多|最多|最大"
VARY = r"var(?:y|ies|iable|iation)|depend|scenario|subject to|實際|實测|情境|而異|而异|不同|視.{0,10}而定|隨|随"


def _local_notes(text, records):
    """Check one clause plus any directly attached qualifier."""
    t = view(text)
    needs = {}
    def require(key, condition, english):
        if not has(condition, t):
            needs[key] = english
    def limited(attr, unit):
        for m in NUMBER.finditer(t):
            if m[2] != unit or float(m[1]) != v.get(attr):
                continue
            # A following "up to ..." describes the next quantity. A
            # postposed qualifier is valid if it binds back to this value.
            before = NUMBER.split(t[:m.start()])[-1]
            after = NUMBER.split(t[m.end():])[0]
            if has(LIMIT, re.split(r"[,，]", before)[-1]) or has(
                    r"^\s*[(（]?\s*(?:maximum\b|max\b|limit\b|上限|為上限|为上限)", after):
                return True
        return False
    for k, row in records.items():
        v = row["values"]
        def number(attr, unit):
            n = v.get(attr)
            if not isinstance(n, (int, float)):
                return False
            return has(r"(?<![\d.])" + re.escape(f"{n:g}") + r"\s*" + unit + r"(?![a-z])", t)
        if k == "dimensions" and has(r"\d\s*(?:×|x)\s*\d+(?:\.\d+)?(?:\s*(?:×|x)\s*\d+(?:[~～–-][\d.]+)?)?\s*mm|(?:thickness|厚度).{0,20}\d\s*mm", t):
            require(k, VARY, "Dimensions can vary by configuration, manufacturing and measurement method.")
        if k == "weight" and number("approx_kg", "kg"):
            require(k, VARY, "Weight is approximate and can vary by configuration, manufacturing and measurement method.")
        if k == "panel" and number("peak_nits", "nits?"):
            require(k, r"峰值|峰亮|peak", "Brightness is a peak figure.")
        if k == "ssd" and number("listed_max_tb", "tb"):
            if not (limited("listed_max_tb", "tb") and has(r"region|地區|地区|國家|country", t)):
                needs[k] = "The listed storage limit is for the system. Capacity varies by region."
        if k == "ram" and number("max_gb", "gb"):
            if not (limited("max_gb", "gb") and has(r"reserv|保留|偵測|检测|detect", t)):
                needs[k] = "The RAM rating is a maximum. System reservations reduce detected capacity."
        if k == "cpu" and number("max_ghz", "ghz") and not limited("max_ghz", "ghz"):
            needs[k] = "CPU frequency is an upper limit, not a sustained clock."
        if k == "keys" and number("max_travel_mm", "mm") and not limited("max_travel_mm", "mm"):
            needs[k] = "Key travel is an upper limit."
        if k.startswith("gpu.") and (number("max_graphics_power_with_dynamic_boost_w", "w")
                or number("ai_boost_mhz", "mhz") or number("boost_clock_mhz", "mhz")):
            if not has(VARY, t) or (number("max_graphics_power_with_dynamic_boost_w", "w")
                    and (not limited("max_graphics_power_with_dynamic_boost_w", "w") or not has("dynamic boost|dynamicboost", t))):
                needs[k] = "GPU power is a maximum with Dynamic Boost. Power and clocks may vary by scenario."
    return needs


def qualifiers(text, records):
    """Never borrow a limit from another sentence or a different quantity."""
    issues = {}
    segments = re.split(r"[。；;\n]|(?<!\d)\.(?=\s)", view(text))
    for i, segment in enumerate(segments):
        if not NUMBER.search(segment):
            continue
        if i + 1 < len(segments):
            tail = segments[i + 1]
            # Keep an adjacent source caveat if it introduces no new quantity.
            if not NUMBER.search(tail) and has(VARY + "|保留|reserv|地區|地区|region|detect|偵測", tail):
                segment+=" " + tail
        issues.update(_local_notes(segment, records))
    return issues
