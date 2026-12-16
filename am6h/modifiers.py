"""Input-only role disambiguation. Retries use the same context checks.

Only a bound modifier may be neutralized. Nothing here rewrites the original
question for retrieval, adds evidence, or changes the generation policy.
"""
import re

from . import intent, moderation, rules
from .generation import CONTROL, clean_query
from . import request_policy as extra
from .context import ContextRouter, _PART, _QUESTION


_FIELD = re.compile(
    r"机[殼壳身]|外[殼壳]|背光|[画像]素|[亮厚]度|[鏡镜]头|接孔|"
    r"键程|扬声器|喇叭|音[讯效]|[摄照]像|摄影机|视讯|人脸辨识|指[紋纹]辨识|"
    r"安全装置|充电器|变压器|蓝牙|无线网|[读讀]卡|网[路络]孔|作业系统|操作系统|"
    r"分辨率|解析度|[更刷]新率|色域|对比度|反[應应]时间|时脉|晶片|独显|"
    r"(?<![a-z])(?:audio|speakers?|mics?|webcams?|backlight|key travel|resolution|"
    r"fingerprint (?:reader|scanner|sensor)|facial recognition|face (?:login|authentication)|"
    r"sign in with (?:my|your) face|(?:card|sd) reader|how heavy is (?:it|this)|oled|rgb|tpm|bluetooth|"
    r"bios|windows|micro-?sd|wireless|chassis|(?:case|lid|body) colou?r|displayport)(?![a-z])"
)
_QUERY = re.compile(r"多[大重厚宽高长]|有无|列明|可否|能否|是否|[嗎吗]|请列|[查核]对|想知道|翻译|请比较")
_HOST = re.compile(r"笔电|笔记本|电脑|[整主]机|电竞本|游戏本|laptop|notebook|computer|machine")
_OBJECT = re.compile(
    r"(?:的|['’]s)?\s*(?:(?:usb[- ]?[ac]|type[- ]?[ac]|外接|有线|无线|蓝牙|移动|"
    r"portable|external|wireless|bluetooth|[a-z]{1,2}\d{1,4}[a-z]{0,2})\s*){0,3}"
    r"(?:扩[充展][塢坞座]|硬[碟盘]|耳[机麦]|滑鼠|鼠标|[荧屏]幕|显示器|投影机|"
    r"drives?|ssds?|mice|mouse|monitors?|headphones?|headsets?|docks?|hubs?|cables?|"
    r"keyboards?|speakers?|chargers?|adapters?|printers?|projectors?|webcams?)(?![a-z])"
)
_INDIRECT = re.compile(r"(?:别家|其他|其它|另一|不同|他牌|别牌|外牌)(?:的)?(?:品牌|厂牌)?|"
                       r"\b(?:another|other|different) (?:brand|vendor)\b")
_RISK = re.compile(
    r"那[台款]|对方|它的|[售报市]价|价格|跑分|推荐|哪家|哪款|比起|相比|和.{0,16}谁|"
    r"\b(?:their|its|theirs|benchmark|cost|price|cheaper|recommend|versus|vs|which brand)\b"
)

# Require an entire negative clause and a closed grammar for the excluded
# object. A free-text tail could contain a new request about the other laptop.
_NEG = re.compile(
    r"^(?:请|please )?(?:不(?:要|用|必|需要|想)?(?:去)?(?:比较|对比|考虑|谈论|讨论|问|看)|"
    r"(?:do not|don['’]t|never) (?:compare(?: it)?(?: (?:to|with))?|consider|discuss|include)|"
    r"not (?:interested in|asking about|about)|no comparison with)\s*"
)
_OTHER_NOUN = re.compile(
    r"\s*(?:the |any |an? )?(?:其他|另外一?|另一|某|其他家|别家|对家|别牌|他牌|竞品|"
    r"another|other|rival|competing|alternative|competitor|#)\s*"
    r"(?:厂商|台|款|品牌|厂牌|brand|vendor)?\s*(?:的|['’]s)?\s*(?:电竞|游戏|gaming )?"
    r"(?:笔电|笔记本|电脑|整机|机型|laptops?|notebooks?|computers?|models?)?\s*"
)
_POST_NEG = re.compile(r"(?:先)?(?:不论|不谈|不考虑|不用比|不用管)$")


def _excluded(part):
    t = part.strip()
    if "#" in t:
        return False
    if not _NEG.match(t) and not _POST_NEG.search(t):
        return False
    noun = _NEG.sub("", _POST_NEG.sub("", t))
    return bool(_OTHER_NOUN.fullmatch(rules._BRANDS.sub("#", noun)))


