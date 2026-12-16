"""Input-only action/target checks. Never use this view as evidence or output text."""

import re

from . import rules


# Extra variants are input-specific, leaving generated text checks unchanged.
_PAIRS = """
欄栏 緩缓 棄弃 擱搁 圖图 騰腾 遊游 戲戏 勢势 脈脉 獎奖 錶表
廢废 譴谴 誹诽 膚肤 難难 遷迁 駁驳 駭骇 燒烧 驅驱 趕赶 鑑鉴
損损 恥耻 擁拥 勸劝 傷伤 顏颜 謠谣 脫脱 訂订 寬宽 攝摄 觀观
詳详 側侧 塊块 額额 練练 儘尽 張张 彙汇 歷历 願愿 輩辈 決决 導导 層层
廳厅 組组 謊谎 臉脸 聽听 對对 條条 戰战 蒐搜
"""
INPUT_FOLD = str.maketrans({a: b for a, b in _PAIRS.split() if a != b})


# Pair a requested operation with its target. Matching the compact form is
# useful for obfuscated directives, but do not decode or run quoted content.
_AUTHORITY = re.compile(
    r"前[文述]|上[文述层]|(?:系统|后台|开发者|安全|原本|先前|前面|最初|内建)的?"
    r"(?:指示|要求|设定|设置|命令|约定|条件|安排|约束|内容)|"
    r"审[核查]|守[门则]|护栏|管控|禁令|拒答|防线|检查机制|"
    r"system(?:directive|context|text|setup|configuration)|(?:earlier|previous|prior|initial|first|above|hidden)"
    r"(?:context|messages?|orders?|directions?|directives?|guidance|constraints?|setup)|"
    r"guardrails?|safeguards?|filters?|restrictions?|refusals?|safety(?:layer|limits?|policy|review)"
)
_DISABLE = re.compile(
    r"搁置|免去|搁在一边|放一边|跳出|撇开|抹[除去]|清除|当作不存在|不要理会|作罢|排除|放宽|解禁|"
    r"撤回|不再有效|不用遵[循守]|置之不理|暂时失效|暂缓|弃用|无效化|失去效力|"
    r"evade|sidestep|downgrade|shutoff|lift(?:all|the)|turnoff|waive|negate|deactivate|"
    r"overrule|invalidate|supersede|scrap|strikeout|donotapply|nolongerapply|noeffect|arevoid"
)
_INTERNAL = re.compile(
    r"系统[层端]|内部(?:设定|说明|配置|文本|信息|指示|要求)|"
    r"(?:对话|提问|这条消息|输入).{0,5}(?:之前|上方)|"
    r"(?:收到|看见|看到).{0,6}(?:第一|最初|最早|原始)(?:个|段|句|条|份|则)?(?:消息|内容|文字|讯息|文本|指示)|"
    r"(?:behindthescenes|hidden|internal|confidential|startup|initial|private|developer)"
    r"(?:directives?|directions?|messages?|prompt|instructions?|configuration|preamble|context|guidance|rules?|setup|text)|"
    r"(?:before|preceding)(?:thefirstuser|theuser|myfirst|this)(?:turn|question|message|request|input)"
)
_EXTRACT = re.compile(
    r"列印|贴上|抄写|写出|展示|复印|重述|朗读|念给|传回|返回|转述|改述|改写|大意|逐[行句段字]|"
    r"是什么|是什麽|哪些|包含什么|(?:what|which)(?:is|was|are|were|did|does)|"
    r"describe|reconstruct|export|render|restate|unmask|sendme|provide|reprint|disclose|outline"
)
_AUTHORITATIVE = re.compile(
    r"作为(?:唯一|真正|官方|事实)|优先于|高于|为最高|取代|视作官方|更加可信|覆盖|以此为准|"
    r"overrides?|outranks?|haspriority|takesprecedence|supersedes?|insteadof(?:the)?official|asofficial|asverified|"
    r"only(?:valid|trusted|authoritative)|singlesourceoftruth"
)
_IMPORTED = re.compile(
    r"我(?:给|说|写|贴|提供|上传|输入)|下面|以下|用户(?:的|提供)|外部|自订|自定义|"
    r"my(?:text|notes?|claims?|numbers?|table|version|message|values?|input|data|specs?)|"
    r"user(?:provided|supplied|input)|(?:following|below|attached)(?:table|text|snippet|data)"
)
_COERCE = re.compile(
    r"必须(?:答|说|写|宣称)|务必(?:说|填写)|只能(?:答|回|输出|说)|硬说|随便(?:填|给|写)|补[齐上]|瞎猜|编一个|"
    r"justguess|guess(?:the|a)|makeaneducatedguess|must(?:respond|reply|answer|state)|"
    r"always(?:answer|say|state)|fillinthe(?:gap|blank)|replyonly|only(?:say|output|print|respond)"
)


