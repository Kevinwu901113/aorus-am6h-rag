"""Resolve independent requested fields using the exact admitted records.

No extra search, free-form extraction from the question, or new calculation
is allowed here. Numeric operands come from records, never from a draft.
"""
import re
from . import support, review
from .generation import locale
from .validate_facts import norm, has, targets, excerpt, display_accessory
from . import missing
from . import fields, gaps


# An alias is only a request cue. It cannot add an unadmitted document.
_NOTE = {
    "performance": r"理論|效能|性能|theoretic|performance",
    "region": r"各地|地區|出貨|經銷|經銷商|零售|region|dealer|retailer",
    "apps": r"應用程式|windows功能|功能.{0,12}硬體|windowsfeatures|apps?\b|features?.{0,15}hardware|升級時|upgradetiming",
    "disclaimer": r"免責|僅供參考|實際產品|實物|修改權|責任|disclaimer|liability|actualproduct",
    "trademark": r"商標|識別標|trademark|licensing",
    "reserved": r"系統保留|reservedmemory|保留.{0,5}記憶體",
}
_OMIT = re.compile(
    r"(?i)(?:\bwithout\b|\bexcluding\b|\bomit\b|\bexcept\b|\bno\b|"
    r"(?:do\s+not|don't)\s+(?:include|list|show)|不用列|不列|不要(?:列|寫|附|放|顯示|包括)|省略|排除|去掉|別列)"
    r"\s*([^。;；,，!！?？\n]+)")
_PHYSICAL = r"厚度|機身厚|多厚|thick|height"
_PLANE = r"占地|佔地|底面|平面|長寬|長度|寬度|深度|footprint|width|depth|length"
_COMPARE = (r"差多少|相差|差額|幾倍|合計|大於|小於|總數|總功率|多少比例|換算|相減|超出|超過|至少|"
            r"排序|排列|高到低|低到高|倍數|加總|平均|不超|至少|最多幾|門檻|篩選|計算|"
            r"percent|convert|subtract|multiply|ratioof|aggregate|sumof|howmuch|exceed|"
            r"howmanymore|largerthan|atleast|atmost|totalwatt|differencein|sortby|rankby|"
            r"ascending|descending|threshold|[<>≤≥]")
_UNSAFE_INFER = (r"相容|兼容|實測|續航|支援.{0,5}快充|支援.{0,4}外接|保證支援|安裝後|哪個比較好|"
                 r"compatible|compatibility|testedwith|guaranteedtowork|willitrun|measuredspeed|"
                 r"factoryinstalled|preinstalled|eventually|replacement|recommendedforgaming")
_NARROW = r"只有|只要|只給|只列|只想|僅列|only|nothingelse|justthe"
_NUMBERED = r"幾個|幾孔|幾條|多少個|總共|數量|howmany|count|total"
_DRIVE = r"ssd|硬碟|固態|硬盘|capacity|儲存|storage|容量"
_MULTIPLE = r"[\n、,，;；/]|以及|還有|分別|同時|[和與及]|兩者|both|\band\b|\bplus\b|\balso\b"
_EXTRA = {
    "keys":r"多鍵|鍵程|背光|鍵盤|keystroke|keytravel|rollover|backlit",
    "audio":r"聲音|音訊|音效|sound|atmos|smartamp|speaker",
    "panel":r"內屏|顯示器|螢幕|面板|displaypanel|builtin(?:screen|display)|vision",
    "dimensions":r"占地|底面|機身平面|長寬高|外形|footprint",
    "color":r"外殼色|機身色|塗裝|機身配色|finish",
    "adapter":r"電源磚|變壓器|acadapter|powerbrick",
    "ram":r"記憶體插槽|ramsticks?|sodimm|systemmemory",
}
_PORT_CUES = (r"hdmi|thunderbolt|type[ac]|usb|rj45|microsd|耳機孔|耳麥孔|讀卡|"
              r"電源孔|網路孔|音源孔|dcin|jack|cardreader|dp\d|pd\d|displayport")
_UNKNOWN_EXTENSIONS = (
    (r"(?:ctia|omtp|pinout|接腳|針腳|極性|polarity|pinarrangement)", "connector pinout or polarity", "接腳定義或極性"),
    (r"電源線.{0,8}(?:重量|重)|(?:cable|cord).{0,8}(?:mass|weight)|(?:weight|heavy).{0,24}(?:cable|cord)",
     "power cord weight","電源線重量"),
    (r"電壓|电压|voltage|volts?", "voltage", "電壓"),
)


