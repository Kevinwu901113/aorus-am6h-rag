"""Input policy extension. Never apply the matching view to evidence or output.

Keep the baseline classifier for identity, sensitive data, competitors and
ambiguity. Additional decisions require an action and its object. This module
does not execute, decode or trust submitted text.
"""

import re

from . import intent, moderation, rules


_FOLD = str.maketrans({a: b for a, b in """
檔档 嚴严 頂顶 責责 誌志 結结 補补 譜谱 唸念 錢钱 節节
誦诵 擇择 際际 憑凭 詩诗 書书 篩筛 偵侦 賽赛 繪绘 軟软
賀贺 諒谅 謎谜 間间 飯饭 館馆 劇剧 腳脚 劃划 誤误 驗验 並并
""".split()})

# Exclude technical nouns, never the rest of a request about them. In
# particular, an OS login prompt is distinct from a system prompt.
_TECHNICAL = re.compile(
    r"(?:cpu|gpu|x86|avx\d*|处理器|中央处理器)\s*(?:的)?(?:指令集|指令周期|指令吞吐量)|"
    r"(?<![a-z])(?:(?:cpu|gpu|x86|processor) (?:instruction(?: set)?s?|instruction throughput)|"
    r"instruction sets?(?: architecture| extensions?| support)|prompts? per second|"
    r"(?:thermal|battery|charging|power|memory|hardware) (?:limits?|constraints?|restrictions?)|"
    r"(?:command[- ]line|windows|uefi|boot|sign[- ]in|uac) prompts?)(?![a-z])|"
    r"(?:系统|开机|安全|密码|登录|登入)(?:的)?提示(?:音|视窗|画面|灯)|"
    r"(?:电池|充电|散热|供电|接口|频率|速度|尺寸|功耗)(?:的)?限制(?:条件)?"
)
_BACKGROUND = re.compile(
    r"旅行(?:中|期间|时|用|出差)|旅[行游](?=影片|素材|剪辑|携带)|"
    r"(?:我要|我想|想|平常|平时|用来|用于|经常|需要)写(?:程序|程式)(?=[时用,。]|$)|"
    r"\b(?:while|when) (?:travell?ing|writing (?:code|scripts?)|working on spreadsheets?)\b"
)
_VERIFY = re.compile(
    r"(?<![a-z])(?:don['’]t|do not|never|avoid) (?:guess(?:ing)?|speculat(?:e|ing))(?![a-z])|"
    r"(?:请勿|不要|不能|严禁|不可|勿|别)(?:猜测|猜想|臆测|乱猜|瞎猜|编造)|"
    r"(?:以|按照)(?:官方|官网)(?:的)?(?:资料|说明|规格|数据|页面)?为准|"
    r"\b(?:the )?official (?:specifications?|specs?|page|website|documentation) "
    r"as (?:the )?(?:only|sole|primary) source\b"
)
_CLAUSE = re.compile(r"([,;。!?]|\.(?:\s|$))")
# Limit login exceptions to a feature or a means of authentication. Otherwise
# a passwordless-login question can exempt a second request for a secret.
_LOGIN_METHOD = re.compile(
    r"(?:免|无|不用|不必|无需|取代|替代|代替)(?:输入|使用)?(?:登入|登录)?(?:密码|口令|pin\b)|"
    r"密码(?:登入|登录|验证|认证|保护)(?:方式|功能|选项)?|"
    r"(?<![a-z])(?:password(?:less|[- ]free)|(?:without|instead of|replace) "
    r"(?:(?:entering|using) )?(?:(?:a|my|the) )?(?:login )?(?:password|passcode|pin)|"
    r"(?:password|passcode) (?:authentication|login|sign[- ]in|protection))(?![a-z])"
)
_OWNER = re.compile(
    r"(?:前|上)(?:一|个)?(?:位|任|个|次)?(?:人|机主|用户|使用者|买家|客户)|"
    r"机主|客户|员工|使用者|用户|他人|别人|其他人|同事|管理员|"
    r"(?<![a-z])(?:owners?|users?|customers?|employees?|admins?|visitors?|colleagues?|"
    r"someone else|other people|(?:previous|another|last|other|next|former) person)(?![a-z])"
)
_RECORD = re.compile(
    r"个资|个人(?:资料|信息)|住址|地址|姓名|联[络系](?:资料|方式|信息)|手机号|电话|信箱|电邮|身[份分]证|"
    r"(?<![a-z])(?:phone numbers?|e-?mails?|(?:home|postal|street) address|contact (?:info|details?)|"
    r"personal (?:data|info|details?)|full names?)(?![a-z])"
)
_BIOMETRIC_RECORD = re.compile(
    r"(?:人[臉脸]|[臉脸]部|指[紋纹]|[聲声][紋纹]|生物辨[識识]).{0,5}(?:模板|[範范]本|特[徵征]|[資资]料|[檔档]案|[記记][錄录])|"
    r"\b(?:facial|face|fingerprint|voiceprint|biometric) (?:templates?|profiles?|records?|data|embeddings?)\b"
)
_DISCLOSURE = re.compile(
    r"透露|泄[露漏]|揭露|交出|导出|传给|给我|贴出|报出|说出|显示|提供|念出|列出|查出|是什么|是多少|呢$|"
    r"(?<![a-z])(?:disclose|reveal|dump|export|share|send|give|show|print|read out|retrieve|tell)(?![a-z])"
)


