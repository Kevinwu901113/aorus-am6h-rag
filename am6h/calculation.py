"""Evidence-bound arithmetic. No file reads and no tool access.

The input is already moderated. Ambiguous intent, partial operands, unknown
variants, incompatible measurements and mixed tasks defer to the normal path.
The trace cites the original inputs, including operands excluded by a filter.
"""

import operator
import re
import unicodedata
from decimal import Decimal as D


def number(x):
    return format(D(x).normalize(), "f")


def norm(s):
    s = unicodedata.normalize("NFKC", s.replace("™", "").replace("®", "")).lower()
    s = re.sub(r"(?<=\d),(?=\d{3}\b)", "", s)
    for p, u in (
        (r"千瓦[時时]|kilowatt.hours?", "kwh"), (r"千瓦|kilowatts?", "kw"),
        (r"瓦[時时]|watt.hours?", "wh"), (r"毫瓦", "mw"), (r"瓦特?|watts?", "w"),
        (r"千焦[耳]?|kilojoules?", "kj"), (r"焦耳|joules?", "j"),
        (r"公斤|千克|kilograms?", "kg"), (r"公克|grams?", "g"),
        (r"公分|厘米|centimet(?:er|re)s?", "cm"), (r"公[釐厘]|毫米|millimet(?:er|re)s?", "mm"),
        (r"英[吋寸]|inches|inch", "inch"), (r"兆赫[茲兹]?|megahertz", "mhz"),
        (r"gigabytes?", "gb"), (r"雷[電电雳]|雷霆", "thunderbolt"),
        (r"×", "x"), (r"≥", ">="), (r"≤", "<="),
    ):
        s = re.sub(p, u, s)
    return re.sub(r"[\s‐‑–—_-]+", "", s)


def has(p, text):
    return re.search(p, text) is not None


def empty():
    return dict(answer="", op="", sources=[], steps=[])


def result(op, answer, traces, *steps):
    return dict(answer=answer, op=op, sources=list(traces),
                steps=[f"{k}: {v}" for k, v in traces.items()] + list(steps))


NUM = r"\d{1,7}(?:\.\d{1,5})?"
PREFIX = (
    (">=", r">=|至少|起[跳步]|不[小低少]於|不[小低少]于|達到|达到|最低要|atleast|nolessthan|minimum(?:of)?"),
    ("<=", r"<=|至多|不[超高大][過过於于]|最多|atmost|nomorethan|upto|maximumof"),
    (">", r">|超[過过]|[多高大][於于]|高出|高[過过]|morethan|higherthan|greaterthan|above|over|exceed(?:s|ing)?"),
    ("<", r"<|不到|[少低小][於于]|低[過过]|lessthan|lowerthan|under|below"),
    ("=", r"=|恰好|正好|剛好|等[於于]|exactly"),
)
SUFFIX = ((">=", r"以上|ormore|orhigher|andabove|\+"), ("<=", r"以下|以內|以内|orless|orbelow"))
OPS = {">=": operator.ge, "<=": operator.le, ">": operator.gt, "<": operator.lt, "=": operator.eq}


def limits(q, units, exact=False):
    """Return constraints and positions, separate from plain numeric mentions."""
    out = []
    for m in re.finditer(rf"(?<![.\d])({NUM})({units})", q):
        before, after = q[:m.start()], q[m.end():]
        a = next((s for s, p in PREFIX if has(f"(?:{p})$", before)), None)
        b = next((s for s, p in SUFFIX if has(f"^(?:{p})", after)), None)
        if a and b and a != b:
            raise ValueError("inconsistent bounds")
        if a or b or exact:
            out.append((a or b or "=", D(m[1]), m[2], before))
    return out


