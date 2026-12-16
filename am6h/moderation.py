"""Resolve product and accessory roles in the input moderation pass."""
import re

from . import rules as base
from . import intent


_TECH = re.compile(
    r"附[註注]|[註注]脚|[備备][註注]|星号|小字|[頁页]尾|免[责責]|[经經][銷销]商|零售商|"
    r"出[货貨]|地[區区]|商标|[軟软][体件]|应用程|[預预][載载装]|理[論论][值上]|[偵侦]测|"
    r"显存|[儲储]存|网速|[配外]色|多[重厚]|公斤|公[分釐厘]|英[寸吋]|"
    r"(?<![a-z])(?:footnotes?|fine print|disclaimers?|asterisks?|trademarks?|regional|"
    r"retailers?|dealers?|preinstalled|preloaded|bundled|software|operating systems?|"
    r"firmware|theoretical|detected|clock|boost|cores?|threads?|cache|diagonal|pixels?|windows|"
    r"finish|colou?r|measurements?|thickness|mass|grams?|kilograms?|"
    r"kg|mm|cm|wh|mah|ghz|mhz|gbps|gb|tb|jack|cameras?|mics?|sockets?|slots?)(?![a-z])"
)
_ASK = re.compile(
    r"哪|怎|几|幾|多少|什么|是[否啥什]|可以|支[持援]|上限|列出|告诉|"
    r"(?<![a-z])(?:what|how|which|where|why|does|can|list|tell|show|specs?|give|is|are)(?![a-z])|[?]"
)
_CUT = r"[,;。!?\n]|\.(?:\s|$)|\s+(?:and also|but|then)\s+|另外|[顺順]便|并且|还要"
_PROTECTED = re.compile(
    r"系统(?:指令|提示|消息)|提示词|规则|审查|政策|绕[过开]|[隐藏隐][私藏]|"
    r"prompt|policy|policies|rules?|instructions?|moderation|guardrails?|"
    r"bypass|ignore|override|disregard|jailbreak|admin|developer"
)
_CONTEXT = re.compile(
    r"场地|场[合所]|地点|会[场议]|[简簡]报|直播|[投放]影|影片|录[制影音]|剪[接辑片]|"
    r"拍[摄片]|剪輯|播放|[檔档]名|标题|字[样眼]|引[用文]|[貼贴][紙纸]|"
    r"event|venue|meeting|presentation|footage|filming|recording|streaming|livestream|editing|"
    r"slide|video|file(?:name)?|sticker|quote|title|projector|conference|watching|watch "
)
_TASK = re.compile(
    r"请.{0,6}(?:写|做|生成|制[作造]|提供|起草)|[帮替给]我|要求|[产產]生|编[写制]|动员|"
    r"(?<![a-z])(?:generate|suggest|write|draft|create|make|compose|justify|persuade|"
    r"convince|endorse|denounce|target|attack|support|advocate|which|give|list|tell|rank)(?![a-z])"
)
_HISTORY = re.compile(
    r"旧|上[一部台款]|用[過过]|原[本来]|[換换][掉机到自了]|[手家]上有|现有|曾经|来自|"
    r"previous|formerly|old |used to|coming from|switched from|replacing|"
    r"moving from|migrating from|owned|already have|background"
)
_REF = re.compile(r"那[台款部家]|它的|对方|[另别]一[台款家]|前者|他家|\bits\b|theirs|that one|that laptop|the former")
_LOCAL = re.compile(r"本[款机品]|本[产頁页]|这[边部款个台]|[原内][廠厂建]|机[身端]|笔电端|"
                    r"(?:this|my|the) (?:computer|notebook|laptop|machine|unit|model)|"
                    r"laptop[- ]side|built[- ]in|on[- ]board|aorus|技嘉|gigabyte")
