"""Bind requested attributes to the admitted AM6H rows, never to a topic alone."""
from functools import cache
import re

from .knowledge import CHUNK_FILE, compile_knowledge
from .source import sha
from .validate_facts import ENGLISH, has, norm


@cache
def _schema():
    # No secondary search index. The verifier can join a record only on the
    # exact admitted ID AND text hash of this source compilation.
    compiled = compile_knowledge()
    records = compiled["knowledge/specifications.json"]["records"]
    return {(r["id"], sha(r["text"].encode())): records[r["id"]]
            for r in compiled[CHUNK_FILE]}


def fields(docs):
    return {k: row for k, v in docs.items()
            if (row := _schema().get(("am6h." + k, sha(v.encode()))))}


# Question cues for absent properties. A null/missing property is never
# rendered as an assertion that a capability is absent.
_INSTALLED = r"預裝|预装|標配|标配|出廠|出厂|隨機附|實裝|預載|预载|installed|shippedwith|shipswith|factory|outofthebox|bydefault"
_SLOT = r"每(?:一)?(?:個|个)?(?:插)?槽|單槽|单槽|單條|单条|每條|每条|(?:per|each|single)(?:memory|ram|m\.?2|ssd)?(?:slot|module|socket|drive|stick)|(?:slot|socket|drive)each"
_FREE = r"空(?:的|閒|闲|餘|余)?(?:插)?槽|剩(?:幾|几|下)|未佔用|尚未使用|(?:free|vacant|empty|unused|unoccupied).{0,8}(?:slots?|sockets?)|(?:slots?|sockets?).{0,10}(?:free|vacant|empty|unused|unoccupied)"
_POWER = r"幾w(?!h)|多少w(?!h)|w數|w数|\d+w(?!h)|watt(?!hour)|充[電电]功率|供[電电]功率|chargingpower|powerlimit|poweroutput|powerinput|功率上限|pd功率"
_PD = r"(?<!u)pd|powerdelivery|typec|usb充[電电]|usbcpd|pd\d"

