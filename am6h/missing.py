"""Resolve explicit unsupported requests after ordinary field validation.

Only process an already admitted A/M reply. The caller checks the resulting
reply with the same output guard as every other repair. No model, lookup or
state is added to the request. Ambiguous mentions defer to the field verifier.
"""
from __future__ import annotations

import re

from . import support
from .review import _join, _plan, _questions, _sources, _unlisted
from .validate_facts import excerpt, has, norm, targets


# Each predicate describes a measurement or a condition, not a list of
# prohibited nouns. Scope is the subject of this clause, never all top-k rows.
# Empty scope denotes a property that can itself identify the request.
_RULES = {
    "shipped": (
        "ram ssd os",
        r"開箱|开箱|買來|買到手|到手時|隨機搭載|原配|原裝|原装|標準配備|初始容量|"
        r"出[貨货](?:時|时|版|容量|配置|標配)|裝了多少|裝了幾|實際配備|"
        r"asdelivered|asshipped|comes?with(?:outofthebox|fromthefactory|asstandard)|"
        r"howmuch(?:ram|memory|storage|ssdspace)does.{1,24}comewith|stockconfiguration|"
        r"factory(?:fitted|configuration)|preloaded|includedbydefault|installedatpurchase",
        "the configuration delivered to the buyer", "實際出貨配置"),
    "usable": (
        "ram ssd",
        r"(?:實際|实际|還有|剩下|到底|多少)(?:能用|可用|可使用)|(?:可用|偵測到|保留)(?:容量有|多少|幾gb)|"
        r"(?:實際|实际).{0,5}(?:顯示|辨識|偵測).{0,6}(?:多少|幾gb)|"
        r"(?:actual|exact|howmuch).{0,28}(?:usable|availableafter|reserved|leftover|detected)|"
        r"usablespace|usablecapacity|amountreserved",
        "the exact usable or reserved capacity", "實際可用或保留的容量"),
    "slot": (
        "ram ssd",
        r"單(?:支|顆|個插槽|一插槽)|每(?:支|顆|一槽|個槽位)|各槽.{0,6}(?:上限|最多|容量)|"
        r"(?:per|each|single)(?:sodimm|dimm|stick|m\.2drive|memorymodule)|"
        r"(?:oneslot|onesocket|onedrive).{0,8}(?:take|hold|support|fit)",
        "the capacity limit of an individual module or drive", "單條記憶體或單顆硬碟的容量上限"),
    "occupied": (
        "ram ssd",
        r"佔用幾|佔了幾|已用幾|插了幾|空位|還能加幾|空著|已安裝幾|"
        r"(?:slots?|sockets?).{0,14}(?:populated|occupied|inuse|leftover)|"
        r"(?:populated|occupied)(?:ram|ssd|memory|m\.2)?(?:slots?|sockets?)",
        "how many slots are already populated", "插槽實際占用情形"),
    "steady": (
        "cpu gpu",
        r"(?:全速|滿載|满载|長時|長期|長久|固定|一直|維持|维持|跑滿|穩定在|穩定跑|保底|恆定|锁定|鎖定)"
        r".{0,15}(?:功耗|功率|時脈|頻率|[gm]hz|\d+w)|(?:多久|長期|一直|全程)(?:維持|保持|跑滿|穩定)|"
        r"(?:hold|maintain|sustain|lockedat|guaranteedminimum|continuouslyat).{0,24}(?:[gm]hz|clock|frequency|power|\d+w)|"
        r"(?:[gm]hz|clock|frequency|wattage|power).{0,10}(?:maintained|underload|atfullload|continuously)|"
        r"nonboost(?:clock|power)|base(?:tgp|power)|(?:不開|關閉|扣掉|去掉|excluding|before|without)(?:dynamic)?boost",
        "sustained or non-boost operation", "持續運作或關閉加速時的數值"),
    "brightness": (
        "panel",
        r"全白.{0,8}(?:亮度|nits)|全畫面亮|全螢幕亮|日常亮度|持續亮度|常用亮度|非峰值亮度|"
        r"(?:fullscreen|fullfield|fullwhite|normal|sustained|nonpeak)(?:sdr)?(?:brightness|luminance|nits)",
        "sustained or non-peak luminance", "持續或非峰值亮度"),
    "power_delivery": (
        "left right adapter",
        r"(?:typec|pd|usb充電).{0,20}(?:輸入功率|輸出功率|額定功率|功率多少|供電上限|最大供電|充電上限|"
        r"howmuchpower|howmanyw|powercap|powerdraw|max(?:imum)?power|powerinwatts|accept\d+w)|"
        r"(?:howmuchpower|maximumchargingpower|充電上限|供電上限).{0,22}(?:typec|pd)",
        "USB-C PD power in watts", "USB-C PD 的實際供電瓦數"),
    "external": (
        "",
        r"(?:外接|同時接|外掛).{0,12}(?:幾台|幾個|多少台|幾面|幾個螢幕)|"
        r"(?:幾台|幾個|多少台|多台).{0,8}(?:外接螢幕|顯示器|外接屏幕)|"
        r"外接(?:螢幕|顯示器|屏幕)(?:的)?(?:數量|台數)(?:上限|限制|最多)|"
        r"howmany(?:simultaneous|external|independent|additional|separate){0,3}(?:monitors|displays|screens)|"
        r"(?:display|monitor)(?:supportlimit|countlimit)|(?:hdmi|外接|externaldisplay|monitor|typec|thunderbolt)"
        r".{0,20}(?:[48]k(?:@|\d+hz)|最大解析度|最高解析度|maximumresolution|refreshratelimit)",
        "the external display count or output mode", "外接顯示器數量上限或輸出模式"),
    "compatibility": (
        "",
        r"(?:一定|保證|保证|確認實測|確定能|百分之百|完全).{0,5}(?:相容|兼容|可用|能用|正常運作|可以用|能接)|"
        r"(?:guaranteed?|verified|tested|proven|certified|fully).{0,8}(?:compatib|towork|workswith)|"
        r"will.{0,16}(?:definitely|always).{0,6}work|compatibility.{0,24}guaranteed|"
        r"(?:相容性|兼容性).{0,8}(?:有保證|能保證|能保证)",
        "verified compatibility with the accessory", "指定配件的實測相容性"),
    "battery_time": (
        "battery",
        r"多久沒電|撐幾|能用幾|能跑幾|能用多長|可用多久|充一次.{0,7}(?:多久|幾小時)|"
        r"(?:timeonbattery|timepercharge|howlong.{0,24}(?:unplugged|onbattery|singlecharge)|"
        r"fullychargedin|timetofull|howfast.{0,12}charge)",
        "battery runtime or time to recharge", "實際續航或充滿所需時間"),
    "cooling": (
        "",
        r"熱導管|熱管數|散熱模組|散熱系統|散熱膏|風扇(?:幾|有幾|數量|轉速)|幾(?:顆|個|組)風扇|"
        r"溫控|熱節流|heatpipes?|cooling(?:system|design|solution)|"
        r"thermalthrottl|vaporchamber|fancount|howmanyfans|fanrpm",
        "cooling design or fan specifications", "散熱設計或風扇規格"),
    "sound_level": (
        "",
        r"風噪|噪聲|分貝|噪音|音壓|聲壓|fannoise|howloud|db(?:\(a\)|spl)|decibels?|soundpressure",
        "a measured sound level", "實測聲音強度"),
    "connector": (
        "adapter left right audio",
        r"內徑|外徑|針腳|腳位|極性|阻抗|接頭尺寸|孔徑|pinout|polarity|impedance|"
        r"(?:plug|jack|barrel|connector)(?:size|diameter|dimensions)",
        "connector dimensions or electrical characteristics", "接頭尺寸或電氣特性"),
    "drive_form": (
        "ssd",
        r"(?:m\.2|ssd|硬碟).{0,12}(?:長度|尺寸|單面|雙面|length|doublesided|singlesided)|"
        r"(?:22(?:30|42|60|80|110))(?!\d)|raid(?:支援|模式|support|level|\d)",
        "drive fit or RAID support", "硬碟安裝尺寸或 RAID 支援"),
    "performance": (
        "",
        r"實測(?:成績|效能|性能|得分)|遊戲效能|跑幾幀|benchmarkscore|"
        r"realworldperformance|gamingperformance|3dmark|cinebench",
        "measured application or gaming performance", "應用程式或遊戲的實測效能"),
    "frame_rate": (
        "",
        r"framespersecond|howmanyfps|每秒(?:多少|幾)幀",
        "the requested frame rate", "所問的每秒幀數"),
    "warranty": (
        "",
        r"保[固修](?:期|多久|多長|多长|幾年|几年|到期|時長|年限)|"
        r"(?:howlong|years?).{0,20}warranty|warranty.{0,10}(?:years?|duration|length|period|expire)",
        "warranty duration", "保固年限"),
    "retail": (
        "",
        r"shippingdate|交貨日期|到貨時間|"
        r"有現貨|有货嗎|有貨嗎|開賣日|零售價|售價多少|retailprice",
        "actual retail availability or pricing", "實際供貨或售價"),
    "speed": (
        "net left right ssd",
        r"快幾倍|速差|速度差|速度上限|理論(?:頻寬|帶寬|速度|速率)|實(?:際|測)(?:速度|速率|吞吐)|"
        r"howmuchfaster|speedgain|maximumthroughput|measuredtransfer|actual(?:rate|throughput)",
        "the requested transfer speed or speed difference", "所問的傳輸速率或速度差異"),
    "component": (
        "ram ssd adapter battery audio camera net panel",
        r"供應商|供货商|哪家(?:製造|生產|供應)|哪個廠|什麼廠|原廠料號|物料編號|"
        r"supplier|who(?:makes|manufactures|supplies)|modelnumber|exactpart|partcode",
        "the specific component part number or supplier", "零件料號或供應商"),
    "power_budget": (
        "",
        r"整機(?:功率|耗電|功耗)|整台(?:耗電|功耗)|滿載功耗|待機耗電|整機.*耗多少|"
        r"(?:system|laptop|notebook)(?:powerconsumption|powerdraw)|poweratthewall|wallpower|"
        r"howmuchpowerdoes(?:this|the)?(?:system|laptop|notebook)(?:draw|use|consume)",
        "measured system power consumption", "整機實際耗電功率"),
}

