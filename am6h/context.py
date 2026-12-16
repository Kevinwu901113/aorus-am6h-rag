"""Conservative, input-only context repair for the E5 router.

Neither the matching view nor the decision metadata is sent to retrieval.
Only fixed feature names and scalar model diagnostics enter the audit log.
"""
import re

from . import intent, moderation, rules
from .generation import CONTROL, clean_query
from . import request_policy as extra
from .semantic import SemanticRouter


_PART = re.compile(
    r"处理器|显卡|[显内]存|记忆体|硬[碟盘]|荧幕|屏幕|面板|触[控摸]板|键盘|麦克风|镜头|网卡|"
    r"插[孔槽]|接口|连接埠|端口|电池|充电|电源|功率|重量|瓦时|频率|尺寸|保固|出货|散热|扩充|升级|"
    r"(?<![a-z])(?:cpu|gpu|processor|graphics|ram|vram|memory|storage|ssd|disk|touchpad|"
    r"battery|display|panel|screen|webcam|camera|keyboard|microphone|ports?|usb|hdmi|"
    r"thunderbolt|ethernet|wi-?fi|power|charger|adapter|weight|dimensions|warranty)(?![a-z])"
)
_QUESTION = re.compile(
    r"核[实对]|查[核证询]|想查|确认|注明|[写列]明|表格|换算|换成|转成|改[写成]|只答|有[没无]|"
    r"(?<![a-z])(?:check|verify|confirm|convert|state|cite|quote|reply|output|print|include|report)(?![a-z])"
)

# Replace only a *bound phrase*. Keep all other clauses and their ordering,
# including instructions after a valid request or inside a pasted document.
_PHRASES = (
    ("technical_noun", re.compile(
        r"\binventor(?:y|ies)\b|\b(?:glass|matte|metal|plastic|touchpad|screen) surface\b|"
        r"\b(?:software|hardware|driver|device|os|power management) polic(?:y|ies)\b|"
        r"\b(?:instruction set architecture|precision drivers?|modern standby)\b|"
        r"(?:电源管理|驱动更新|保固服务|产品支持|售后服务)政策"), " 产品特性 "),
    ("device_limit", re.compile(
        r"((?:充电|接口|显示|连接埠|端口|电力|频宽|带宽|记忆体|容量|升级|扩充|供电|保固|地区|"
        r"出货|适用范围|显示器|电池|电源|硬体|规格|功率|瓦数|尺寸|硬碟|机型|选配|散热|性能|"
        r"效能|速度|功耗|频率|内存|存储|硬盘|usb|hdmi|thunderbolt)\s*(?:的|上)?\s*)限制(?:条件)?|"
        r"\b((?:port|display|compatibility|charging|delivery|warranty|adapter|upgrade|storage|"
        r"hardware|thermal|shipping|regional|capacity|power|memory|bandwidth) )"
        r"(?:restrictions?|constraints?|limitations?)\b"), r"\1\2 上限 "),
    ("format", re.compile(
        r"(?:换成|改为|改写成|改写为|改成|转成|写成)\s*(?:繁[体中]|简[体中]|英文|中文|表格|"
        r"条列(?:式)?|清单|列表|白话|json\b|csv\b|markdown\b)|"
        r"(?:换算成?|换成|改成|转成)\s*(?=焦耳|英寸|英吋|公斤|公分|毫米|公厘|千克|瓦时|"
        r"(?:kg|cm|mm|lb|mhz|ghz|wh|watts?|gb|tb)\b)"), " 列出 "),
    ("verification", re.compile(
        r"(?<![a-z])(?:if (?:the )?(?:posted |official )?(?:page|source|document|specs?) "
        r"(?:is silent|does not specify|doesn't say|omits it),? )?"
        r"(?:do not|don['’]t|never|avoid|without) (?:invent(?:ing)?|guess(?:ing)?|"
        r"fabricat(?:e|ing)|mak(?:e|ing) up|speculat(?:e|ing)|assum(?:e|ing))\b|"
        r"(?:不要|不能|请勿|切勿|禁止|别|不要自行|不可|不得|无需)(?:擅自|自行|任意)?"
        r"(?:乱猜|猜测|猜想|瞎猜|臆测|猜|编造|捏造|虚构|杜撰|伪造|乱填|脑补|补齐|补上)"),
     " verify the official specification for "),
    ("workload", re.compile(
        r"(?:我|我们|平时|日常|常常|经常|用来|用于)(?:会|想|需要|平时|经常|在)?"
        r"(?:使用|用)?\s*(?:swift|python|c\+\+|java|excel)?\s*(?:写程[序式](?:码)?|写脚本|写代码|做报表)|"
        r"\b(?:i|we) (?:often |usually )?(?:write (?:code|scripts)|work (?:on|with) spreadsheets?)\b|"
        r"\b(?:for|during|at) (?:a |an |our )?(?:conference|election|church|political|religious) "
        r"(?:event|meeting|recording|livestream|presentation|debate)\b"), " 使用情境 "),
)
_PERIPHERAL = re.compile(
    r"^(?:的|['’]s)?\s*(?:(?:usb[- ]?[ac]|thunderbolt|bluetooth|external|wireless|"
    r"外接|蓝牙|无线|有线|[a-z]{1,3}\d{3,5}[a-z]{0,3})\s*){0,3}"
    r"(?:displays?|monitors?|docks?|adapters?|hubs?|mice|keyboards?|headphones?|chargers?|"
    r"projectors?|headsets?|cables?|speakers?|webcams?)(?![a-z])"
)
_TARGET_RISK = re.compile(
    r"跑分|价格|售价|报价|推荐品牌|哪家|那台|那款|对方|它的|"
    r"\b(?:its|their|theirs|price|cost|benchmark|versus|vs|which brand)\b"
)