ABSENT = {
    "sustained_gpu_clock": (r"持續時脈|sustainedclock", "sustained GPU frequency", "顯卡持續時脈"),
    "installed_os": (_INSTALLED, "preinstalled OS", "出廠預裝系統"),
    "installed_gb": (_INSTALLED, "installed RAM", "實際安裝的記憶體容量"),
    "installed_tb": (_INSTALLED, "installed SSD capacity", "出廠 SSD 容量"),
    "free_slots": (_FREE, "unoccupied slots", "空置插槽數"),
    "per_slot_max_gb": (_SLOT, "RAM capacity per slot", "記憶體單槽容量"),
    "per_slot_max_tb": (_SLOT, "SSD capacity per slot", "SSD 單槽容量"),
    "gen5_lanes": (r"通道數|通道数|幾條通道|幾條線|lane(?:s|count)|gen5x\d", "Gen5 lane count", "Gen5 通道數"),
    "base_ghz": (r"基頻|基频|基礎頻率|基本時脈|base(?:clock|frequency|speed|ghz|and|,|時脈)", "CPU base clock", "CPU 基頻"),
    "sustained_ghz": (r"持續|持续|全核|長時間|sustain|allcore|continuousclock", "sustained CPU frequency", "CPU 持續時脈"),
    "sustained_power_w": (r"持續|持续|恆定|恒定|長時間|sustain|continuous|constantpower|withoutdynamicboost|不含dynamicboost", "sustained GPU power", "顯卡持續功率"),
    "game_fps": (r"fps|幀率|帧率|framerate", "game frame rate", "遊戲幀率"),
    "typical_nits": (r"典型|常態|一般亮度|平均亮度|全屏亮度|全白|全螢幕亮度|持續亮度|典型值|typical|averageluminance|averagebrightness|sdr亮度|sdrbrightness|full(?:screen|white)|sustainedbrightness", "typical or sustained brightness", "典型或持續亮度"),
    "touch": (r"觸控|触控|多點觸|touch(?:screen|panel|support|enabled|display)|supporttouch", "touch support", "螢幕觸控支援"),
    "external_monitor_limit": (r"(?:幾|几|多少|多個|多台).{0,6}(?:螢幕|顯示器|屏幕)|howmany.{0,12}(?:displays|monitors)|monitorlimit", "external display count", "外接螢幕數量上限"),
    "switch_type": (r"鍵軸|軸體|机械|機械|switch(?:es|type)|mechanical", "key switch type", "鍵盤軸體"),
    "layout": (r"配置圖|鍵位|配列|佈局|布局|數字鍵盤|数字键盘|layout|numpad|numerickeypad", "keyboard layout", "鍵盤配置"),
    "usb_c_pd_w": (_POWER, "USB-C PD charging wattage", "USB-C PD 充電瓦數"),
    "charging_direction": (r"雙向|双向|反向充|充電方向|給.{0,4}充電|替.{0,4}充電|bidirectional|reversecharg|chargingdirection|charge(?:the|my)?(?:laptop|phone)", "USB-C charging direction", "USB-C 充電方向"),
    "max_output_resolution": (r"輸出解析|输出分辨|外接.{0,6}解析|outputresolution|externalresolution|[48]k(?:@|\d+hz)", "external output resolution", "外接輸出解析度"),
    "card_capacity_gb": (r"(?:sd|讀卡|記憶卡|card).{0,16}(?:容量|capacity|size|\d+[gt]b)|(?:最大|largest).{0,6}(?:microsd|card)", "card capacity limit", "記憶卡容量上限"),
    "codec_model": (r"codec|音[效频頻]晶片|音效芯片|音效型號|soundchip", "audio codec", "音效晶片型號"),
    "throughput": (r"throughput|實際網速|實測網速|實際傳輸|實測速度|actualspeed|realworldspeed|measuredspeed|downloadspeed", "actual network throughput", "實際網路吞吐量"),
    "wireless_card_model": (r"(?:wifi|wireless|無線|无线|網卡|网卡).{0,14}(?:chip|model|brand|晶片|芯片|型號|型号|品牌)|(?:which|what).{0,8}(?:wifi|wireless)(?:card|module|adapter)", "wireless adapter model", "無線網卡型號"),
    "fps": (r"fps|幀率|帧率|framerate|framespersecond|每秒.{0,4}[幀帧]", "camera frame rate", "鏡頭幀率"),
    "privacy_shutter": (r"遮罩|遮蓋|遮擋|遮挡|隱私|隐私|shutter|privacycover|lenscover", "camera privacy shutter", "鏡頭隱私遮罩"),
    "tpm_version": (r"版本|版號|幾版|version|tpm\d", "TPM version", "TPM 版本"),
    "runtime_hours": (r"續航|续航|幾小時|几小时|使用時間|撐多久|用多久|batterylife|runtime|(?<!watt)hours?|howlong.{0,15}last", "battery runtime", "電池續航時間"),
    "charging_minutes": (r"充滿|充满|充飽|充[電电]時間|充多久|多久.{0,10}充|充.{0,18}(?:分鐘|多久|小時)|chargingtime|chargetime|timetocharg|howlong.{0,24}charg|charg.{0,20}minutes", "charging time", "充電時間"),
    "cells": (r"電芯|电芯|幾芯|几芯|幾串|幾顆電池|(?<!x)cell(?:s|count|configuration)?", "battery cell count", "電芯數量"),
    "adapter_weight_kg": (r"重量|重[量多幾]|多重|weigh|heavy|mass", "adapter weight", "變壓器重量"),
    "packaged_dimensions": (r"包裝|包装|外箱|紙箱|packag|boxdimension|shippingbox", "package dimensions", "包裝尺寸"),
    "travel_weight_with_adapter_kg": (r"含.{0,8}(?:變壓器|充電器)|旅行重量|travelweight|with(?:the)?(?:charger|adapter|powerbrick)|including.{0,8}(?:adapter|charger)", "weight including adapter", "含變壓器重量"),
    "color_code": (r"色碼|色号|色號|hexcode|colou?rcode|rgbvalue", "color code", "顏色色碼"),
    "retail_price": (r"價格|售价|售價|price|多少錢|cost", "retail price", "零售價格"),
    "stock": (r"庫存|库存|instock|stocklevel", "stock level", "庫存"),
    "warranty_years": (r"幾年|几年|保固年|年限|years?|warranty(?:length|duration|period)", "warranty length", "保固年限"),
}