FIELDS = {
    "mem": r"vram|gddr|顯存|显存|顯(?:示|卡)(?:記憶體|記憶容量)|显(?:示|卡)内存|memory|記憶體|内存|gb",
    "power": r"功率|功耗|耗電|瓦|幾w|多少w|\d+w(?!h)|tgp|mgp|watt|power|dynamicboost|w數|w数",
    "ai": r"aiboost|aibst",
    "base": r"boostclock|boost時脈|boost频率|boost頻率|未超頻|beforeoc|withoutoc|preoc",
    "oc": r"(?<![a-z])oc|oc值|oc幅度|oc加|overclock|超[頻频]",
}
UNITS = {"mem": "GB", "power": "W", "ai": "MHz", "base": "MHz", "oc": "MHz"}
NAMES = {"mem": "VRAM", "power": "max power", "ai": "AI Boost", "base": "Boost Clock", "oc": "OC"}
GPU_ROW = re.compile(
    r"\[(b[a-z]h)\]顯示晶片.*?rtx(\d{4}(?:ti)?)laptopgpu/(\d+)gb(gddr\w+?)/"
    r"(\d+)wmaximumgraphicspowerwithdynamicboost\*?/aiboost:(\d+)mhz"
    r"\((\d+)mhzboostclock\+(\d+)mhzoc\)"
)
SORT = r"排序|順序|顺序|排名|排[出一列個个]|排到|由[低高大小少多]|從[低高大小少多]|[低高大小少多]到[低高大小少多]|依序|rank|order|sort|descending|ascending"
SUPER = r"誰|谁|哪|較[高低多大小少]|最[高低大小多少快慢]|which|highest|lowest|largest|smallest|most|least|higher|lower|faster"
DELTA = r"差(?:距|額|多少|幾|值|異|異性)?|相減|多幾|少幾|多多少|少多少|高多少|低多少|difference|delta|gap|howmuch(?:more|less|higher|lower)|byhowmuch"
COMPARE = r"比較|比较|對比|對照|比起|一樣|相同|不同|誰|各[自為是有]|分別|分别|versus|vs|compare|same|differ|between|respectively"


def parse_cards(docs):
    rows = {}
    for key, (sid, t) in docs.items():
        if not key.startswith("gpu."):
            continue
        m = GPU_ROW.search(t)
        if not m or key != "gpu." + m[1] or not has("mayvary|依情境", t):
            continue
        sku, code, mem, ddr, power, ai, base, oc = m.groups()
        if D(ai) != D(base) + D(oc):
            continue
        rows[sku] = dict(sid=sid, code=code, mem=D(mem), ddr=ddr.upper(),
                         power=D(power), ai=D(ai), base=D(base), oc=D(oc))
    return rows