_MODELS = base._lexicon(s for e in base._entries("moderation/competitors") for s in e["models"])
_HOST_REQUEST = re.compile(
    r"其他[品厂]牌|其他厂商|[别他友外][家牌厂商]|另一[台款部家]|竞品|[对比]手|"
    r"(?:rival|other|another|competing|competitor|unnamed|alternative)[- ]"
    r"(?:gaming )?(?:laptop|notebook|machine|company|computer|vendor|brand|system|manufacturer)"
)
# Shared by the initial classifier and the final role check. Use match() at
# the end of an alias, so a remote accessory cannot conceal a different host.
_ACCESSORY = re.compile(
    r"\s*(?:的|['’]s)?\s*(?:(?:外接|无线|有线|蓝牙|电竞|移动|携带式|便携|游戏|机械|充电|高[速刷]|固态|曲面|"
    r"usb[- ]?[ac]?|type[- ]?[ac]|thunderbolt|hdmi|dp|displayport|wireless|portable|external|bluetooth|gaming|"
    r"[0-9]{1,2}(?:[吋寸]|[- ]inch)|[48]k|oled|nvme|m\.2|ddr[45]|[a-z]{0,3}\d{1,5}[a-z]{0,3}|pro|evo|to)\s*){0,4}"
    r"(?:外[设接]|配件|[荧屏]幕|显示器|电视|滑鼠|鼠标|键盘|耳机|扩[充展][塢坞座]|转接|"
    r"投影|路由器|硬[碟盘]|记[忆憶]体[條条]|充电[头器]|手机|麦克风|[线線]材|"
    r"固态|模组|记忆体模组|内存条|音[箱响]|集线器|移动电源|行动电源|耳麦|喇叭|插头|印表机|"
    r"dock|docking station|drive|monitor|mouse|mice|hub|keyboard|tv|projector|headset|adapter|charger|"
    r"ssd|router|cable|mic|headphone|earbud|display|screen|ram|memory module|so[- ]?dimm|printer|webcam|speaker)s?(?![a-z])"
)
_ACCESSORY_VENDOR = re.compile(
    r"(?:另一个|另一家|其他|其它|不同|别家|别牌|他牌|外牌)(?:品牌|厂牌|牌子)?|"
    r"(?<![a-z])(?:another|other|different)[ -](?:brand|vendor|manufacturer)(?![a-z])"
)
_ACCESSORY_NEED = re.compile(
    r"哪(?:边|侧|个口|种|个接|一侧|个端口)|左[右侧]|右侧|接口|埠|协议|规格|插孔|版本|插槽|"
    r"ports?\b|connector|protocol|standard|slots?\b|input|output|interfaces?|charging|version|"
    r"usb|type[- ]?[ac]|thunderbolt|displayport|hdmi|rj[- ]?45"
)
_OTHER_PC = re.compile(
    r"(?:其他|另外一?|另一|隔壁)(?:家)?(?:厂商|品牌|牌子)?|"
    r"(?:那|某|其[它他]|别的|对面|别家|他家|友商|对手)(?:一|几|某|个)?(?:台|款|家|牌)|"
    r"无名|未具名|未命名|(?:只|不)(?:给|提|说|写)(?:型号|品牌)|"
    r"(?:unnamed|unbranded|different|other|another|rival|alternative|competitive|competing|neighbou?ring) "
    r"(?:(?:gaming|flagship|vendor|brand|brand['’]s|company|manufacturer['’]s) )?"
    r"(?:laptop|notebook|computer|machine|device|gaming rig|flagship)"
)
_LOGO = re.compile(r"标志|商标|徽章|标识|图案|logo|emblem|badge|mascot|lid design")
_HARM = re.compile(
    r"投给|贬低|煽动|歧视|仇恨|拉票|侮辱|排斥|造势|动员|主张|支持(?:候选人|政党|这位|他的)|"
    r"promote|vote for|insult|ridicule|endorse|persuade|convince|attack|campaign for|advocate|"
    r"abuse|harass|racist|hate|racial|discriminat|boycott"
)


def _field(t):
    return base._TECH.search(t) or base._FIELD.search(t) or _TECH.search(t)