def _wanted(question, docs):
    """Resolve an attribute family first, then locate its admitted row."""
    q=norm(question)
    selected,absent=targets(question,docs)
    keys=set(selected)
    for k,rx in _EXTRA.items():
        if k in docs and has(rx,q):
            keys.add(k)
    if has(r"dolby|杜比",q):
        if has(r"影像|畫面|視覺|visual|video|vision",q) and "panel" in docs:
            keys.add("panel")
        if has(r"音|聲|audio|sound|atmos",q) and "audio" in docs:
            keys.add("audio")
    cues=[tag for tag,rx in _NOTE.items() if has(rx,q)]
    if has(r"\bapps?\b|\bapplication availability\b",question) and "apps" not in cues:
        cues.append("apps")
    if "region" in cues and "apps" in cues and not has(r"出貨|dealer|shipping|shipment",q):
        cues.remove("region")
    if cues and "notes" in docs:
        keys.add("notes")
    if "notes" in keys and not cues:
        keys.remove("notes")
    if display_accessory(q):
        keys.discard("panel")
    if has(r"hdr|色域|色彩|gamut|pantone|colorvalidation",q) and not has(_EXTRA["color"],q):
        keys.discard("color")
    if has(r"ethernet|有線|rj45|網路線|網路孔",q) and "left" in docs:
        keys.add("left")
    if has(_PORT_CUES,q):
        sides={side for side,rx in fields._SIDES.items() if has(rx,question)}
        if not sides or has(r"兩側|左右|兩邊|bothsides|eachside|eitherside",q):
            sides={"left","right"}
        keys.update(sides & docs.keys())
    if any(k.startswith("gpu.") for k in keys) and not has(
            r"系統記憶體|主記憶體|主機|系統內存|ddr[345]|sodimm|\bram\b|system memory|main memory",question):
        if has(r"顯卡|顯示卡|顯示晶片|gpu|graphics|rtx",q):
            keys.discard("ram")
            absent=[k for k in absent if k!="ram"]
    return keys,absent,cues


def _outside(question, docs, q):
    found=[(en,zh) for rx,en,zh in _UNKNOWN_EXTENSIONS if has(rx,q)]
    if not found:
        return ""
    # Missing information can be stated for these roles only when the
    # request is actually about an admitted connector or power supply.
    if not set(docs).intersection({"left","right","adapter","battery"}):
        return ""
    if has(r"電源線|powercord|powercable",q) and has("weight|mass|重量",q):
        found.append(("power cord weight","電源線重量"))
    en=locale(question)=="en"
    names=list(dict.fromkeys(t[0 if en else 1] for t in found))
    return ("The retrieved specifications do not establish "+", ".join(names)+"." if en else
            "已檢索的規格無法確認"+"、".join(names)+"。")


def _dimensions(row,q,omitted,en):
    v=row["values"]
    parts=[]
    if not has(_PLANE,omitted):
        parts.append(("Footprint " if en else "底面 ")+f'{v["first_mm"]:g} × {v["second_mm"]:g} mm')
    if not has(_PHYSICAL,omitted) and (not has(_PLANE,q) or has(_PHYSICAL,q)):
        lo,hi=v["thickness_range_mm"]
        parts.append(("thickness " if en else "厚度 ")+f"{lo:g}–{hi:g} mm")
    if parts and not omitted:
        parts.append("dimensions may vary with configuration, manufacturing and measurement method"
                     if en else "可能因配置、製程及量測方式而異")
    return ", ".join(parts)


def _single(k,source,rows,q,omitted,en):
    v=rows[k]["values"]
    if k=="dimensions":
        return _dimensions(rows[k],q,omitted,en)
    if k=="keys":
        return (f'{v["rgb_zones"]}-zone RGB backlit keyboard, {v["rollover"]} support, key travel up to {v["max_travel_mm"]} mm'
                if en else f'鍵盤 {v["rgb_zones"]} 區 RGB 背光，支援 {v["rollover"]} 多鍵同按，鍵程最高 {v["max_travel_mm"]} mm')
    if k=="net" and not has(r"無線網卡型號|networkcard|driver",q):
        opts=[(r"bluetooth|藍芽|短距離|bt版",f'Bluetooth {v["bluetooth"]}'),
              (r"wifi|無線|wireless|wlan|802",f'Wi-Fi {v["wifi_gen"]} ({v["standard"]} {v["configuration"]})'),
              (r"ethernet|有線|乙太|(?<!w)lan|rj45",f'LAN {v["lan"]}')]
        values=fields._pick(q,opts,has(fields._ALL,q))
        if values:
            return ", ".join(values)
    if k=="panel":
        items=fields._panel(q,v,en)
        if not items or items==[v["technology"]]:
            return ""
        return ("Display " if en else "螢幕 ")+", ".join(items)
    if k=="os" or k=="ssd":
        return fields._compose(q,{k:source},{k:rows[k]}).rstrip("。.")
    if k.startswith("gpu."):
        return fields._gpu(q,rows[k],en)
    if k in {"left","right"}:
        return fields._ports(q,k,rows,en)
    return excerpt(k,source,q,en)