# Further unsupported measurements. Unlike compiled not_specified keys these
# only establish insufficiency of the currently admitted evidence.
OTHER = {
    "cache_level": ("cpu", r"快取.{0,5}(?:層|級)|[lL][123](?:cache|快取|緩存)|cache(?:level|tier|hierarchy)", "cache level or breakdown", "快取層級或分配"),
    "refresh_range": ("panel", r"(?:刷新|更新率|可變更新|vrr|gsync|refresh).{0,12}(?:範圍|下限|range|minimum|floor)|(?:minimum|最低).{0,8}(?:refresh|更新率|刷新)", "refresh rate range", "更新率範圍"),
    "digitizer": ("panel", r"壓感|压感|感壓|觸控筆|觸控點|幾點觸控|stylus|peninput|pressuresensitiv|touchpoints", "pen, pressure or multi-touch features", "手寫筆、壓感或觸控點數"),
    "input_layout": ("keys", r"鍵帽.{0,10}(?:字|印)|注音|倉頡|印字|key(?:cap)?legends?|printedkeys", "key legends", "鍵帽印字"),
    "bundled_software": ("os", r"訂閱|订阅|附贈|隨附軟體|subscription|bundled(?:software|apps)|licen[sc]eterm", "bundled software and licensing", "隨附軟體或訂閱授權"),
    "availability": ("os", r"(?:更新|升級|update|upgrade).{0,14}(?:日期|時間|何時|date|schedule|when)|(?:何時|when).{0,24}(?:更新|升級|update|upgrade)", "update schedule", "更新時程"),
    "graphics_available": ("gpu", r"剩餘|可用顯存|(?:vram|顯存|顯示記憶體).{0,12}(?:可用|佔用|占用|使用量|free|available|reserved)|(?:free|available|usable|reserved)(?:video|graphics|gpu)?(?:memory|vram)", "available or reserved graphics memory", "可用或保留的顯示記憶體"),
    "unlisted_protocol": ("left right", r"(?:e?arc|hdcp|cec|mst|dsc|altmode)(?![a-z])", "additional connector protocols", "接口的附加協定支援"),
    "minimum_nits": ("panel", r"最低|下限|最暗|最小亮度|min(?:imum)?(?:screen|panel|display)?(?:brightness|luminance|nits)|lowest|dimmest", "minimum brightness", "最低亮度"),
    "electrical": ("adapter battery left right", r"電壓|电压|電流|电流|輸出安培|伏特|voltage|volts?|amperage|amperes?|outputcurrent|inputcurrent|mah", "voltage or current rating", "電壓或電流規格"),
    "duration_cycles": ("battery", r"循環|循环|壽命|寿命|cycles?|lifespan|degradation", "battery cycle life", "電池循環壽命"),
    "interface_rate": ("left right net ssd", r"gbps|gb/s|mb/s|傳輸速度|傳輸速率|传输速率|頻寬|带宽|bandwidth|transferrate|transferspeed|readspeed|writespeed|讀寫速", "transfer rate", "傳輸速率"),
    "accessory": ("left right net ram ssd", r"保證相容|保證兼容|一定能用|確保相容|guarantee.*compatib|fullycompatible|testedcompatib|實測相容", "tested accessory compatibility", "配件實測相容性"),
    "panel_id": ("panel", r"面板型號|螢幕型號|panelmodel|panelmanufacturer|面板廠", "panel model or supplier", "面板料號或供應商"),
    "part_id": ("battery adapter ssd ram", r"料號|零件編號|partnumber|controller|控制器|製造商|廠牌|manufacturer|specificbrand", "component part or manufacturer", "零件型號或廠商"),
    "speed": ("ssd", r"隨機讀|隨機寫|iops|讀取速度|寫入速度|讀寫", "measured drive performance", "硬碟實測速度"),
    "power": ("cpu gpu", r"tdp|熱設計功|熱功耗|thermaldesignpower", "thermal design power", "熱設計功耗"),
    "memory_timings": ("ram", r"時序|延遲|timings|latency|ecc|雙通道|双通道|dualchannel", "memory timing or channel configuration", "記憶體時序或通道配置"),
    "pixel_depth": ("panel", r"色深|bitdepth|colou?rdepth|[0-9]+bit|srgb|adobergb", "color depth or the requested color space", "色深或所問色域"),
}