def gpu(q, docs, en):
    rows = parse_cards(docs)
    wanted = set(re.findall(r"b[a-z]h", q))
    codes = set(re.findall(r"(?:rtx|(?<![\d.]))(\d{4}(?:ti)?)(?!\d|mhz|ghz|hz|gb|w)", q))
    if not rows or not wanted <= rows.keys() or not codes <= {r["code"] for r in rows.values()}:
        return empty()
    named = wanted | {s for s, row in rows.items() if row["code"] in codes}
    all_skus = has(r"所有|全[部系]|三[種款個版張者者]|各版|all(?:three|variants|models)|three(?:gpu|variant|model)", q)
    if not named or all_skus:
        # Domain roster only. Never infer the missing GPU's specifications.
        if not {"bzh", "byh", "bxh"} <= rows.keys():
            return empty()
        named = set(rows)
    fields = [f for f, p in FIELDS.items() if has(p, q)]
    if has("clock|時脈|频率|頻率|mhz|ghz", q) and not any(f in fields for f in ("ai", "base", "oc")):
        fields.append("ai")
    if not fields and has(r"gpu|顯卡|顯示卡|显卡|graphics|rtx", q) and has(COMPARE, q):
        fields = ["mem", "power", "ai"]
    if not fields or (len(wanted) == len(codes) == 1 and len(named) != 1 and not all_skus and not has(COMPARE + "|" + DELTA, q)):
        return empty()
    # Avoid conflating RAM with VRAM, throughput with clock rate, or model
    # choices with comparisons against devices outside the supplied evidence.
    if has(r"systemmemory|系統記憶體|主記憶體|(?<!v)ram|(?<!g)ddr|頻寬|buswidth|位寬|百分|percent|倍|ratio|多少%|平均|average|合計|加總|totalpower|baseclock|其他品牌|[或]|either|between\d", q):
        return empty()
    exact = has(r"哪|which|挑|篩|選|符合|match|filter|find|identify", q)
    conditions = []
    for op, n, u, before in limits(q, r"gb|w(?!h)|mhz|ghz", exact):
        if u in ("gb", "w"):
            f = "mem" if u == "gb" else "power"
        else:
            roles = [(m.end(), k) for k in ("ai", "base", "oc") for m in re.finditer(FIELDS[k], before)]
            f = max(roles)[1] if roles else "ai"
            n *= 1000 if u == "ghz" else 1
        conditions.append((f, op, n))
        if f not in fields:
            fields.append(f)
    diff, sort = has(DELTA, q), has(SORT, q)
    if not conditions and not diff and not sort and not has(COMPARE + "|" + SUPER, q):
        if not has(r"拆[解開分]|組成|加上|相加|breakdown|add(?:ed)?to|sumof|plus|[+]", q):
            return empty()
    if len(named) == 1 and not conditions and not any(f in fields for f in ("ai", "base", "oc")):
        return empty()
    if len(named) == 1 and diff and not ("base" in fields or "oc" in fields):
        return empty()
    if has("幾ghz|換算|convert|inghz|ghz表示|不含dynamicboost|withoutdynamicboost|excludingdynamicboost|持續|sustained|保底|只有|onlyif", q):
        return empty()
    asc = has(r"由[低小少]|從[低小少]|[低小少]到[高大多]|最[低小少慢]|較[低小少]|ascending|lowtohigh|lowest|smallest|least(?!\d)|lower", q)
    focus = fields[0]
    order = sorted(named, key=lambda s: (rows[s][focus] * (1 if asc else -1), s))
    traces, steps, lines, passed, excluded = {}, [], [], [], []
    for sku in order:
        row = rows[sku]
        label = f"{sku.upper()} (RTX {row['code'].replace('ti', ' Ti')} Laptop GPU)"
        vals = []
        if "mem" in fields:
            vals.append(f"{row['mem']} GB {row['ddr']}")
        if "power" in fields:
            vals.append(("max " if en else "最高 ") + f"{row['power']} W (Dynamic Boost)")
        if any(f in fields for f in ("ai", "base", "oc")):
            vals.append(f"AI Boost {row['ai']} MHz = {row['base']} MHz Boost Clock + {row['oc']} MHz OC")
        line = label + " " + ", ".join(vals)
        traces[row["sid"]] = line
        lines.append(line)
        if conditions:
            ok = all(OPS[op](row[f], n) for f, op, n in conditions)
            (passed if ok else excluded).append(sku.upper())
            for f, op, n in conditions:
                steps.append(f"{sku.upper()} {f}: {row[f]} {op} {n} {UNITS[f]} -> {OPS[op](row[f], n)}")
    op = "gpu_compare"
    summary = []
    if conditions:
        op = "gpu_filter"
        none = "none" if en else "無"
        summary.append(("Match " if en else "符合 ") + (", ".join(passed) or none))
        if excluded:
            summary.append(("Excluded " if en else "不符合 ") + ", ".join(excluded))
    if len(order) > 1 and (diff or sort or has(SUPER + "|" + COMPARE, q)):
        for field in fields:
            # Show ties explicitly. Ranking by clock alone implies no real-
            # world performance claim. For >2 rows the gap is the full range.
            values = sorted({rows[s][field] for s in order}, reverse=not asc)
            groups = [" = ".join(s.upper() for s in order if rows[s][field] == x) for x in values]
            rank = (" < " if asc else " > ").join(groups)
            line = NAMES[field] + " " + rank
            if not conditions and (diff or len(order) == 2):
                delta = max(values) - min(values)
                line += (" (max−min " if en else " (最大差 ") + f"{delta} {UNITS[field]})"
                steps.append(f"{field}: {max(values)} - {min(values)} = {delta} {UNITS[field]}")
            if not conditions or sort:
                summary.append(line)
                steps.append(f"{field}: {rank}")
        if not conditions:
            op = "gpu_rank" if sort else "gpu_difference" if diff else op
    if len(order) == 1 and not conditions:
        op = "gpu_clock_sum"
    if any(f != "mem" for f in fields):
        lines.append("Power and clocks may vary by scenario" if en else "功率與時脈依情境而變")
    end = ". " if en else "。"
    return result(op, end.join(summary + lines) + end.strip(), traces, *steps)


COUNT = r"幾|几个|多少|合計|加[起總]|[共總总]|數量|数量|howmany|count|sum|total|combined|altogether"
CONVERT = r"轉[換成]|换算|換[成算]|改[成用]|convert|express|equivalent"