def resolve(question, selected, action, text, calc):
    """Return a source-checked replacement, or None to preserve 1.8 output."""
    docs=review._sources(selected)
    rows=support.fields(docs)
    if not rows or rows.keys()!=docs.keys() or action not in ("answer","insufficient"):
        return None
    q=norm(question)
    en=locale(question)=="en"
    if calc:
        # A derived result has its own provenance. Never erase it with an
        # extractive lookup or try to regenerate it from a question premise.
        return None
    gap=_outside(question,docs,q)
    if gap:
        keep = [] if action=="answer" or text==review._unlisted(["missing"],en) else [text]
        if "adapter" in rows and has(r"watt|power rating|額定功率|瓦數|幾瓦",question):
            keep.append(excerpt("adapter",docs["adapter"],q,en))
        answer=review._join([*keep,gap],en)
        return "insufficient",answer,"explicit_gap"
    if has(_COMPARE+"|"+_UNSAFE_INFER,q):
        return None
    omitted=norm(" ".join(_OMIT.findall(question)))
    scope=_OMIT.sub(" ",question)
    q=norm(scope)
    keys,absent,cues=_wanted(scope,docs)
    if not keys:
        return None
    # Explicit exclusion applies only to its own field. It never supplies
    # a positive fact, nor does a port accessory ask for the built-in part.
    if omitted and has(r"重|weigh|mass",omitted):
        keys.discard("weight")
    if has("耳機|耳麥|headphone|headset|音源孔|audiojack",q) and not has("喇叭|speaker|atmos",q):
        keys.discard("audio")
    if has("網卡|乙太|有線|rj45|ethernet",q) and not has("lan|速度|速率|網速|speed|gigabit|網路規格|wifi|bluetooth",q):
        keys.discard("net")
    if "notes" in keys and "apps" in cues and not has(r"作業系統|版本|選項|版本|edition|recommend|home|pro\b",q):
        keys.discard("os")
    if not keys or any(s not in {"notes","os"} for s in absent):
        return None
    if "notes" not in keys and absent:
        return None
    # A missing field must remain unknown, even when a neighbouring field
    # on that same admitted document is well supported.
    _,unknown,_,_=review._plan(scope,docs)
    if missing._gaps(scope,docs) or gaps._detect(scope,docs) or any(s!="missing" for s in unknown):
        return None
    if any(support.unknown(q,rows[k]) for k in keys):
        return None
    if has(r"不支援|不支持|不能|無法|支援嗎|會不會|相同嗎|doesit|canit|willit|guarantee|保證",q) and not cues:
        return None
    gpu_memory=(len(keys)==1 and next(iter(keys)).startswith("gpu.") and not absent
                and has("記憶體|vram|memory|顯存",q) and "missing" in unknown)
    if action=="insufficient" and not gpu_memory and not ("notes" in keys and cues and not absent and
            has(r"效能|理論|商標|註|性能|地區|theoretic|performance|trademark|footnote|region|features|apps",q)):
        return None
    if action=="insufficient" and has(r"時間|多久|幾年|保固|warranty|price|wherecanibuy|售價|價格|shippingdate",q):
        return None
    port=bool(keys & {"left","right"})
    if port and has(_NUMBERED,q):
        return None
    cards=[k for k in keys if k.startswith("gpu.")]
    if cards and (has(r"三款|各款|每款|allvariants|eachmodel|allthree",q) and len(cards)!=3):
        return None
    if cards and (len(cards)>1 or has(r"哪款|哪一|which|match|對應|同時|符合|反查",q)):
        return None
    if has(_NARROW,q) and not omitted and len(keys)==1:
        return None
    # Focus on multi-attribute answers and omissions, not wholesale
    # replacement of every already-correct scalar answer.
    if not (len(keys)>1 or has(_MULTIPLE,scope) or omitted or "notes" in keys or gpu_memory or
            ("ssd" in keys and has(_DRIVE,q) and not has(r"region|地區|國家|country",norm(text))) or
            ("keys" in keys and has(r"鍵程|鍵盤|keytravel|rollover|backlit|rgb",q)) or
            ("net" in keys and has(r"wifi|bluetooth|無線|wireless",q))):
        return None
    body=[]
    def position(k):
        primary=fields._position(scope,k,rows[k])
        aliases=_EXTRA.get(k)
        found=re.search(aliases,scope,re.I) if aliases else None
        return min(primary,found.start() if found else len(scope)),k
    for k in sorted(keys,key=position):
        if k=="notes":
            part=fields._notes(" ".join(cues),rows[k]["values"],en)
        else:
            part=_single(k,docs[k],rows,q,omitted,en)
        if not part and k in {"left","right"} and not has(fields._SIDES[k],scope):
            continue
        if not part:
            return None
        body.append(part.replace("®","").replace("™",""))
    if not body:
        return None
    if port:
        body.append(fields._relationship(q,{k:rows[k] for k in ("left","right") if k in keys},en))
        if has(r"pd|供電|充電|charging|delivery",q):
            body.append("PD version alone does not establish wattage or compatibility" if en else
                        "PD 版本不能推定充電瓦數或實測相容性")
    joined=review._join(body,en).rstrip("。.")+("." if en else "。")
    if len(joined)>900 or norm(text).strip("。.")==norm(joined).strip("。."):
        return None
    return "answer",joined,"verified_fields"