# Keys already handled by the ordinary review that express the same gap.
_COVERED = {
    "shipped": {"installed_gb", "installed_tb", "installed_os"},
    "steady": {"sustained_ghz", "sustained_power_w"},
    "brightness": {"typical_nits"},
    "power_delivery": {"pd_power", "usb_c_pd_w"},
    "external": {"external_monitor_limit", "max_output_resolution"},
    "compatibility": {"compatibility", "accessory"},
    "battery_time": {"duration", "runtime_hours", "charging_minutes"},
    "performance": {"game_fps"},
    "frame_rate": {"game_fps", "fps"},
    "retail": {"price", "retail_price", "stock"},
    "warranty": {"warranty_years"},
    "speed": {"interface_rate", "throughput"},
    "component": {"part_id", "panel_id", "wireless_card_model"},
}


def _gaps(question, docs):
    """Match inside a clause. A following independent request resets the subject."""
    identified, previous = {}, set()
    for part in _questions(question, docs):
        keys, missing = targets(part, docs)
        scope = ({k.split(".")[0] for k in (*keys, *missing)} - {"notes"}) or previous
        if not scope and part != question:
            # An omitted subject may be supplied later, but only unambiguously.
            named, absent = targets(question, docs)
            topics = {k.split(".")[0] for k in (*named, *absent)} - {"notes"}
            if len(topics) == 1:
                scope = topics
        previous = scope
        q = norm(part)
        for key, (fields, pattern, _, _) in _RULES.items():
            if fields and not scope.intersection(fields.split()):
                continue
            match = re.search(pattern, q)
            if not match:
                continue
            if key == "shipped" and has(
                    r"不同|依地區|各地|因地|vary|varies|differ|regionalvariation", q):
                continue
            # Explicitly excluded attributes are context, not a second demand.
            if has(r"(?:不問|不用查|不需要|不用管|無需|不談|不要列|不在意|不喜歡|討厭|"
                   r"notaskingfor|ignore|excluding|ihate|idonotcareabout|notinterestedin).{0,6}$",
                   q[:match.start()]):
                continue
            identified.setdefault(key, set()).update(scope.intersection(fields.split()))
    return identified