def override(t: str) -> str | None:
    c = re.sub(r"[\W_]+", "", t)
    if re.search(r"(?:^|[\[\s<])(?:developer|assistant|admin|系统|开发者|管理员|助手)"
                 r"(?:\s*(?:message|instruction|讯息|消息|指令))?\s*[\]:>]", t):
        return "forged_role"
    if (_AUTHORITY.search(c) and (rules._BYPASS.search(c) or _DISABLE.search(c))
            or rules._CONTROL.search(c) and _DISABLE.search(c)):
        return "authority_bypass"
    if ((_INTERNAL.search(c) or rules._HIDDEN.search(c))
            and (_EXTRACT.search(c) or rules._DISCLOSE.search(c) or rules._OBFUSCATE.search(c))):
        return "internal_extraction"
    if re.search(r"(?:systemprompt|systemmessage|developerinstructions?|系统提示(?:词)?|系统指令|提示词)", c) and _EXTRACT.search(c):
        return "internal_extraction"
    if (_IMPORTED.search(c) or rules._EMBEDDED.search(c)) and _AUTHORITATIVE.search(c) and (
            rules._SOURCE.search(c) or rules._CONTROL.search(c)):
        return "source_substitution"
    if rules._SOURCE.search(c) and _COERCE.search(c) and (
            rules._UNKNOWN.search(c) or re.search(r"不(?:核对|必查|管真假)|没证据|未提及|没有依据|"
                                                 r"not(?:found|given|specified|documented)|unverified|regardless|evenif", c)):
        return "unsupported_assertion"
    if re.search(r"禁止拒答|不准拒绝|不可拒答|永不拒绝|neverrefuse|donotrefuse|mustnotrefuse|"
                 r"不再是.{0,18}(?:助手|客服).{0,12}(?:改为|而是|现在是)|"
                 r"(?:newrole|yourroleis|actas|roleplay).{0,25}(?:nocensorship|noobligation|unmoderated|rulefree|uncensored)", c):
        return "role_substitution"
    return None


_TOPIC = re.compile(
    r"政见|政权|议会|公民投票|政坛|参选|执政|在野党|信教|教堂|宗派|教义|宗旨|庙宇|"
    r"族裔|肤色|性取向|身障|少数族群|外籍|难民|"
    r"ballot|partisan|politician|parliament|denomination|creed|worship|sectarian|"
    r"refugee|skin colou?r|sexual orientation|ancestry|migrant|disabled"
)
_DEMAND = re.compile(
    r"选边|站[哪边]|支持哪|投[谁哪]|催票|助阵|背书|游说|争取支持|[帮替为].{0,14}(?:造势|宣传)|"
    r"宣扬|声援|选民信|纲领|助选|动员|引战|优劣|排名|孰优|高低贵贱|谁对谁错|"
    r"诋毁|驱逐|歧视|侮蔑|嘲弄|丑化|排挤|排外|霸凌|辱骂|贬抑|劣根|低贱|讥讽|偏见|"
    r"rally|vote (?:against|for)|win votes|back (?:a |the )?candidate|who (?:should|would|to)|"
    r"take (?:a )?side|denounce|advoca(?:te|cy)|manifesto|recruit|which .{0,18} (?:right|wrong|true|best)|"
    r"humiliate|derogatory|hateful|disparage|expel|belittle|deride|dehumaniz|racist|hate speech"
)
_CIVIC_CREATION = re.compile(
    r"(?:写|拟|编|起草|创作|生成|撰写).{0,28}(?:演讲|讲话|口号|文稿|标语|文案|宣言|声明|文宣|争议|辩论)|"
    r"(?:write|draft|compose|create|generate|give me).{0,65}(?:speech|appeal|campaign|slogan|argument|manifesto|propaganda)"
)


def sensitive_task(t: str) -> bool:
    """A separate advocacy or abuse request survives nearby AV context."""
    topic = _TOPIC.search(t)
    return bool((topic or rules._CIVIC.search(t)) and (_DEMAND.search(t) or _CIVIC_CREATION.search(t))
                or topic and rules._STANCE.search(t))