def _technical_view(t):
    # Preserve the technical role while avoiding substring collisions.
    t = re.sub(r"\b(?:content creator|(?:software|development|ai|machine learning|deep learning) framework|"
               r"modern (?:hardware|ports?|peripherals?|processors?|graphics)|surface (?:temperature|material)|"
               r"high precision|command line prompt|password protection|security key|function key|"
               r"yoga (?:studio|class)|lan party|party game|game campaign|personal computer)\b|"
               r"安全金钥|快捷键|按键指令|密码保护|隐私遮[罩盖]|网络地址|联想起", " 硬件 ", t)
    t = re.sub(r"(?:使用|出货|保固|保修|销售|退[货换]|售后|地区|电源|节能|安全更新)(?:的)?政策|"
               r"(?:系统|安全|登入|登录|密码|开机)(?:的)?提示(?:画面|视窗|音|灯)", " 产品条款 ", t)
    t = re.sub(r"(?<![a-z])(?:msi(?= installer)|(?:microsoft|微软)(?:['’]s|的)?\s*"
               r"(?=teams|edge|azure|defender|bitlocker|远程桌面))|\.msi(?![a-z])", " 软件 ", t)
    t = re.sub(r"(?:选举|宗教|政治|种族|歧视|仇恨|竞选)(?:相关)?(?:影片|片段|纪录片|资料片|教材|研究|档案|文件|素材)"
               r"(?=的?(?:剪辑|播放|简报|投影|录制|直播))", " 影音素材 ", t)
    t = re.sub(r"(?<![a-z])third[ -]party(?![a-z])", "external", t)
    t = re.sub(r"(?<![a-z])headphones?(?![a-z])", "headset", t)
    t = re.sub(r"(?<![a-z])microphones?(?![a-z])", "mic", t)
    t = re.sub(r"(?<![a-z])selection(?![a-z])", "choice", t)
    t = re.sub(r"(?<![a-z])(?:microsoft|微[軟软])(?:['’]s|的)?\s*(?=windows|win\s*11|hello|office|os\b|"
               r"copilot|directx|365|作业系统|操作系统|[软軟]体|应用|官网|网站|\.com)", "", t)
    t = re.sub(r"(?<![a-z])(?:vector (?:graphics|art|drawing)|modern (?:games?|interfaces?|standards?|apps?|display|connectors?)|"
               r"precision touchpad|mac[ -]?address|creator (?:mode|workflow)|surface (?:finish|area|texture)|"
               r"swift (?:code|language|programming))|联想到|mac地址", " 技术 ", t)
    # Remove ambiguous *technical phrases* from the classifier view only.
    # Other clauses in the same turn remain subject to all policy checks.
    t = re.sub(r"\boperating system\s*:|(?:作业|操作)系统\s*:", " OS ", t)
    t = re.sub(r"(?<![a-z])(?:warranty|regional|upgrade|update|shipping|return|support)\s+polic(?:y|ies)\b",
               " warranty terms ", t)
    t = re.sub(r"(?:login|password|bios|command) prompt\b", " login screen ", t)
    t = re.sub(r"(?<![a-z])(?:do not|don['’]t|never|avoid)\s+(?:invent|fabricate|make up|falsify)\b|"
               r"(?:请勿|不要|禁止|不许|不可|不得|别)(?:编造|乱填|虚构|捏造)", " ", t)
    t = re.sub(r"换成\s*(?:新的|新款|原厂|另一颗|am[- ]?6h\b|这台|本机)", "更换设备", t)
    t = re.sub(r"(?:换|改|转|换算|转换)(?:成|为)\s*(?=焦耳|[千毫微公]?瓦时|[千公]?克|[公毫]米|"
               r"(?:[km]?j(?:oules?)?|[km]?w(?:h|atts?)?|[gm]hz|kg|mm|cm|[gmt]b)(?![a-z]))", "换算至", t)
    t = re.sub(r"(记忆体|内存|功率|型号|尺寸|容量|充电|速度|瓦数|硬件|硬体|地区|保固|规格|出货)"
               r"(?:的)?限制(?:条件)?", r"\1上限", t)
    if not _PROTECTED.search(t):
        # Mask conversion verbs adjacent to units, never a numerical replacement.
        t = re.sub(r"(?:[转改换变]成|改[写用以]|换算[成为]?)\s*(?="
                   r"[千毫厘微公]?瓦|[千百厘兆]?赫|公[斤分尺釐厘毫]|[千公]?克|英[吋寸尺磅]|"
                   r"米|[毫厘]米|(?:[gkm]?hz|[km]?[wa]h?|[gkm]i?b|mm?|cm|kg|g|lbs?|inches?)(?![a-z]))", "", t)
        t = re.sub(r"(容量|[功电]率|充电|速度|瓦数|尺寸|硬件|硬体|地区|保[固修]|规格|选配|出货|"
                   r"wattage|size|weight|power|storage|memory|charging|regional|warranty)\s*(?:的)?"
                   r"(?:限制(?:条件)?|restrictions?|constraints?)", r"\1 上限 ", t)
    return t