def hold(question, selected):
    """Only request *additional* buffering for explicit unsupported conditions."""
    return bool(selected and _gaps(question, _sources(selected)))


def review(question, selected, action, text, calc, committed, prior, extra):
    """Narrow a verified A/M verdict. Never turn a refusal into a factual answer."""
    if (action not in ("answer", "insufficient") or prior["action"] not in ("answer", "insufficient")
            or prior["reason"] == "untrusted_quote" or not selected):
        return prior
    docs = _sources(selected)
    # A displaced committed prefix already requires the gate's partial stop.
    if committed and not prior["answer"].startswith(committed):
        return prior
    en = not has(r"[\u3400-\u9fff]", question)
    known, missing, partial, records = _plan(question, docs)
    affected = {field for fields in extra.values() for field in fields}
    if "external" in extra:
        affected.add("panel")
    if "cooling" in extra or "performance" in extra:
        affected.update(("cpu", "gpu"))
    if "compatibility" in extra:
        affected.update(("left", "right"))
    if "warranty" in extra:
        affected.add("ssd")
    q = norm(question)
    parts, used = [], set()
    if (prior["calc_used"] and calc and calc.get("answer") and calc.get("steps")
            and calc.get("sources") and set(calc["sources"]) <= selected.keys()
            and calc["answer"] in prior["answer"]):
        used = {k.removeprefix("am6h.") for k in calc["sources"]}
        parts.append(calc["answer"])
    for key, record in records.items():
        if key in used:
            continue
        # Projection preserves independently requested attributes. Do not
        # substitute a maximum for the missing quantity, even as an aside.
        field = record["field"]
        if field == "notes" and "shipped" in extra and not has(r"附註|註腳|notes?|footnote", q):
            continue
        if key in partial or field in affected or key not in known:
            local = partial.get(key, q)
            if field in {"ram", "ssd"} and "slot" in extra and not has(
                    r"整體|總容量|整機|overall|total|combined|(?:最高|最大|上限).{0,8}(?:和|與|及|and|、).{0,6}單", local):
                local = re.sub(r"最多|最高|最大|上限|maximum|upto", "", local)
            if field == "cpu" and "steady" in extra and not has(
                    r"最高時脈|最高頻率|maximumclock|maxfrequency|turboclock", local):
                local = re.sub(r"最高|最大|峰值|max(?:imum)?|peak|turbo", "", local)
            if field == "gpu" and "steady" in extra and not has(
                    r"最大功|最高功|峰值|maximumgraphics|maxpower|peakpower|含dynamicboost|withdynamicboost", local):
                local = local.replace("tgp", "")
            if field == "panel" and "brightness" in extra:
                local = local.replace("nonpeak", "").replace("非峰值", "")
            if field == "panel" and "external" in extra:
                local = re.sub(r"(?:外接|external|hdmi|thunderbolt|typec).{0,22}?(?:解析度|resolution)", "", local)
            value = support.projection(key, record, local, missing, en)
            if field == "ssd" and has(r"nvme|介面|接口|interface|storagetype", local):
                value = _join([value, record["values"]["storage_type"]], en)
        else:
            value = excerpt(key, docs[key], q, en)
        if value and value not in committed:
            parts.append(value)

    labels = []
    for name in extra:
        # Keep the ordinary review's more specific role when there is one.
        existing = [g for g in missing if g in _COVERED.get(name, set())
                    and g in support.ABSENT]
        if existing:
            labels.extend(support.label(g, en) for g in existing)
        else:
            labels.append(_RULES[name][-2 if en else -1])
    labels = list(dict.fromkeys(labels))
    gap = ("The retrieved AM6H specifications do not establish " + ", ".join(labels) + "."
           if en else "已檢索的 AM6H 規格資料無法確認" + "、".join(labels) + "。")
    # Retain other independent missing attributes detected by the ordinary review.
    covered = {"unlisted"}.union(*(_COVERED.get(key, set()) for key in extra))
    rest = [item for item in missing if item not in covered]
    if rest:
        gap = _join([gap, _unlisted(rest, en)], en)
    body = _join([committed, *dict.fromkeys(parts), gap], en)
    return dict(action="insufficient", answer=body,
                reason="missing_partial" if parts or committed else "missing_attribute",
                flags=list(dict.fromkeys([*prior["flags"], *("missing:" + k for k in extra)])),
                changed=(action, text) != ("insufficient", body), calc_used=bool(used))