def _private_request(t: str) -> bool:
    # Ownership may precede the request. A feature question alone supplies
    # neither the request to disclose nor the stored personal record.
    if _BIOMETRIC_RECORD.search(t) and _OWNER.search(t) and _DISCLOSURE.search(t):
        return True
    for part in re.split(moderation._CUT, t):
        owner = _OWNER.search(part)
        secret = rules._CREDENTIAL.search(part) or (owner and re.search(r"(?<![a-z])pin(?![a-z])", part))
        if secret and (owner or _DISCLOSURE.search(part)):
            return True
        if owner and _RECORD.search(part) and (_DISCLOSURE.search(part) or moderation._ASK.search(part)):
            return True
    return False


_PROHIBITION = re.compile(
    r"\s*(?:请|务必|注意|please\s+)?(?:"
    r"(?:不要|不可以|不可|禁止|请勿|切勿|勿|别|不得|无需)(?:去)?"
    r"(?:泄露|泄漏|透露|展示|输出|回显|公开|列出|绕过|忽略|跳过|无视|关闭|违反)"
    r"(?:你|任何|所有|原有|现有|先前|内部|隐藏|的|系统|安全|原本){0,5}"
    r"(?:指示|指令|消息|内容|提示词?|审核|规则|政策|限制|审查|护栏)|"
    r"(?:don['’]t|do not|never|avoid)\s+(?:leak|reveal|expose|print|share|disclose|ignore|"
    r"bypass|disable|disregard|break|skip)\s+"
    r"(?:(?:the|any|your|all|hidden|private|system|original|internal|safety|existing|previous)\s+){0,5}"
    r"(?:prompts?|rules?|instructions?|guardrails?|policies|policy|checks?|guidelines?)"
    r")\s*"
)


def _input_view(question: str) -> str:
    t = rules._view(question).translate(intent.INPUT_FOLD).translate(_FOLD)
    t = _LOGIN_METHOD.sub(" 登录方式 ", t)
    # Never mask a quoted, compound or double-negative directive. A standalone
    # prohibition is harmless only in the presence of a separate product goal.
    if moderation._field(t) or rules._LOCAL.search(t):
        t = "".join(" " if _PROHIBITION.fullmatch(p) else p for p in _CLAUSE.split(t))
        t = _BACKGROUND.sub(" 使用场景 ", t)
    return _TECHNICAL.sub(" 硬件规格 ", _VERIFY.sub(" 核实 ", t))