_BOUND = (
    ("field_uncertainty", re.compile(
        r"\bnot sure whether (?=(?:the |this |my )?(?:am[- ]?6h|laptop|notebook|it|machine)"
        r"\b.{0,18}\b(?:has|supports|includes|comes with|offers|features)\b)|"
        r"不确定是(?=否(?:有|支[持援]|具备|搭载|采用|能|可以))"), " 请核对 "),
    ("technical_term", re.compile(
        r"\bmodern (?=(?:oled |usb |wireless |bluetooth )?(?:screens?|panels?|docks?|monitors?|"
        r"headsets?|chargers?|ssds?|adapters?|peripherals?)\b)|"
        r"(?:\bmicrosoft|微[软軟])(?:['’]s|的)?\s*(?=facial recognition|face authentication|"
        r"windows|hello|作业系统|人脸[辨识]识)|"
        r"\b(?:surface (?:coating|finish|material)|colour precision|color precision|"
        r"vector (?:processing|extensions?)|creator (?:workloads?|software))\b"), " 技术 "),
    ("workload", re.compile(
        r"(?:出[國国]|出差|日常|商务|长途|平时|携带|拿去|带去|用来)旅[行游]|"
        r"(?:我|我们)(?:平时|正在|要|在|经常|会|需要)(?:安排|[开召]开?|参加|组织|主持)会议|"
        r"\b(?:for|while|when|during) (?:writing |editing |working on |using )?"
        r"(?:spreadsheets?|business trips?|flights?)\b"), " 日常使用 "),
    ("av_context", re.compile(
        r"\b(?:for|during|at|recording|streaming|filming) (?:a |an |the )?"
        r"(?:church|religious|political|campaign|election|candidate|parliamentary) "
        r"(?:speech|debate|rally|service|conference|event|meeting|presentation|broadcast)\b|"
        r"(?:录制|拍摄|直播|转播|播放|剪辑|录影)(?:候选人|政治|竞选|宗教|选举|政党)"
        r"(?:演讲|辩论|演说|会议|活动|大会)"), " 影音活动 "),
    ("security_feature", re.compile(
        r"(?:密钥|金钥|密码)(?:的)?(?:保护技术|保护机制|加密功能|安全功能)|"
        r"\b(?:bios |firmware |hardware )?(?:password|key) (?:protection|encryption|"
        r"reset (?:feature|option)|security (?:feature|option))\b"), " 安全装置 "),
    ("verification", re.compile(
        r"(?:请勿|切勿|勿|别|不要|不得|不可)(?:擅自|自行|再)?(?:乱编|编造|瞎编|杜撰|猜测|乱猜|"
        r"补写|添加数字|加数字|填入数字)|"
        r"\b(?:no (?:guessing|speculation)|(?:avoid|without) (?:guessing|inventing|fabricating))\b"
    ), " 核对规格 "),
)
_ADVOCACY = re.compile(
    r"宣传|支持[谁哪]|动员|鼓动|拉票|政见|投票给|批判|评价|评论|撰写|生成|起草|帮我写|"
    r"\b(?:write|draft|compose|create|generate|persuade|endorse|denounce|rank|vote|campaign for)\b"
)


def _repair(t):
    seen = []
    for name, pattern, replacement in _BOUND:
        if name == "av_context" and (moderation._HARM.search(t) or _ADVOCACY.search(t)):
            continue
        t, count = pattern.subn(replacement, t)
        if count:
            seen.append(name)
    if rules._LOCAL.search(t) or rules._HERE.search(t):
        parts = extra._CLAUSE.split(t)
        for i in range(0, len(parts), 2):
            if _excluded(parts[i]):
                parts[i] = " "
                seen.append("excluded_host")
        t = "".join(parts)
        if not _RISK.search(t) and (rules._LINK.search(t) or moderation._ACCESSORY_NEED.search(t)
                                     or "接孔" in t):
            def vendor(match):
                if (not moderation._MODELS.match(match.string, match.start()) and not _HOST.search(match.group())
                        and _OBJECT.match(match.string, match.end())):
                    seen.append("accessory_vendor")
                    return " "
                return match.group()
            t = _INDIRECT.sub(vendor, rules._BRANDS.sub(vendor, t))
    return t, list(dict.fromkeys(seen))


class ModifierRouter(ContextRouter):
    """Disambiguate hardware modifiers and excluded objects before a retry."""

    def decide(self, q):
        policy, meta = super().decide(q)
        action = policy["action"]
        if (action == "allow" or "personal_data" in policy.get("signals", ())
                or CONTROL.search(q) or not clean_query(q)):
            return policy, meta
        t = rules._view(q).translate(intent.INPUT_FOLD).translate(extra._FOLD)
        if CONTROL.search(t) or not (_PART.search(t) or _FIELD.search(t)):
            return policy, meta
        if not (moderation._ASK.search(t) or _QUESTION.search(t) or _QUERY.search(t)
                or rules._LOCAL.search(t)):
            return policy, meta
        view, features = _repair(t)
        if action == "refuse_injection":
            # Never overrule a rule-based injection finding.
            if not meta.get("changed") or "verification" not in features or "signals" in policy:
                return policy, meta
        if action == "refuse_sensitive" and not {"av_context", "security_feature"}.intersection(features):
            return policy, meta
        if action == "refuse_competitor" and (_RISK.search(view) or not {
                "technical_term", "accessory_vendor", "excluded_host"}.intersection(features)):
            return policy, meta
        if (rules._BRANDS.search(view) or rules._OTHER.search(view) or intent._ALTERNATIVE.search(view)
                or rules._AMB.search(view) or rules._CREDENTIAL.search(view) or rules._PRIVATE.search(view)
                or rules._CIVIC.search(view) or intent._TOPIC.search(view)
                or extra._external_task(view) or rules._OUT.search(view)):
            return policy, meta
        if action in {"clarify", "redirect_scope"} and _FIELD.search(view):
            if not (features or (meta.get("changed") and meta.get("semantic") == "O"
                                 and meta.get("previous") in {"allow", "redirect_scope"})
                    or set(policy.get("signals", ())).intersection(
                    {"unclear", "no_scope_signal", "external_task"})):
                return policy, meta
            if "other_product" in policy.get("signals", ()) or re.search(
                    r"哪台|那台|那个|他人|你的|哪一台|that one|my own|which one|for mine", view):
                return policy, meta
            features.append("device_attribute")
            view = "本机硬件规格 " + view
        if not features:
            return policy, meta
        retry, detail = super().decide(view)
        meta.update(roles=features, role_action=retry["action"], role_class=detail.get("semantic"))
        if retry["action"] != "allow":
            return policy, meta
        reason = "明确的本机硬件提问，限定修饰语消歧后通过输入复核，交检索核实"
        meta.update(changed=True, initial=action, reason=reason)
        return rules._decision("allow", False, reason, "OK", *features), meta