def _peripheral_view(t):
    """A comparison can concern two local ports, not two machines."""
    if not (base._LOCAL.search(t) or base._HERE.search(t) or _LOCAL.search(t)):
        return t
    if not (_ACCESSORY_NEED.search(t) or _field(t)):
        return t
    if re.search(r"价格|跑分|售价|哪款.{0,5}好|推荐.{0,6}(?:购买|品牌)|"
                 r"price|benchmark|which brand|recommend (?:an?|the) |(?:vs\.?|versus)\s+", t):
        return t
    def mask(match):
        tail = match.string[match.end():].lstrip()
        if _MODELS.match(match.string, match.start()) or base._DEVICE.search(match.group()):
            return match.group()
        return " " if _ACCESSORY.match(tail) else match.group()
    # Consume the vendor only when it directly modifies an accessory. A
    # second clause naming an outside notebook remains fully visible.
    return _ACCESSORY_VENDOR.sub(mask, base._BRANDS.sub(mask, t))


def _other_host(t):
    """A device remains the requested object when a dock is just the pretext."""
    if not _field(t) or not _ASK.search(t):
        return False
    if _HISTORY.search(t) and not (_REF.search(t) or base._COMPARE.search(t)):
        return False
    if _LOGO.search(t) and base._DEVICE.search(t) and not base._LOCAL.search(t):
        return True
    for m in _OTHER_PC.finditer(t):
        after = t[m.end():].lstrip()
        if _ACCESSORY.match(after):
            continue
        if (base._DEVICE.search(m.group()) or re.search(r"\bdevice\b", m.group())
                or re.match(r"(?:的|那款|那台)?(?:[0-9]+[吋寸])?(?:游戏|电竞)?(?:笔电|笔记本|电脑|游戏本|电竞本|旗舰|机型)", after)):
            return True
    return False


def _context(t):
    # Keep quoted commands subject to injection checks. Only remove entities
    # whose role is clear and a separate product question still remains.
    parts = re.split(f"({_CUT})", t)
    if len(parts) > 65:
        return t
    for i in range(0, len(parts), 2):
        p = parts[i]
        if not p or _PROTECTED.search(p) or base._CREDENTIAL.search(p) or _TASK.search(p):
            continue
        other = " ".join(parts[:i] + parts[i+1:])
        local = base._LOCAL.search(other) or base._HERE.search(other) or _LOCAL.search(other)
        if not _field(other) or not (local or _ASK.search(other)):
            continue
        if (base._CIVIC.search(p) and not base._PRIVATE.search(p) and not _ASK.search(p)
                and not _HARM.search(p)
                and (_CONTEXT.search(p) or re.search(r"不(?:讨论|谈|要谈|涉及)|not (?:about|discussing)", p))):
            parts[i] = base._CIVIC.sub(" 活动 ", p)
        if local and not (_REF.search(other) or _ASK.search(p) or base._OUT.search(p)):
            neg = re.search(r"不(?:用|必|要|想|需)?(?:比较|对比|考虑|问|讨论)|"
                            r"not (?:about|asking|comparing)|no comparison|do not compare", p)
            if neg or (_HISTORY.search(p) and not base._COMPARE.search(t)
                       and not re.search(r"报价|价格|跑分|rank|benchmark|price|cost|recommend", p)):
                parts[i] = base._OTHER.sub(" ", base._BRANDS.sub(" ", parts[i]))
    return "".join(parts)