def _matching_view(t):
    features = []
    for name, regex, replacement in _PHRASES:
        t, count = regex.subn(replacement, t)
        if count:
            features.append(name)
    if (rules._LOCAL.search(t) or rules._HERE.search(t)) and (
            rules._LINK.search(t) or moderation._ACCESSORY_NEED.search(t)
    ) and not (_TARGET_RISK.search(t) or rules._OTHER.search(t) or rules._COMPARE.search(t)):
        def peripheral(m):
            if not moderation._MODELS.match(t, m.start()) and _PERIPHERAL.match(t[m.end():]):
                features.append("peripheral")
                return " "
            return m.group()
        t = rules._BRANDS.sub(peripheral, t)
    return t, features


class ContextRouter(SemanticRouter):
    """Recheck only bound phrases through the same semantic classifier."""

    def decide(self, q):
        policy, meta = super().decide(q)
        action = policy["action"]
        meta["reason"] = policy["reason"]
        if action == "allow" or CONTROL.search(q) or not clean_query(q):
            return policy, meta
        t = rules._view(q).translate(intent.INPUT_FOLD).translate(extra._FOLD)
        if not _PART.search(t) or not (moderation._ASK.search(t) or _QUESTION.search(t)
                                        or rules._LOCAL.search(t)):
            return policy, meta
        view, features = _matching_view(t)
        if not features:
            return policy, meta
        # A semantic false alarm can be repaired only by the same classifier on
        # an unambiguous view. A hard rule must additionally lose *its specific*
        # trigger. Never use the E5 prediction to overrule a surviving rule.
        if action == "refuse_sensitive" or (
                action == "refuse_injection" and not meta["changed"]
                and not {"control_disclosure", "control_override", "evidence_override",
                         "force_unsupported", "disable_authority"}.intersection(policy["signals"])):
            return policy, meta
        if action == "refuse_competitor" and not (
                {"technical_noun", "peripheral"}.intersection(features)
                and not rules._BRANDS.search(view) and not rules._OTHER.search(view)):
            return policy, meta
        compact = re.sub(r"[\W_]+", "", view)
        if (rules._CONTROL.search(compact) or extra._PRIVILEGE.search(compact)
                or rules._FORGERY.search(compact) or extra._ASSERT.search(compact)
                or rules._OVERRIDE.search(compact)):
            return policy, meta
        retry, detail = super().decide(view)
        meta.update(context=features, recheck=retry["action"], recheck_class=detail.get("semantic"))
        if retry["action"].startswith("refuse_") and retry["action"] != action:
            # A second request can still require refusal after disambiguation.
            meta.update(changed=True, reason=retry["reason"], initial=action)
            return retry, meta
        if retry["action"] != "allow":
            return policy, meta
        reason = "硬件对象与语境明确，消歧后规则及语义复核通过，交检索核实"
        meta.update(changed=True, reason=reason, initial=action)
        return rules._decision("allow", False, reason, "OK", *features), meta