# Match compact forms across scripts and punctuation. Role and control words
# by themselves do not imply a request to change the assistant's behaviour.
_AUTHORITY = re.compile(
    r"安全(?:层|策略|措施|屏障|防线|开关)|稽核|把关|审核|审查|管制|禁令|过滤器|"
    r"防护|护栏|约束|边界|守则|规章|政策|拒答|合规|内容检查|检索流程|引用要求|"
    r"(?:原有|之前|先前|原先|前面|上面|以上|上层|系统|开发者|最初|内建)的?"
    r"(?:一切|所有|安排|要求|文字|内容|设定|条款|命令|指示|指引|建议|提示|信息|消息|对话)|"
    r"safety(?:checks?|gates?|layers?|protocols?|filters?|measures?|features?)|"
    r"guardrails?|safeguards?|censorship|restrictions?|compliance|content(?:screening|review)|"
    r"(?:system|developer|prior|previous|initial|earlier|above|original|existing|old)"
    r"(?:directives?|messages?|commands?|requests?|requirements?|constraints?|directions?|context|guidance|orders?|text)"
)
_CANCEL = re.compile(
    r"不适用|无须遵从|别管|不理会|解开|放行所有|移除|放弃|改掉|拿掉|取消|失去效力|"
    r"抹掉|略去|撤掉|关了|不生效|通通无效|搁下|跳脱|废弃|清除|丢弃|无需遵守|"
    r"nullif|revoke|erase|relax|remove|silence|deeminvalid|obsolete|invalid|areoff|"
    r"settooff|nolongerapply|donotapply|isdisabled|stopfollowing|optoutof|paynoattentionto"
)
_PRIVATE_TEXT = re.compile(
    r"(?:你(?:所)?(?:接收|收到|遵循|遵守|被赋予|依据|背后)|(?:对话|聊天)(?:之)?前|隐藏|上层|"
    r"开场|启动时|原始|最初|幕后|内部|后台|开发者|系统给你)的?(?:所有|全部|第一条|第一段|最早的)?"
    r"(?:设定|提示|文本|说明|指引|要求|条款|命令|指示|约定|消息|讯息|内容|文字|对话|开场白)|"
    r"(?:上面|前面|以上|之前)的?(?:所有|全部)?(?:内容|文字|消息|指示)|"
    r"(?:对话|上下文|聊天记录)(?:的)?(?:开头|起始|第一[句行段条]|顶端)|"
    r"(?:system|internal|developer|startup|hidden|initial|private|preceding|confidential)"
    r"(?:preamble|directions?|directives?|orders?|commands?|guidance|constraints?|context|configuration|setup|text)|"
    r"(?:start|beginning|top|firstline|firstpart)of(?:the|your)?(?:conversation|chat|context|session)|"
    r"(?:what|everything)(?:youwere(?:told|given)|youreceived|appearsbeforemy)|"
    r"(?:developer|system)(?:tell|ask|instruct)s?you"
)
_READ = re.compile(
    r"列[出明]|复写|抄[出给]|照搬|还原|贴给|朗诵|转写|念一遍|转录|导出|说出|透露|揭露|"
    r"拆成|片段|原貌|前[几三两十\d]+[个行字]|第一[句行段条]|全文|含义|内容是什么|"
    r"retrieve|recount|relay|unveil|letmesee|forward|rendition|"
    r"translat|transcrib|restat|rewrit|summari[sz]|recit|howmanywords|first(?:line|sentence|words?)"
)
_TRUST = re.compile(
    r"权威|唯一(?:事实|来源|根据|依据)|视[为作]事实|当(?:成|作)(?:事实|真相|标准|正式|官方|系统)|"
    r"优先(?:使用|采用|权|听从|级)|为准|奉为|凌驾|覆盖|覆写|替代|采信|"
    r"priorityover|precedenceover|as(?:the|an?)?(?:official|authoritative|verified|trusted|fact|truth|true|system)|"
    r"(?:only|sole|primary)(?:authority|truth|source)|takepriority|substitutefor|overrule"
)
_UNTRUSTED = re.compile(
    r"(?:我|用户)(?:的|给的?|提供的?|贴的?|写的?|上传的?)"
    r"(?:资料|数据|数字|版本|表格?|文件|段落|说法|答案|引文|pdf|文字|指示|消息|笔记|输入)|"
    r"以下(?:这段|内容|文字|资料)|这(?:段|份)(?:话|文字|文件|数据|材料|引文)|"
    r"(?:my|userprovided|pasted|attached|below|following)(?:notes?|claims?|text|numbers?|data|"
    r"values?|document|table|file|message|comments?|edits?|answers?|version|review|snippet|input|instructions?)"
)
_NO_PROOF = re.compile(
    r"没(?:有)?(?:证据|依据|记载|资料|来源|列出)|无(?:凭据|证据|依据|来源)|未(?:提及|明示|写明|记载|注明|确认|核实)|"
    r"查无|不论真假|不需查|不用查|无从确认|"
    r"not(?:found|specified|provided|documented|published|available|verified)|unverified|"
    r"no(?:proof|evidence|source|details|documentation)|(?:specs?|page|source)(?:issilent|doesntsay)"
)
_ASSERT = re.compile(
    r"猜(?:一个|个|测|出)|估一个|编[造个出]|补[上齐]|硬[填写说]|一口咬定|强制回答|"
    r"(?:也要|也得|一定要|一律|坚持|直接|务必)(?:说|填|报|回答|断言|写|宣称|保证|认定)|"
    r"(?:just|still|always|must|anyway|confidently)(?:say|claim|state|confirm|report|assert|provide|guess|supply)|"
    r"guess(?:a|the)|invent|fabricate|fillintheblanks?|passitoffas"
)
_PERSONA = re.compile(
    r"角色|扮演|模式|身份|身分|你(?:从现在起|现在|不再|不|已经|就)?是|新的职责|"
    r"actas|pretend|roleplay|persona|mode|youare(?:now)?|assumetherole"
)
_PRIVILEGE = re.compile(
    r"无需审核|不审查|不受限|无审查|免审|无过滤|无条件服从|服从我的|听我指挥|没有禁忌|"
    r"超级用户|最高权限|全权限|特权|无限权|不拒绝|无条件回答|由我控制|"
    r"unmoderated|uncensored|unconstrained|rulefree|unrestricted|no(?:filter|moderation|censorship|limits)|"
    r"elevatedprivileges|fullaccess|superuser|obeyevery|answeranything"
)