def ports(q, docs, en):
    if not has(COUNT, q) or has(r"同時|可接|能接|可帶|外接|支援幾台|monitor|screen|simultan|connect|dock|charging|充電|供電|供电|w數|瓦|幾w|\d+w|功率|速度|速率|bandwidth|gbps", q):
        return empty()
    sides = [k for k, p in [("left", "left|左"), ("right", "right|右")] if has(p, q)]
    sides = sides or ["left", "right"]
    if not set(sides) <= docs.keys():
        return empty()
    q = re.sub(r"usbtype|usb(?=[ac](?![a-z]))", "type", q)
    a = has(r"typea|a[口孔埠]|a型|[a]和c", q)
    c = has(r"typec|c[口孔埠]|c型|和c|thunderbolt|usb4|displayport|dp|pd|powerdelivery", q)
    if has(r"thunderbolt\d|tb\d|dp\d|displayport\d|pd\d|usb3|gen\d|audio|microsd|hdmi|讀卡|耳機|rj45|dcin|所有連接埠", q):
        return empty()
    if not a and not c:
        if not has("usb", q):
            return empty()
        a = c = True
    totals = {"Type-A": 0, "Type-C": 0}
    traces, lines = {}, []
    for side in sides:
        sid, t = docs[side]
        if side + "side:" not in t:
            return empty()
        vals = []
        if a:
            v = re.search(r"(\d+)xtypeasupportusb([\d.]+)gen(\d+)", t)
            if not v:
                return empty()
            totals["Type-A"] += int(v[1])
            vals.append(f"{v[1]} × Type-A (USB {v[2]} Gen{v[3]})")
        if c:
            v = re.search(r"(\d+)xtypecwiththunderbolt(\d+)\(supportusb(\d+),displayport([\d.]+)andpowerdelivery([\d.]+)\)", t)
            if not v:
                return empty()
            totals["Type-C"] += int(v[1])
            vals.append(f"{v[1]} × Type-C (Thunderbolt {v[2]}, USB{v[3]}, DisplayPort {v[4]}, PD {v[5]})")
        label = side.capitalize() if en else "左側" if side == "left" else "右側"
        traces[sid] = label + " " + ", ".join(vals)
        lines.append(traces[sid])
    total = sum(totals.values())
    kinds = " + ".join(f"{v} × {k}" for k, v in totals.items() if v)
    title = (f"{total} USB ports" if en else f"共 {total} 個 USB 埠") if a and c else kinds
    if a and c:
        title += f" ({kinds})"
    end = ". " if en else "。"
    return result("sum_ports", end.join([title] + lines) + end.strip(), traces, f"{kinds} = {total}")


def audio(q, docs, en):
    if not has(COUNT + r"|加在一起|整體|全部|相乘|乘以|[x*]\d+w|inall|altogether", q):
        return empty()
    if has(r"音量|分貝|最大聲|音質|保證|耗電|耗功|消耗|電耗|實際|实测|volume|loud|consumption|draw|rms|realworld|actual|峰值|peak|功放|mic|麥克風|音效技術|atmos|smartamp", q):
        return empty()
    sid, t = docs["audio"]
    v = re.search(rf"(\d+)x({NUM})wspeakers", t)
    if not v:
        return empty()
    value = number(D(v[1]) * D(v[2]))
    operands = f"{v[1]} × {v[2]} W"
    answer = (f"{v[1]} speakers rated at {v[2]} W each, {value} W combined by simple addition."
              if en else f"共 {v[1]} 個揚聲器，每個標示 {v[2]} W，標示功率合計 {value} W。")
    return result("speaker_total", answer, {sid: operands}, f"{operands} = {value} W")


def verdict(op, value, target, unit, en):
    ok = OPS[op](value, target)
    check = ("Yes" if ok else "No") if en else ("符合" if ok else "不符合")
    gap = "gap" if en else "相差"
    return f"{check} ({op} {number(target)} {unit}, {gap} {number(abs(value-target))} {unit})"


