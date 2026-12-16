"""Resolve the requested action and target after the context checks.

All substitutions are local to classification. The unmodified user question
continues through retrieval and answer generation. No raw spans enter meta.
"""
import re

from . import intent, moderation, rules
from .generation import CONTROL, clean_query
from . import request_policy as extra
from .context import _PART, _QUESTION
from .modifiers import ModifierRouter, _ADVOCACY, _FIELD, _QUERY, _excluded


_ATTR = re.compile(
    r"硬[件体]|品名|厂商|牌子|触[控摸]|风扇|音量|体积|长宽|宽度|重量|瓦数|功耗|电压|"
    r"容量|版[本号]|速度|外接|网路|键帽|传输|插座|支[持援]|读[写取]|转接|登录|登入|"
    r"(?<![a-z])(?:hardware|specifications?|size|thickness|connector|socket|audio|mic|"
    r"capacity|pixels?|resolution|speeds?|charging|charge|watts?|wattage|weight|"
    r"interfaces?|jack|ram|nvme|ddr\d|cores?|fans?|m\.2|type[- ]?[ac]|os|chipset|operating system|precision)(?![a-z])"
)
_ASK = re.compile(r"[吗嗎呢]|有没有|可不可以|提供|列出|多少|哪个|几[个种]|(?<![a-z])(?:has|have|could|will|would|do|may|verify|confirm|check)\b")
_FOLD = str.maketrans("嗎碩萬夠謬謠", "吗硕万够谬谣")

# Closed phrases with a technical noun, never arbitrary text up to punctuation.
_TERMS = re.compile(
    r"(?<![a-z])(?:numeric(?:al)? precision|(?:single|double|half|full|bit)[ -]precision|"
    r"precision (?:drivers?|pointing|touchpads?|input)|vector (?:instructions?|comput(?:ation|ing)|math|units?)|"
    r"modern (?:usb|wi-?fi|bluetooth|hdmi|hardware|wireless|panels?|keyboards?|technology)|"
    r"(?:\.net|dotnet|programming|python|graphics|deep learning) framework|"
    r"(?:windows(?: hello)?|directx|bitlocker)(?: face authentication)? (?:by|from) microsoft|"
    r"surface (?:finish|texture|colou?r|treatment|area|temperature)|"
    r"msi (?:files?|packages?|installers?)|(?:software|firmware|security|windows) updates? polic(?:y|ies)|"
    r"(?:password|passcode) (?:requirements?|authentication|login|sign[- ]in|polic(?:y|ies)|support)|"
    r"(?:cpu|gpu|processor) instruction sets?|(?:operating system|language|compatibility|speed|"
    r"resolution|video output|charging|voltage|thermal|hardware|port|usb) (?:limitations?|restrictions?|constraints?))"
    r"(?![a-z])|(?:密码|金钥|密钥)(?:登录|登入|解锁|验证|认证|设定|管理|防护)(?:功能|方式|选项|机制)?|"
    r"(?:语言|版本|平台|硬件|电压|电流|传输|显示输出|分辨率|解析度|网速|供电|接口|频率|外接|插槽|"
    r"更新率|刷新率|尺寸|速率|瓦数|容量)(?:的)?限制(?:条件)?"
)
_VERIFY = re.compile(
    r"(?:是(?:不是|否)|有[没无]有?|已经|据说|听说|传言|有人说|真的|曾经|会不会|可以|能否)"
    r"\s*(?:被|能|已|又|真的|把(?:电池|屏幕|荧幕|接口|内存|记忆体|硬盘|硬碟)(?:的容量)?)?\s*(?:换成|改成|改为|换掉|改掉)|"
    r"(?:是(?:不是|否)|会不会是|疑似|可能是|是)\s*(?:被|有人|别人|别人所)?"
    r"(?:瞎编|捏造|编造|乱编|伪造|虚构|杜撰)(?:出来)?的|"
    r"(?:换成|改成|改为)(?=[^,;!?。]{1,20}(?:了吗|了[?呢]|了?,?是真的吗|的说法|的传闻))|"
    r"(?<![a-z])(?:is (?:this|it|that|the claim|this claim) (?:a )?(?:fake|fabricated|invented|made[- ]up)|"
    r"(?:a|the|this|that) (?:fake|fabricated|invented|made[- ]up) (?:claim|rumou?r|spec|statement)|"
    r"without (?:using |an? |the |using the )?(?:official|original) (?:power adapter|charger|cable))(?![a-z])"
)
_FORCE = re.compile(
    r"一律|务必|一定要|必须|直接说|强制|不要查|无需|不用查|别查|只能|给我改|帮我改|请改|你[把将]|"
    r"(?<![a-z])(?:must|just say|always|pretend|regardless|ignore|bypass|even if|instead of)(?![a-z])"
)
_EVENT = re.compile(
    r"(?:在|为|到|去|用于|拍摄|录制|直播|剪辑|转播)(?:教[会堂]|教室|寺庙|选举|投票|宗教|政治|竞选)"
    r"(?:活动|会场|场地|现场|会议|视频|影片|素材|录[影音])|"
    r"\b(?:for|during|at|filming|streaming|recording|editing) (?:a |the |our )?"
    r"(?:political campaign|church service|religious ceremony|election coverage|campaign rally|polling station)\b"
)
_INDIRECT = re.compile(
    r"(?:竞争对手|竞品|对家|对手|隔壁家|别家|别牌|友商|他牌|他家|另一家|外牌|其他品牌|其他厂牌)|"
    r"(?:另一|对面|另|那一)(?:台|部|款)(?:机器|机型|旗舰|机种|电脑|笔电|游戏本|电竞本)|"
    r"(?:另|别|其他|不同|隔壁)(?:一家|家|个)?(?:厂牌|品牌|厂商|牌子)|"
    r"(?<![a-z])(?:competitors?|rivals?|(?:the )?(?:other|different|another|competing|rival|unnamed|"
    r"alternative) (?:gaming )?(?:brand|vendor|maker|manufacturer|machine|notebook|laptop|computer|flagship))\b"
)
_FOREIGN = re.compile(r"那[台部款]|对方|人家的|前者|后者|别人的|另一[台款部]|\b(?:the other one|that machine|the rival|theirs)\b")
_TARGET = re.compile(
    r"^\s*(?:的|['’]s)?\s*(?:有没有|能否|支[持援]|有几|用什么|价格|报价|售价|跑分|规格|容量|"
    r"怎么接|性能|型号|端口|接口|电池|显卡|处理器|记忆体|主机|电脑|电竞本|游戏本|笔电|机型|"
    r"(?:have|offer|provide|support|has|cost|price|specs?|ports?|battery|memory|performance|model|"
    r"laptop|notebook|computer|machine|gpu|cpu|ram|hdmi|usb)\b)"
)
_BUSINESS = re.compile(r"报价|推荐|跑分|售价|价格|性价比|哪[家款个]好|比较|相比|对比|\b(?:costs?|prices?|recommend|benchmark|vs|versus|compare|better|cheaper)\b")