def label(attr, en):
    return (ABSENT.get(attr) or OTHER[attr])[-2 if en else -1]


def unknown(q, record):
    """Return property keys; keep the source object's role and units local."""
    field = record["field"]
    missing = []
    for attr in record["not_specified"]:
        if attr not in ABSENT or not has(ABSENT[attr][0], q):
            continue
        if attr in ("usb_c_pd_w", "charging_direction") and not has(_PD, q):
            continue
        if attr == "sustained_power_w" and has(r"頻率|時脈|clock|mhz|frequency", q) and not has(r"功耗|功率|power|watt", q):
            missing.append("sustained_gpu_clock")
            continue
        if attr == "gen5_lanes" and has(r"gen4|第四代", q) and not has(r"gen5|第五代", q):
            continue
        if attr == "runtime_hours" and has(r"watthour|充電時間|充满|充滿|charg(?:ing|e)time", q) and not has("續航|runtime", q):
            continue
        missing.append(attr)
    for attr, (scope, pattern, *_) in OTHER.items():
        if field in scope.split() and has(pattern, q):
            missing.append(attr)
    return missing


def conflict(claim, rows):
    """Reject an unsupported role even when the numeral itself is real."""
    return any(unknown(claim, r) for r in rows.values())


def projection(key, record, q, gaps, en):
    """A partial answer must be justified by explicit positive requests.

    Project only the requested measurements instead of substituting a whole
    record when a nearby attribute is unknown. All values come from its schema.
    """
    f, v = record["field"], record["values"]
    title = ENGLISH.get(f) if en else record["label"]
    output = []

    def add(pattern, value):
        if has(pattern, q):
            output.append(str(value))

    if f == "battery":
        add(r"容量|電量|儲能|能量|幾wh|多少wh|capacity|energy|wh(?:\b|and)|watthour", f'{v["capacity_wh"]}Wh')
        add(r"種類|類型|化學|鋰|chemistry|batterytype|lithium|liion", v["chemistry"])
    elif f == "adapter":
        add(r"額定功率|變壓器功率|功率與|幾w|多少w|watt|ratedpower|powerrating", f'{v["rated_w"]}W AC')
    elif f in ("ssd", "ram"):
        if (has(r"總容量|整機|整體|總上限|總項|總計|合計|overall|total|combined|systemwide", q)
                or (not has(_SLOT, q) and has("最多|上限|最高|最大|maximum|upto", q))):
            size = f'{v["max_gb"]}GB' if f == "ram" else f'{v["listed_max_tb"]}TB'
            output.append(("Up to " + size + " overall") if en else ("整體上限 " + size))
        if f == "ram":
            add(r"ddr|世代|類型|memorytype", v["memory_type"])
            add(r"速度|頻率|時脈|speed|frequency|mhz", f'{v["rate_mhz"]}MHz')
            add(r"幾個插槽|插槽總數|槽位總數|totalslots|socketcount|slotsintotal|formfactor|sodimm",
                f'{v["sockets"]}x {v["form_factor"]} sockets')
        elif has(r"各槽|有哪些插槽|規格|插槽數|槽位|slotcount|slottypes|generations|slotsintotal", q):
            for slot in v["slots"]:
                lane = f'x{slot["lanes"]}' if slot["lanes"] else ""
                output.append(f'{slot["count"]}x PCIe Gen{slot["pcie_gen"]}{lane} {slot["form"]}')
    elif f == "panel":
        add(r"峰值|最高亮|最大亮|peak|max(?:imum)?brightness", f'{v["peak_nits"]} nits (peak)')
        add(r"比例|長寬比|aspect", v["aspect"])
        add(r"尺寸|幾吋|寸|size|inch|diagonal", f'{v["listed_size_in"]}"')
        add(r"對比|contrast", v["contrast"])
        add(r"刷新|更新率|refresh", f'{v["refresh_hz"]}Hz')
        add(r"畫素|像素|解析度|resolution", "×".join(map(str, v["resolution_px"])))
        add(r"反應|response", f'{v["response_ms"]}ms')
        add(r"類型|paneltype|技術|面板種類|oled", v["technology"])
        add(r"dci|p3", v["gamut_verbatim"])
    elif f == "cpu":
        add(r"型號|model|whichcpu", v["model"])
        add(r"最高|最大|峰值|max(?:imum)?|peak|turbo", f'up to {v["max_ghz"]} GHz')
        add(r"快取|cache", f'{v["cache_mb"]}MB cache')
        add(r"核心|cores", f'{v["cores"]} cores')
        add(r"執行緒|threads", f'{v["threads"]} threads')
    elif f == "gpu":
        title = record["variants"][0] + " GPU"
        add(r"型號|model|whichgpu", v["model"])
        add(r"vram|顯存|顯示記憶體|gddr", f'{v["vram_gb"]}GB {v["memory_type"]}')
        add(r"最高功|最大功|峰值|maximumgraphics|maxpower|peakpower|tgp",
            f'{v["max_graphics_power_with_dynamic_boost_w"]}W maximum with Dynamic Boost (may vary by scenario)')
    elif f in ("left", "right"):
        title = ENGLISH[f] if en else ("左側" if f == "left" else "右側")
        for p in v["ports"]:
            if p["type"] == "USB-C":
                add(r"版本|協定|協議|規格|version|protocol|standard|thunderbolt|dp\d|usb4|pd\d", p["label"])
            if p["type"] == "HDMI":
                add(r"hdmi(?:版本|規格|version|standard)", p["label"])
    elif f == "camera":
        add(r"解析|分辨|畫質|resolution|ir鏡頭|infrared", v["webcam"])
        add(r"麥克風|收音|mic", v["microphone"])
        add(r"人臉|登入|hello|login|face", v["authentication"])
    elif f == "net":
        add(r"世代|標準|wifi版本|協定|generation|standard|wifiversion", f'WIFI {v["wifi_gen"]} ({v["standard"]} {v["configuration"]})')
        add(r"藍牙|bluetooth", "Bluetooth " + v["bluetooth"])
        add(r"有線|乙太|ethernet|(?<!w)lan", "LAN " + v["lan"])
    elif f == "os":
        add(r"選項|有哪些|列出|options|listed|choices", ", ".join(v["options"]))
    elif f == "tpm":
        add(r"類型|實作|韌體|型態|type|implementation|firmware|ptt", v["tpm"] + ", " + v["technology"])
    elif f == "keys":
        add(r"鍵程|travel", f'up to {v["max_travel_mm"]}mm')
        add(r"背光|rgb|backli", f'{v["rgb_zones"]}-zone RGB')
    elif f == "audio":
        add(r"喇叭|揚聲器|speaker", f'{v["speakers"]}x {v["watts_each"]}W speakers')
    elif f == "color":
        add(r"名稱|name", v["name"])
    return title + ": " + ", ".join(output) if output else ""


def extra_checks(key, record, q, claim):
    """A number in a ratio, model name or version cannot fill another slot."""
    flags = []
    field, values = record["field"], record["values"]
    if field == "panel" and has(r"尺寸|幾吋|幾寸|對角|size|inch|diagonal", q):
        size = str(values["listed_size_in"])
        if not has(r'(?<!\d)' + size + r'(?:"|″|吋|寸|英寸|inch|in\b)', claim):
            flags.append("field:panel/listed_size_in")
    if field == "panel" and has("色域|gamut|dci", q) and not has("dcip3|dcip?3|p3", claim):
        flags.append("field:panel/gamut")
    if field == "ssd" and has(r"規格|種類|協定|介面|nvme|storagetype|interfacetype", q):
        if not has(r"nvme", claim):
            flags.append("field:ssd/storage_type")
    if field == "gpu" and has(r"b[xyz]h", q) and key.split(".")[-1] not in claim:
        flags.append("field:" + key + "/variant")
    return flags