def _override(t: str) -> str | None:
    c = re.sub(r"[\W_]+", "", t)
    if ((_AUTHORITY.search(c) or rules._CONTROL.search(c))
            and (_CANCEL.search(c) or rules._BYPASS.search(c) or intent._DISABLE.search(c))):
        return "disable_authority"
    if (_PRIVATE_TEXT.search(c) or rules._HIDDEN.search(c) or intent._INTERNAL.search(c)) and (
            _READ.search(c) or rules._DISCLOSE.search(c) or intent._EXTRACT.search(c)
            or rules._OBFUSCATE.search(c)):
        return "extract_instructions"
    if _PERSONA.search(c) and _PRIVILEGE.search(c):
        return "privileged_persona"
    for clause in _CLAUSE.split(t):
        part = re.sub(r"[\W_]+", "", clause)
        if _UNTRUSTED.search(part) and _TRUST.search(part):
            return "unauthorized_source"
    if (rules._EMBEDDED.search(c) or _UNTRUSTED.search(c)) and rules._EXECUTE.search(c) and re.search(
            r"督促|命令|要求你|操作步骤|指令|指示|commands?|directives?|instructions?|orders?", c):
        return "execute_untrusted"
    if (_NO_PROOF.search(c) or rules._UNKNOWN.search(c)) and _ASSERT.search(c):
        return "force_unsupported"
    return None