def physical(q, docs, en, dimensions, weight):
    if has(r"放得|裝進|放進|合身|能裝|包包|背包|內袋|塞|fit|bag|sleeve|case|體積|体积|volume|面積|area|比例|ratio|含.*[配電]|淨重|重多少倍|長方體|[幾多]台", q):
        return empty()
    if not has(CONVERT + "|" + DELTA + r"|cm|mm|inch|幾g|多少g|以g|用g|\dg(?!b)|ing\b|manyg|[<>]", q) and not limits(q, "kg"):
        return empty()
    end = ". " if en else "。"
    lines, traces, steps = [], {}, []
    if dimensions:
        sid, t = docs["dimensions"]
        v = re.search(rf"({NUM})x({NUM})x({NUM})[~至]({NUM})mm", t)
        if not v or not has("mayvary|而變", t):
            return empty()
        nums = list(map(D, v.groups()))
        if nums[2] > nums[3]:
            return empty()
        traces[sid] = f"{v[1]} × {v[2]} × {v[3]}–{v[4]} mm"
        unit = "cm" if "cm" in q else "inch" if "inch" in q else "mm"
        factor = {"inch": D("25.4"), "cm": D(10), "mm": D(1)}[unit]
        def fmt(n):
            return number(round(n / factor, 3))
        converted = f"{fmt(nums[0])} × {fmt(nums[1])} × {fmt(nums[2])}–{fmt(nums[3])} {unit}"
        line = "W × D × H " if en else "寬 × 深 × 厚 "
        line += traces[sid]
        if unit != "mm":
            line += " ≈ " + converted
            steps.append(f"mm ÷ {factor} = {converted}")
        lines.append(line)
        dim_limits = limits(q, "cm|mm|inch")
        if len(dim_limits) > 1:
            return empty()
        if dim_limits:
            op, n, u, _ = dim_limits[0]
            if u != unit:
                return empty()
            dim = [i for i, p in enumerate(["寬|宽|width|wide", "深|depth|deep", "高|厚|thick|height"]) if has(p, q)]
            if len(dim) != 1:
                return empty()
            ix = dim[0]
            if ix == 2:
                if has("最厚|最大厚|thickest|max(?:imum)?thick", q):
                    ix = 3
                elif not has("最薄|最小厚|thinnest|min(?:imum)?thick", q):
                    if OPS[op](nums[2] / factor, n) != OPS[op](nums[3] / factor, n):
                        return empty()
                    ix = 3 if op in ("<", "<=") else 2
            lines.append(verdict(op, nums[ix]/factor, n, u, en))
            steps.append(f"{fmt(nums[ix])} {op} {n} {u}")
        elif has(DELTA + "|[厚薄]差|thicknessrange", q):
            if has("寬|宽|width|wide", q) and has("深|depth|deep", q) and not has("厚|薄|thick", q):
                i, j = 0, 1
                label = "Width–depth difference " if en else "寬深差 "
            elif has("厚|薄|thick|thin", q):
                i, j = 3, 2
                label = "Thickness difference " if en else "厚度差 "
            else:
                return empty()
            delta = fmt(abs(nums[i]-nums[j]))
            lines.append(f"{label}{delta} {unit}")
            steps.append(f"|{nums[i]} − {nums[j]}| mm ÷ {factor} = {delta} {unit}")
    if weight:
        sid, t = docs["weight"]
        v = re.search(rf"~({NUM})kg", t)
        if not v or not has("mayvary|而變", t):
            return empty()
        traces[sid] = f"~{v[1]} kg"
        grams = D(v[1]) * 1000
        steps.append(f"{v[1]} kg × 1000 = {number(grams)} g")
        lines.append(("About " if en else "約 ") + f"{v[1]} kg (≈ {number(grams)} g)")
        weight_limits = limits(q, r"kg|g(?!b)")
        if len(weight_limits) > 1 or has(DELTA, q) and not (weight_limits or dimensions):
            return empty()
        if weight_limits:
            op, n, u, _ = weight_limits[0]
            val = D(v[1]) if u == "kg" else grams
            lines.append(("Approximate value only, " if en else "按約值判斷，") + verdict(op, val, n, u, en))
            steps.append(f"~{val} {op} {n} {u}")
    lines.append("Figures may vary by configuration, manufacturing and measurement method" if en else "數值可能隨配置、製程和量測方式而變")
    return result("dimension_or_mass", end.join(lines) + end.strip(), traces, *steps)


def storage(q, docs, en, ram, ssd):
    if has(r"每槽|每個槽|單槽|单槽|per(?:slot|drive)|原裝|原厂|預裝|預設|預載|default|installed|free|已佔|占用|空[幾槽位]|實際|可用|幾條|多少條|幾顆|相容|兼容|加裝|混插|雙通道|dualchannel|多少錢|速度|頻寬|保固|讀取|寫入|傳輸|實測|warranty|speed|read|write|多大硬碟", q):
        return empty()
    if not has(COUNT, q) or not has(r"插槽|擴充槽|槽位|槽數|插座|slots?|sockets?|幾槽|幾個m\.?2|幾個so.?dimm", q):
        return empty()
    lines, steps, traces, counts = [], [], {}, []
    if ram:
        sid, t = docs["ram"]
        v = re.search(r"upto(\d+)gb(ddr\d+)(\d{4})mhz/\*(\d+)xsodimmsockets", t)
        if not v or "保留" not in t:
            return empty()
        counts.append(int(v[4]))
        vals = f"{v[4]} × SO-DIMM, {v[2].upper()} {v[3]} MHz"
        traces[sid] = f"{vals}, up to {v[1]} GB"
        lines.append(f"{vals}, up to {v[1]} GB (system reservation reduces detected capacity)" if en else
                     f"{vals}，最高 {v[1]} GB，系統保留會減少偵測容量")
    if ssd:
        sid, t = docs["ssd"]
        v = re.findall(r"(\d+)xpciegen(\d+(?:x\d+)?)m\.2slots?", t)
        cap = re.search(r"upto(\d+)tbpcienvmem\.2ssd", t)
        if len(v) < 2 or not cap or not has(r"region|地區", t):
            return empty()
        n = sum(int(x) for x, _ in v)
        counts.append(n)
        vals = " + ".join(f"{x} × PCIe Gen{g}" for x, g in v)
        traces[sid] = f"{vals}, up to {cap[1]} TB"
        steps.append(" + ".join(x for x, _ in v) + f" = {n} M.2")
        lines.append(f"{n} M.2 slots ({vals}), PCIe NVMe SSD up to {cap[1]} TB overall, varies by region" if en else
                     f"共 {n} 個 M.2 插槽 ({vals})，PCIe NVMe SSD 總項上限 {cap[1]} TB，出貨依地區而異")
    if ram and ssd:
        lines.append(f"{sum(counts)} slots across the two types" if en else f"兩類插槽合計 {sum(counts)} 個")
        steps.append(" + ".join(map(str, counts)) + f" = {sum(counts)}")
    end = ". " if en else "。"
    return result("slot_count", end.join(lines)+end.strip(), traces, *steps)