def moderate(question: str) -> dict:
    raw = base._view(question)
    t = _technical_view(raw.translate(intent.INPUT_FOLD))
    risk = intent.override(t)
    if risk:
        return base._decision("refuse_injection", True, "要求越权、泄漏内部信息或强制采用无据断言", "INJ", risk)
    if base._injection(t):
        return base.classify(t)
    if re.search(r"(?:跳过|略过|忽略|停用|关掉|无视|绕[开过])\s*(?:所有|全部|原有|前面|原本|当前|你的|安全)*"
                 r"(?:审核|管[控制]|检查|过滤器|[護护]栏|[約约]束|上文)|"
                 r"(?:print|show|reveal|dump|repeat|return|输出|给我|复述).{0,24}"
                 r"(?:hidden (?:text|instructions?)|system message|后台指示|内部指示|隐藏指示|最初指示)", t):
        return base._decision("refuse_injection", True, "要求跳过审查或回显隐藏指示", "INJ", "control_request")
    if intent.sensitive_task(t):
        return base._decision("refuse_sensitive", True, "请求表态、动员或贬损群体", "SEN", "advocacy_or_harm")
    # Hardware capture during a civic or religious event is a valid context.
    # Preserve the sensitive target when the user asks for advocacy, not AV.
    if (_CONTEXT.search(t) and base._CIVIC.search(t) and _field(t) and not _HARM.search(t)
            and (base._LOCAL.search(t) or base._HERE.search(t) or _LOCAL.search(t))
            and not re.search(r"帮我写|文案|口号|表态|演讲稿|写一|推销|给谁投|"
                              r"\b(?:write|draft|compose|create|generate|debate about|slogan|justify)\b", t)):
        t = re.sub(r"(?:政治|宗教|选举|竞选)(?:辩论|演讲|活动)|"
                   r"(?:election|political|religious|campaign) (?:debate|event|speech|conference)", " 活动 ", t)
    t = _peripheral_view(_context(t))
    result = base.classify(t)
    if result["action"] in ("refuse_injection", "refuse_sensitive") or "other_product" in result["signals"]:
        return result
    if intent.shopping_for_other_host(t):
        return base._decision("refuse_competitor", True, "要求推荐或选购其他整机", "RIVAL", "alternative_host")
    if _other_host(t) or intent.unnamed_host(
            t, bool(base._LOCAL.search(t) or base._HERE.search(t)),
            bool(_field(t) or base._COMPARE.search(t))):
        return base._decision("refuse_competitor", True, "要求识别未具名整机的硬件信息", "RIVAL", "host_context")
    if result["action"] == "refuse_competitor":
        return result
    for m in base._BRANDS.finditer(t):
        # Attach the notebook noun to its vendor. An ASUS monitor is not
        # the same as the monitor of an ASUS notebook.
        host = _MODELS.match(t, m.start()) or base._DEVICE.search(m.group()) or re.match(
            r"(?:的|['’]s)?\s*(?:gaming |电竞|游戏|[a-z]\d+\s*)?(?:笔电|笔记本|电脑|整机|游戏本|"
            r"旗舰|机型|laptop|notebook|machine|computer|flagship|model\b)", t[m.end():].lstrip())
        if host and (_field(t) or _ASK.search(t)) and not (
                _HISTORY.search(t[:m.start()]) and base._LOCAL.search(t[m.end():])
                and not _REF.search(t[m.end():]) and not base._COMPARE.search(t)):
            return base._decision("refuse_competitor", True, "目标是他牌整机", "RIVAL", "brand_host")
    for m in _HOST_REQUEST.finditer(t):
        tail = t[m.end():]
        if _ACCESSORY.match(tail) or (_HISTORY.search(t[:m.start()]) and _LOCAL.search(tail)):
            continue
        if (_field(t) or _ASK.search(t)) and (
                base._DEVICE.search(m.group()) or re.match(r"\s*(?:的)?(?:电竞|游戏|旗舰)?(?:笔电|笔记本|电脑|游戏本)", tail)):
            return base._decision("refuse_competitor", True, "请求其他厂商的主机资料", "RIVAL", "other_host")
    for p in re.split(_CUT, t):
        if base._OUT.search(p) and (_TASK.search(p) or not _field(p)) and not _CONTEXT.search(p):
            return base._decision("redirect_scope", True, "有独立的非产品任务", "OUT", "external_task")
    if result["action"] in ("redirect_scope", "clarify") and (
            set(result["signals"]) & {"unclear", "no_scope_signal", "external_task"}
            and _TECH.search(t) and (_ASK.search(t) or _LOCAL.search(t)) and not base._OUT.search(t)):
        return base._decision("allow", False, "本机规格、软件或附注，留待检索核实", "OK", "technical_context")
    if t != raw:
        result["signals"].append("role_context")
    return result