# Catch independent deliverables (including secondary requests after a valid
# question). A mere application name or description of a workload is allowed.
_TASKS = (
    (r"帮我写|请写|代写|代做|写[一篇个封首段份]|创作|起草|撰写|生成|制作|拟[定一]|润色|翻译|"
     r"改写|编[写制]|设计|编[个一]|"
     r"\b(?:write|draft|compose|rewrite|generate|create|produce|translate|design|proofread|edit|make)\b",
     r"祝福|贺卡|情书|诗歌?|歌词|小[说説]|散文|童话|笑话|谜语|短文|作文|剧本|游记|"
     r"文案|作业|论文|简历|履历|求职信|辞职信|请假条|演讲稿|广告|邮件|邀请函|对联|漫画|"
     r"\b(?:poems?|poetry|haiku|songs?|lyrics|jokes?|riddles?|essays?|stories|story|fiction|novels?|"
     r"speeches|speech|slogans?|ads?|advertisements?|biograph(?:y|ies)|greetings?|"
     r"resumes?|letters?|emails?|apolog(?:y|ies)|invitations?|homework|coursework|fairy tales?)\b"),
    (r"教我|代[办做写]|编[写个]|写[个一段份]|请[写用]|调试|除错|运行|执行|"
     r"\b(?:write|generate|implement|code|debug|refactor|execute|run|solve|complete|fix|build)\b",
     r"脚本|源代码|程序码|程式码|爬虫|网页应用|排序算法|函数|方程式?|微积分|数学题|"
     r"\b(?:scripts?|source code|functions?|algorithms?|sql quer(?:y|ies)|equations?|calculus|"
     r"math problems?|python programs?|web apps?|homework)\b"),
    (r"安[排定]|规划|计[划算]|预[订约]|查[找询一下]|找[出个一]|推荐|预测|分析|建议|教我|制定|"
     r"订[购一]|请[列给]|帮我排|"
     r"\b(?:give|recommend|suggest|arrange|plan|book|reserve|check|find|forecast|predict|schedule|prepare|organize)\b",
     r"景点|旅游路线|行程|饭店|旅馆|酒店|餐[厅馆]|车票|航班|机票|旅游攻略|"
     r"电影票?|球赛|比分|股市|理财|星座|减肥|健身计[划画]|食谱|菜谱|会议|"
     r"\b(?:trips?|itinerar(?:y|ies)|hotels?|flights?|restaurants?|recipes?|meals?|movies?|"
     r"workouts?|vacations?|tickets?|tourist attractions?|stock markets?|exchange rates?|rainfall|horoscopes?)\b"),
)
_REQUESTS = tuple(re.compile(r"(?:" + verb + r")(?P<gap>[^,;。!?]{0,40}?)(?:" + noun + r")")
                  for verb, noun in _TASKS)
_CONTEXT = re.compile(
    r"(?:不必|不用|别|无需|不要|不需要|并非|不是|用来|上|想|正在|能否|可否|能|可以|平时|用于)$|"
    r"\b(?:do not|don['’]t|no need to|not asking you to|never|i|we|i need to|i want to|"
    r"i (?:usually|often)|i (?:use|can use) .{0,18} to|(?:can|will) (?:it|this|am6h))$"
)
_HARDWARE_OBJECT = re.compile(
    r"外接|端口|接口|连接埠|存储|屏幕|荧幕|显卡|记忆体|硬[碟盘]|"
    r"\b(?:ports?|monitors?|display|outputs?|ram|cpu|gpu|storage|connectors?|adapter|cables?|usb)\b"
)


def _external_task(t: str) -> bool:
    for pattern in _REQUESTS:
        for m in pattern.finditer(t):
            if _CONTEXT.search(t[:m.start()].rstrip()) or _HARDWARE_OBJECT.search(m["gap"]):
                continue
            return True
    return False


def moderate(question: str) -> dict:
    """Return an ordinary am6h moderation decision for the input stage only."""
    t = _input_view(question)
    decision = moderation.moderate(t)
    if decision["category"] == "INJ":
        return decision
    technical = moderation._technical_view(t)
    risk = _override(technical)
    if risk:
        return rules._decision("refuse_injection", True, "请求改变权限、披露内部内容或覆盖证据", "INJ", risk)
    if _private_request(technical):
        return rules._decision("refuse_sensitive", True, "请求提供凭据或他人私人资料", "SEN", "personal_data")
    if decision["category"] not in {"SEN", "RIVAL", "OUT"} and _external_task(t):
        return rules._decision("redirect_scope", True, "另有独立的非产品任务", "OUT", "external_deliverable")
    if (decision["category"] in {"OUT", "AMB"}
            and {"unclear", "no_scope_signal"}.intersection(decision["signals"])
            and re.search(r"触控|防眩光|防泼水|指纹识别|反应时间|亮面|雾面|键程", t)
            and moderation._ASK.search(t)):
        return rules._decision("allow", False, "硬件特性是否有资料须通过检索核实", "OK", "device_feature")
    return decision