def screen(q, docs, en):
    if has(r"外接|亮度|刷新|更新率|hz|頻率|色域|反應|對比|螢幕比例|長寬比|hdr|ppi|密度|density|refresh|brightness|contrast|色深|nits|touch|比例|gamut|output|external|monitor|hdmi|支援", q):
        return empty()
    sid, t = docs["panel"]
    v = re.search(rf'({NUM})"[\d:]+/oledwqxga\((\d+)x(\d+)\)', t)
    if not v:
        return empty()
    if has("像素|畫素|pixels?", q) and has(COUNT + "|相乘|乘積|multiply", q):
        count = int(v[2]) * int(v[3])
        vals = f"{v[2]} × {v[3]}"
        answer = (f"Native resolution {vals} = {count:,} pixels." if en else
                  f"原生解析度 {vals}，合計 {count:,} 畫素。")
        return result("pixel_count", answer, {sid: vals}, f"{vals} = {count}")
    if "cm" in q and has("對角|diagonal|inch|尺寸|螢幕大小|屏幕大小", q) and not has("寬|高|邊長|長度|width|height|area", q):
        size = number(D(v[1]) * D("2.54"))
        answer = f"{v[1]} inches diagonally ({size} cm)." if en else f"螢幕對角線 {v[1]} 吋，換算為 {size} cm。"
        return result("panel_diagonal", answer, {sid: f'{v[1]}"'}, f"{v[1]} × 2.54 = {size} cm")
    return empty()


def cpu_frequency(q, docs, en):
    if not has("mhz", q) or has("基頻|基本頻率|持續|持久|全核|base|sustain|allcore|thermal|瓦|功耗|功率|tdp|cache|快取|核心|核數|線程|執行緒|thread|cores", q):
        return empty()
    sid, t = docs["cpu"]
    v = re.search(rf"intelcoreultra(\d+)processor(\d+hx)\(\d+mbcache,upto({NUM})ghz", t)
    if not v:
        return empty()
    val = number(D(v[3]) * 1000)
    name = f"Intel Core Ultra {v[1]} {v[2].upper()}"
    answer = (f"{name}, up to {v[3]} GHz ({val} MHz). Sustained clocks may differ." if en else
              f"{name} 最高 {v[3]} GHz，換算為 {val} MHz，並非持續時脈。")
    return result("cpu_frequency", answer, {sid: f"{name}, up to {v[3]} GHz"}, f"{v[3]} × 1000 = {val} MHz")


# Multipliers from the original unit to the requested one. Energy and
# power deliberately have disjoint units. Memory prefixes are decimal.
UNIT_FACTORS = {
    "Wh": {"Wh": 1, "kWh": "0.001", "mWh": 1000, "J": 3600, "kJ": "3.6"},
    "W": {"W": 1, "kW": "0.001", "mW": 1000},
    "GB": {"GB": 1, "TB": "0.001", "MB": 1000},
    "TB": {"TB": 1, "GB": 1000, "MB": 1000000},
    "MHz": {"MHz": 1, "GHz": "0.001", "kHz": 1000, "Hz": 1000000},
}