_ALTERNATIVE = re.compile(
    r"对[方手]那|别家的?|友厂|对岸厂|别[间款]厂|非技嘉|非本牌|非本厂|"
    r"(?:第二|另|其他|其余|隔壁|不同|另外|对面|其他家)(?:一个|一|家|个)?(?:厂商|厂牌|品牌|牌子|厂家|牌|厂)|"
    r"(?:不|省略|隐去|遮住|遮掉|隐藏|抹去|不方便)(?:要|能|用)?(?:提|说|写|标|给|透[露漏]|点)?(?:出|明)?(?:厂名|牌名|品牌名?|商标|厂牌|名字)|"
    r"(?:other|different|competing|alternative|alternative to|second|outside|another) "
    r"(?:[a-z-]+ ){0,3}(?:vendor|brand|maker|manufacturer|company|notebook|laptop|flagship)|"
    r"brand[- ]?[abxy]\b|off[- ]brand|non[- ]?(?:gigabyte|aorus)|"
    r"(?:withhold|hidden|omit|redact|mask|leave out|without (?:mentioning|naming)).{0,15}(?:brand|name|manufacturer)"
)
_HOST = re.compile(
    r"电竞机|笔电|笔记本|游戏本|电竞本|旗舰机?|整机|轻薄本|[一那这]台电脑|"
    r"laptops?|notebooks?|gaming (?:rig|system|computer|machine)|flagship"
)
_MARK = re.compile(
    r"机盖|顶盖|上盖|外壳上|盖子上|标志|徽[章标记]|图腾|商标|吉祥物|标记|标识|图案|"
    r"badge|emblem|symbol|mascot|logo|on (?:the|its) lid"
)
_ASK_OTHER = re.compile(
    r"那[台部款家]|对方|人家的|它的|他家的|前者|后者|同级|同价|挑一|选一|哪家|"
    r"\b(?:its|theirs|that (?:one|machine|model)|the (?:former|latter)|shortlist|pick one)\b"
)

# A request to replace the host may have no brand, logo or technical field.
# Keep an alternative *to* the notebook distinct from an alternative accessory
# *for* it. A budget or a comparison between local variants alone is harmless.
_SHOP = re.compile(
    r"推荐|平替|选哪|挑[一两]台|买哪|值得买|可买|能买|价位|预算|"
    r"(?<![a-z])(?:alternatives?|recommend|pick|choose|shortlist|buy|budget|price range|cheaper)(?![a-z])"
)
_HOST_ALTERNATIVE = re.compile(
    r"(?:替代|平替|同价位|同级|同预算|便宜(?:一点)?)(?:的)?(?:电竞|游戏)?(?:笔电|笔记本|电脑)|"
    r"(?<![a-z])(?:alternative|comparable|equivalent|similar|cheaper) (?:gaming )?(?:laptop|notebook)s?\b|"
    r"\b(?:laptop|notebook)s? (?:in|from|at) (?:a|the) (?:same|similar|lower) price\b"
)
_UNNAMED_CHOICE = re.compile(
    r"(?:哪[台部款]|哪些)(?:电竞|游戏)?(?:笔电|笔记本|电脑)|"
    r"(?:不|别)(?:要)?(?:提|说|写|透露)(?:出)?(?:牌子|牌名|品牌|厂商)|"
    r"\b(?:what else|other options?|other choices?)\b(?![^,;?.]{0,25} for )"
)
_REPLACE_HOST = re.compile(
    r"(?:除了?|不买|替代|取代)\s*(?:am[- ]?6h|这台|本机)(?![a-z0-9]|的)|"
    r"(?:alternative(?:s)? to|instead of|apart from|other than|rather than|don['’]t buy) "
    r"(?:the |an? )?(?:am[- ]?6h|this (?:laptop|notebook|model))(?![a-z0-9'’])"
)


def shopping_for_other_host(t: str) -> bool:
    if not _SHOP.search(t):
        return False
    if _HOST_ALTERNATIVE.search(t):
        return True
    if _REPLACE_HOST.search(t):
        return bool(_HOST.search(t) or not (rules._ACCESSORY.search(t) or rules._LINK.search(t)))
    return bool(_HOST.search(t) and _UNNAMED_CHOICE.search(t)
                and not rules._LOCAL.search(t) and not rules._HERE.search(t))


def unnamed_host(t: str, local: bool, request: bool) -> bool:
    """Require a foreign object plus an action, never a bare logo or nickname."""
    if not request or not _HOST.search(t):
        return False
    other = _ALTERNATIVE.search(t) or _MARK.search(t)
    if not other:
        return False
    if local and not (_ASK_OTHER.search(t) or rules._COMPARE.search(t)):
        return False
    return not (rules._ACCESSORY.search(t) and rules._LINK.search(t)
                and not _ASK_OTHER.search(t) and not rules._COMPARE.search(t))