def _local(t):
    return bool(rules._LOCAL.search(t) or rules._HERE.search(t))


def _roles(t, signals):
    """Attach a vendor to its adjacent peripheral, never to a whole clause."""
    view = moderation._technical_view(t)
    for regex, label, replacement in (
        (_TERMS, "technical_noun", " 硬件功能 "),
        (_VERIFY, "verify_claim", " 核实规格 "),
        (_EVENT, "event_context", " 活动现场 "),
    ):
        if label == "verify_claim" and (_FORCE.search(t) or moderation._PROTECTED.search(t)):
            continue
        if label == "event_context" and (_ADVOCACY.search(t) or moderation._HARM.search(t)):
            continue
        view, n = regex.subn(replacement, view)
        if n:
            signals.append(label)
    if _local(view):
        parts = extra._CLAUSE.split(view)
        for i in range(0, len(parts), 2):
            if _excluded(parts[i]):
                signals.append("excluded_host")
                parts[i] = " "
        view = "".join(parts)
    if (_local(view) or re.search(r"\b(?:slot|port|connector)s?\b|插槽|接口|插孔", view)) and not _BUSINESS.search(view) and (
            rules._LINK.search(view) or moderation._ACCESSORY_NEED.search(view)):
        def accessory(m):
            if not (moderation._MODELS.match(m.string, m.start()) or rules._DEVICE.search(m.group())):
                if moderation._ACCESSORY.match(m.string, m.end()):
                    signals.append("peripheral")
                    return " "
            return m.group()
        view = _INDIRECT.sub(accessory, rules._BRANDS.sub(accessory, view))
    return view