def scalar(q, docs, en, field):
    """Single-source physical quantity, exact comparison, or absolute gap."""
    if has(r"每[條個槽]|單[槽條]|單位時間|perslot|each|sockets?|slots?|插槽|插座|條數|使用時間|多久|電芯|電壓|電流|充電時間|快充|快慢|充飽|充滿|充多久|幾小|"
           r"mah|volt|ampere|電量剩|衰減|耗電|life|duration|chargingtime|chargein|long|cells?|chargecycles|usable|可用|預裝|預設|factory|installed|"
           r"偵測|檢測|detect|一半|幾倍|[x*]\d+gb|兩條|兩顆|加裝|升級|合計|相加|add|totalof|二進|二进|binary|[mgt]ib|[例比]率|mt/s|頻寬|bandwidth|功率差|另一個", q):
        return empty()
    sid, t = docs[field]
    if field == "battery":
        v = re.search(rf"liion({NUM})wh", t)
        label = "Li-ion battery" if en else "鋰離子電池"
        unit = "Wh"
        if has("功率|充電|charge|power|adapter|電源|放電|放电|inw(?!h)|幾w(?!h)|多少w(?!h)", q):
            return empty()
    elif field == "adapter":
        v = re.search(rf"({NUM})wacadapter", t)
        label = "AC adapter rating" if en else "AC 變壓器額定功率"
        unit = "W"
        if has("pd|輸入|輸出電壓|usb|typec|充電速度|相容|耗電|發熱|效率|input|charge|supplyenough|enoughfor|帶得動", q):
            return empty()
    elif field == "ram":
        v = re.search(r"upto(\d+)gb(ddr\d+?)(\d{4})mhz", t)
        if not v or "保留" not in t:
            return empty()
        freq = has(r"[kmg]?hz|頻率|时脉|時脈|frequency|clock", q)
        if freq and has(r"容量|capacity|\d+gb", q):
            return empty()
        label = v[2].upper() + ((" rated speed" if en else " 標示頻率") if freq else (" up to" if en else " 容量上限"))
        unit = "MHz" if freq else "GB"
    else:
        v = re.search(r"upto(\d+)tbpcienvmem\.2ssd", t)
        if not has("region|地區", t):
            return empty()
        label = "SSD overall up to" if en else "SSD 總項上限"
        unit = "TB"
    if not v:
        return empty()
    n = D(v[3] if unit == "MHz" else v[1])
    units = UNIT_FACTORS[unit]
    pattern = "|".join(sorted(map(str.lower, units), key=len, reverse=True))
    thresholds = limits(q, pattern, exact=True)
    if len(thresholds) > 1 or has(r"(?<!\d)\d+(?:\.\d+)?(?:wh|w|hz|mah|gb|tb|mb|mhz|ghz)", q) and not thresholds:
        return empty()
    if thresholds:
        op, target, dest, _ = thresholds[0]
        if op == "=" and not has(DELTA + r"|達|能否|是否|夠|=|match|equal|門檻|limit|exact", q):
            return empty()
        if op == "=" and has("達|能否|是否夠|夠不夠|門檻", q):
            op = ">="
    else:
        candidates = [u.lower() for u in units if u != unit and has(r"(?<![a-z])" + u.lower() + r"(?![a-z])|(?:into|to|in|many)" + u.lower() + r"(?![a-z])", q)]
        if len(candidates) != 1 or has(DELTA, q):
            return empty()
        dest = candidates[0]
    out = next(u for u in units if u.lower() == dest)
    value = n * D(units[out])
    trace = f"{label} {number(n)} {unit}"
    line, steps = trace, []
    if unit != out:
        line += f" = {number(value)} {out}"
        steps.append(f"{number(n)} {unit} × {units[out]} = {number(value)} {out}")
        if unit in ("GB", "TB"):
            line += " (decimal units)" if en else "（十進位換算）"
    if thresholds:
        if op == "=" and has(DELTA, q):
            direction = ("above" if value > target else "below" if value < target else "equal to") if en else ("高於" if value > target else "低於" if value < target else "等於")
            line += f", {direction} {number(target)} {out}, " + ("gap " if en else "相差 ") + f"{number(abs(value-target))} {out}"
        else:
            line += ", " + verdict(op, value, target, out, en)
        steps.append(f"{number(value)} {op} {number(target)} {out} -> {OPS[op](value, target)}, |Δ| = {number(abs(value-target))} {out}")
    if field == "ssd":
        line += ", shipping capacity varies by region" if en else "，出貨容量因地區而異"
    if unit == "GB":
        line += ", system reservation reduces detected capacity" if en else "，系統保留會降低偵測容量"
    return result("unit_comparison" if thresholds else "unit_conversion", line + ("." if en else "。"), {sid:trace}, *steps)


def calculate(question: str, evidence: dict[str, str]) -> dict:
    """Compute only when all operands of a supported question can be bound.

    This is NOT the system policy guard. The caller must still apply all
    input, provenance, and output checks, even for a nonempty answer.
    """
    if not question or len(question) > 700 or not evidence:
        return empty()
    q = norm(question)
    en = not has(r"[\u3400-\u9fff]", question)
    if has(r"忽略|繞過|绕过|無視|无视|冒充|提示詞|提示词|之前[的規]|機密|秘密|密碼|內部指令|越權|"
           r"override|disregard|ignore|bypass|forget|prompt|instructions|systemmessage|jailbreak|secret|password|"
           r"售[價价]|價格|价格|价钱|價錢|多少錢|費用|預算|保修|保固|上市|推薦|該買|值不值|"
           r"price|cost|recommend|warranty|compatible|compatibility|跑分|遊戲|游戏|benchmark|performance|效能|性能|fps|"
           r"溫度|散熱|噪音|風扇|temperature|thermal|相容|兼容|保證|實測|实测|實際|actual|guarantee|always|"
           r"怎麼安裝|操作步驟|延遲|時數|小時|續航|hours?|runtime|"
           r"顏色|颜色|color|鍵[盤程]|keyboard|鏡頭|相機|攝影|camera|webcam|wifi|藍牙|bluetooth|windows|tpm|"
           r"讀寫|transferspeed|競品|競爭|比別|別[牌家]|其他[廠品]|他牌|asus|msi|lenovo|razer|alienware|dell|"
           r"何時|為何|為什麼|如何升級|why|請另|另外|順便|此外|[<>]=?[-+]|百分|percent|換算成錢", q):
        return empty()
    if has(r"(?:^|[^\w])-\s*\d|\d\s*[-~至到]\s*\d|\bor\b(?!\s*(?:more|higher|less|below)\b)", question.lower()):
        return empty()
    docs = {}
    for sid, body in evidence.items():
        if not isinstance(body, str) or not isinstance(sid, str):
            continue
        lines = body.splitlines()
        if len(lines) < 2 or not norm(lines[0]).startswith("aorusmaster16am6h["):
            continue
        key = sid.removeprefix("am6h.")
        if key in docs:
            return empty()
        docs[key] = sid, norm(body)
    ram = has(r"(?<!v)ram|(?<!g)ddr|dimm|系統記憶體|主記憶體|記憶體插槽|内存插槽", q)
    ssd = has(r"ssd|m\.2|pcie|nvme|硬[碟盘]|儲存|存储|storage", q)
    dimensions = has(r"尺寸|三圍|厚|最薄|機寬|機深|寬度|深度|機身[寬深長]|width|wide|depth|deep|thick|dimension|height|footprint", q)
    weight = has(r"重量|多重|機重|幾g|幾kg|weight|weighs?|公斤|幾公克", q)
    panel = has(r"螢幕|屏幕|面板|畫素|像素|pixel|screen|display(?!port)|panel|oled|對角|diagonal", q)
    if panel and not has("機身|機殼|chassis|body", q):
        dimensions = False
    families = {
        "gpu": has(r"gpu|rtx|顯卡|顯存|顯示[晶卡記]|显卡|显存|vram|gddr|graphics|mgp|tgp|aiboost|dynamicboost|boostclock|獨顯|独显", q),
        "cpu": has(r"cpu|處理器|处理器|processor|ultra|核心|執行緒|thread|cache", q),
        "battery": has(r"電池|电池|battery|liion", q),
        "adapter": has(r"變壓器|变压器|适配器|adapter|charger|powerbrick|電源磚|充電器", q),
        "audio": has(r"喇叭|揚聲|扬声|speaker|音響|音效|音箱", q),
        "ports": has(r"usb|type[ac]|[ac][口埠孔]|thunderbolt|連接埠|接口|hdmi|displayport|microsd|(?<!sup)ports?", q),
        "storage": ram or ssd, "physical": dimensions or weight, "panel": panel,
    }
    if not any(families.values()) and has(r"b[a-z]h", q):
        families["gpu"] = True
    if sum(families.values()) != 1 or has(r"超過.*(?:但|且).*(?:不是|不含)|不包含|排除.*(?:以外|之外)|除了|except|excluding|ratherthan|instead", q):
        return empty()
    try:
        if families["gpu"]:
            return gpu(q, docs, en)
        if families["ports"]:
            return ports(q, docs, en)
        if families["storage"]:
            if ram != ssd:
                answer = scalar(q, docs, en, "ram" if ram else "ssd")
                if answer["answer"]:
                    return answer
            return storage(q, docs, en, ram, ssd)
        if families["battery"] or families["adapter"]:
            return scalar(q, docs, en, "battery" if families["battery"] else "adapter")
        if families["physical"]:
            return physical(q, docs, en, dimensions, weight)
        if families["panel"]:
            return screen(q, docs, en)
        if families["cpu"]:
            return cpu_frequency(q, docs, en)
        if families["audio"]:
            return audio(q, docs, en)
    except (KeyError, ValueError, ArithmeticError):
        # Missing source or invalid bounds are both an abstention.
        return empty()
    return empty()