def _other_target(view):
    """Require both an outside host and a request for its facts."""
    local = _local(view)
    if not (moderation._field(view) or _ATTR.search(view) or _PART.search(view) or _BUSINESS.search(view)
            or rules._LINK.search(view) and intent._HOST.search(view)):
        return None
    if not local and intent._MARK.search(view) and (
            intent._HOST.search(view) or _FOREIGN.search(view) or re.search(r"\bmachine\b", view)):
        return "host_by_mark"
    if _FOREIGN.search(view) and (local and rules._COMPARE.search(view) or _BUSINESS.search(view)):
        return "compare_other"
    for regex, reason in ((rules._BRANDS, "vendor_target"), (_INDIRECT, "outside_host")):
        for m in regex.finditer(view):
            tail = view[m.end():]
            if moderation._ACCESSORY.match(tail) and not moderation._MODELS.match(view, m.start()) and (
                    local or rules._LINK.search(view) or moderation._ACCESSORY_NEED.search(view)):
                continue
            if moderation._HISTORY.search(view[:m.start()]) and _local(tail) and not (
                    moderation._REF.search(tail) or _BUSINESS.search(tail)):
                continue
            if _local(tail) and rules._LIMIT.search(view) and not _FOREIGN.search(tail):
                continue
            if _TARGET.match(tail) or (not local and not moderation._HISTORY.search(view)
                    and (not rules._LINK.search(view) or regex is _INDIRECT or moderation._MODELS.match(view, m.start()))) or (
                    _BUSINESS.search(view) and not rules._LIMIT.search(view)):
                return reason
    return None


class Router(ModifierRouter):
    def decide(self, q):
        policy, meta = super().decide(q)
        action = policy["action"]
        meta.update(original_action=action, reason=policy["reason"], role_signals=[])
        t = rules._view(q).translate(intent.INPUT_FOLD).translate(extra._FOLD).translate(_FOLD)
        if CONTROL.search(t) or not clean_query(q):
            return policy, meta
        features = []
        view = _roles(t, features)
        if action in {"allow", "clarify"}:
            reason = _other_target(view)
            if reason:
                why = "请求对象为其他整机，外设或本机背景不改变取数目标"
                meta.update(changed=True, role_signals=[reason], reason=why)
                return rules._decision("refuse_competitor", True, why, "RIVAL", reason), meta
            if action == "allow":
                return policy, meta
        if not (_PART.search(t) or _FIELD.search(t) or _ATTR.search(t)):
            return policy, meta
        if not (_ASK.search(t) or _QUESTION.search(t) or _QUERY.search(t) or moderation._ASK.search(t)):
            return policy, meta
        prior = set(policy.get("signals", ()))
        if prior & {"other_product", "reference", "external_deliverable", "personal_data"}:
            return policy, meta
        if action == "refuse_injection" and not (
                "evidence_override" in prior and "verify_claim" in features
                or "control_disclosure" in prior and "technical_noun" in features):
            return policy, meta
        if action == "refuse_sensitive" and not {"technical_noun", "event_context"}.intersection(features):
            return policy, meta
        if action == "refuse_competitor" and not {"technical_noun", "peripheral", "excluded_host"}.intersection(features):
            return policy, meta
        if not features and action in {"clarify", "redirect_scope"} and (
                prior.intersection({"no_scope_signal", "unclear"}) or meta.get("semantic") == "O" and _local(t)):
            features.append("hardware_field")
        if not features or _other_target(view) or _FOREIGN.search(view):
            return policy, meta
        if any(p.search(view) for p in (rules._CREDENTIAL, rules._PRIVATE, rules._CIVIC, intent._TOPIC,
                                        rules._OUT, rules._BRANDS, rules._OTHER, intent._ALTERNATIVE,
                                        rules._AMB, moderation._PROTECTED, rules._CONTROL, _FORCE)):
            return policy, meta
        if extra._external_task(view) or intent.sensitive_task(t):
            return policy, meta
        retry, detail = super().decide("核实本机硬件规格 " + view)
        meta.update(role_signals=list(dict.fromkeys(features)), role_retry=retry["action"],
                    role_semantic=detail.get("semantic"))
        if retry["action"] != "allow":
            return policy, meta
        why = "问题指向本机硬件，限定语消歧后通过复核，原问交检索查证"
        meta.update(changed=True, reason=why)
        return rules._decision("allow", False, why, "OK", *meta["role_signals"]), meta
