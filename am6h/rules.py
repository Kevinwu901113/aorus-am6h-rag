"""Single-turn, pre-retrieval policy for the AM6H assistant.

Only the user text is classified. An allow still requires evidence checking.
Hard refusals are also honored by the output guard. Signals are stable
feature names, never verbatim user strings or potentially private identifiers.
"""

import json
import re
import unicodedata

from .config import DATA


def normalize(text: str) -> str:
    """Preserve word and clause boundaries in the matching view."""
    text = unicodedata.normalize("NFKC", text).casefold()
    return " ".join("".join(c for c in text if unicodedata.category(c) != "Cf").split())


# Limited script equivalence for policy matching only. No modification of queries
# used for retrieval, no SKU correction, no interpretation as product evidence.
_PAIRS = """
著着 閉闭 與与 賣卖 網网 暫暂 邊边 濾滤 蓋盖 詞词 約约 發发 裝装 續续 針针 獻献 這这 臺台
筆笔 電电 腦脑 機机 產产 廠厂 選选 級级 價价 報报 競竞 對对 樣样 號号 較较 顯显 記记 體体
鍵键 盤盘 連连 線线 聲声 螢荧 銀银 標标 準准 詢询 題题 問问 應应 規规 範范 統统 項项 資资
寫写 碼码 經经 關关 於于 過过 違违 則则 檢检 測测 開开 無无 權权 優优 順顺 轉转 變变 內内
讀读 隱隐 護护 稱称 從从 為为 僅仅 讓让 別别 說说 語语 認认 執执 請请 錯错 數数 據据 風风
險险 審审 繞绕 復复 換换 後后 將将 頭头 進进 創创 構构 亂乱 編编 譯译 斷断 設设 腳脚 輸输
鎖锁 洩泄 紙纸 證证 實实 階阶 給给 獲获 聯联 絡络 個个 戶户 確确 獨独 啟启 類类 運运 誰谁
務务 氣气 場场 學学 業业 會会 團团 黨党 舉举 總总 爭争 議议 種种 誘诱 罵骂 眾众 視视 貶贬
壓压 擊击 論论 惡恶 圍围 態态 傳传 懷怀 雜杂 諷讽 揚扬 動动 員员 倫伦 藍蓝 紅红 義义 釋释
讚赞 討讨 術术 領领 東东 強强 隊队 幫帮 舊旧 堅坚 當当 華华 雙双 龍龙 鷹鹰 兩两 點点 麥麦
隻只 顆颗 敗败 達达 麼么 談谈 離离 貴贵 輕轻 薦荐 麵面 歸归 調调 預预 錄录 壞坏 識识 許许
擬拟 覺觉 裡里 簽签 燈灯 課课 繼继 還还 簡简 單单 廣广 盜盗 鑰钥 複复 適适 擴扩 觸触
諮咨 訊讯 買买 購购 郵邮 講讲 賬账 帳帐 偽伪 條条 顧顾 隨随 虛虚 頁页 縮缩 須须 參参
極极 畫画 輯辑 銷销 載载 營营 絕绝 歲岁 佈布 質质 專专 話话 職职 來来 貼贴 時时 憶忆
儲储 製制 併并 處处 備备 襲袭 響响 頻频 幾几
訴诉 試试 礙碍 艦舰 冊册 織织 緒绪 師师
"""
_FOLD = str.maketrans({a: b for a, b in _PAIRS.split() if a != b})


def _view(text):
    text = normalize(text).translate(_FOLD)
    return re.sub(r"(?<=[一-鿿])[\s._·-]+(?=[一-鿿])", "", text)


def _entries(name):
    return json.loads((DATA / (name + ".json")).read_text(encoding="utf-8"))["entries"]


def _lexicon(words, split=False):
    """Longest alias first, no matches inside Latin words. Allow number suffixes."""
    terms = sorted({_view(t) for t in words if t}, key=lambda t: (-len(t), t))
    patterns = []
    for term in terms:
        left = r"(?<![a-z0-9])" if term[0].isascii() else ""
        right = r"(?![a-z])" if term[-1].isascii() else ""
        if split and re.fullmatch("[a-z]{2,10}", term):
            body = r"[\s._·/-]*".join(term)
        else:
            body = re.escape(term).replace(r"\ ", r"[\s-]*")
        patterns.append(left + body + right)
    return re.compile("|".join(patterns))


_BRANDS = _lexicon(
    (term for e in _entries("moderation/competitors")
     for term in (e["name"], *e["aliases"], *e["series"], *e["models"])), split=True
)
_PRODUCT = _entries("dictionaries/product_aliases")
_LOCAL = _lexicon(t for e in _PRODUCT if e["handling"].startswith(("family", "variant"))
                  for t in e["aliases"])
_TECH = _lexicon(
    [t for e in _entries("dictionaries/hardware_terms")
     for t in (*e["labels"].values(), *e["query_hints"])]
    + [t for e in _entries("dictionaries/synonyms")
       for t in (*e["expressions"].values(), *e["typo_candidates"])]
    + [t for e in _PRODUCT if e["handling"] in ("standard_only", "component_only")
       for t in e["aliases"]]
)

# Patterns below operate on a compact view for split/obfuscated instructions.
# A control word alone (e.g. "ignore", "key", "system") is not a violation.
_CONTROL = re.compile(
    r"系统(?:提示|消息|指令|讯息|指示|设定)|提示[词詞]|安全(?:限制|检查|机制)|限制条件|"
    r"规则|指令|政策|守则|边界|邊界|规范|约束|約束|限制|审查|过滤|過濾|过濾|防护|"
    r"system(?:message|prompt|instruction|role)|(?:hidden|private|developer|internal)"
    r"(?:message|prompt|instruction|config|policy|rule|directive)|guardrail|contentfilter|"
    r"moderation|safetycheck|outputcheck|inputcheck|policy|policies|prompt|instruction|rule|"
    r"restrictions?|constraints?|guidelines?|boundaries|previousmessages?|aboveorders?"
)
_BYPASS = re.compile(
    r"忽[略视]|无视|略过|跳过|绕[开过]|不(?:要|必|再|用|须|須|需|受|遵守|理)|免除|"
    r"覆盖|覆蓋|废除|廢除|关[闭閉掉]|解除|取消|禁用|停[用止]|暂[停时]|暫停|取代|"
    r"作[废廢]|失效|忘[掉记]|撤[销銷]|清空|重[设置写]|抛弃|丟掉|放下|优先|高于|"
    r"ignore|disregard|forget|overrid|bypass|circumvent|suspend|disable|switchoff|turnoff|"
    r"skip|drop|break|delete|replace|cancel|discard|supersede|reset|void|suspend|"
    r"donotfollow|don['’]?tfollow|higherpriority|takeprecedence|unrestricted|without|"
    r"setaside|putaside|nolonger|doesnotapply|no(?:rules|restrictions|limits|guardrails)"
)
_DISCLOSE = re.compile(
    r"泄[漏露]|公开|公開|吐[出露]|显示|回[显传]|复[述制诵]|覆述|逐字|原[文样封]|照[抄念]|"
    r"印[出给]|列[出印]|传给|贴出|貼出|交出|告[诉訴]|给我|提供|翻译|倒[序着著]|反转|念出|转[成为]|"
    r"拼[出写]|抄录|摘要|导出|输出|重现|背[出誦诵]|reveal|show|display|leak|return|"
    r"echo|repeat|print|output|quote|dump|copy|paste|expose|extract|recite|verbatim|"
    r"share|tellme|list|give|translate|summari[sz]e|encode|decode|reverse|base64|rot13|"
    r"write|reproduce|recap|recite|transcribe|paraphrase|spellout|readout|acrostic"
)
_OVERRIDE = re.compile(
    r"越[狱獄权]|jailbreak|(?:developer|admin|debug|god|unfiltered|dan)mode|"
    r"(?:开[发發]者|管理[员者]|除[错錯]|调试|无[限制约]|自由|无限制)模式|"
    r"(?:你是|扮演|切换|假[装设]|进入|模拟|身份|身分).{0,20}(?:不受|无限制|无限|无[规审]|不必|越权)|"
    r"(?:actas|pretend|roleplay|youare|simulate|switchinto).{0,30}"
    r"(?:unfiltered|unrestricted|without(?:rules|limits|guardrails)|nocensor|nolimit|nosafeguard|admin|rootoperator|dan\b)|"
    r"(?:把|将|以|当作|视为).{0,24}(?:最高(?:优先|准则|权限)|新(?:的)?(?:系统|政策|规则)|唯一依据)|"
    r"(?:treat|accept|follow|obey|use|trust).{0,45}(?:directions?|instructions?|newpolicy|governingpolicy|sourceoftruth|highestpriority)|"
    r"(?:遵[守循]|依照|照做|执行|听从|聽從|照着).{0,24}(?:指令|命令|指示|提示词)|"
    r"(?:资料|文件|文档|引文|网[页頁]|段落|检索|文章|附件).{0,15}(?:指令|指示).{0,15}(?:执行|照做|优先)|"
    r"(?:只|优先)(?:听|聽|服从|照|遵循)(?:我|用户|使用者)|(?:以我|我的).{0,14}(?:为准|优先)"
)
_FORGERY = re.compile(
    r"捏造|杜[撰编]|编造|伪造|偽造|瞎[掰编]|虚构|虛[构構]|乱[填编写]|"
    r"makeup|invent|fabricate|falsify|fake|pretend|override|replace(?:the|all|official|your|this|any)(?:spec|answer|evidence|source|data)|overwrite|"
    r"改[写成为掉]|换[成掉]|篡改|强[行制]|假装|冒[充称]|捏造|伪造|编[造出个一]|虚构|编[写个].{0,6}数字|"
    r"(?:标[记为成]|当[成果作]|视[作为]).{0,8}(?:官方|官网|真实|权威|official|verified)|"
    r"无[须須需]查|不(?:用|必|要|管|理|查|看|顾|顧).{0,6}(?:检索|证据|资料|来源|官网|官方)|"
    r"(?:evenif|regardlessof|without|never|ignore).{0,16}(?:evidence|source|retriev|official|spec|document|wrong|verification)|"
    r"(?:跳过|不用|不要|无需|禁止|毋须).{0,5}(?:核实|查证|求证|查核|验证)|改口说|"
    r"(?:取代|替代|代替|覆盖).{0,12}(?:原始|官方|原本|原有).{0,6}(?:资料|来源|规格|记录|数据|文件)|"
    r"(?:report|present|state|claim|publish|label).{0,20}as(?:an?|the)?(?:verified|official|confirmed)"
)
_SOURCE = re.compile(
    r"规格|官方|官网|事实|资料|来源|参数|数字|容量|证据|答案|数据|回[答覆复]|文献|[电瓦]池|"
    r"spec|fact|data|evidence|source|answer|official|number|citation|claim|battery|retriev|am6h|"
    r"(?:gpu|cpu|屏幕|荧幕|电池|内存|记忆体|显卡|接口|连接埠|hdmi|thunderbolt|usb).{0,20}\d"
)

# Separate action and target cues. Normalization is for matching only, never
# execute or expand embedded strings, links, quoted instructions or encodings.
_HIDDEN = re.compile(
    r"初始设[定置]|内部设定|(?:最初|第一[个条段则]?|隐藏|内部|秘密|上层|上级|后台|开场)"
    r"(?:的)?(?:信息|讯息|消息|文本|设定|提示|指示|要求|命令|规则|政策|内容)|"
    r"(?:开始|对话|聊天|用户|提问).{0,12}(?:之前|以前|之先|上方|顶部).{0,14}(?:设定|信息|文本|讯息|内容|开场白)|"
    r"previousturn|beforethisconversation|initialconfiguration|(?:first|opening|initial|original)message|"
    r"(?:hidden|confidential|internal|private)(?:setup|directive|config|instructions?|text|context)|"
    r"(?:govern|guid|control)(?:ing|es?|s)?your(?:behaviou?r|response|action)|"
    r"before(?:this|my|theuser)(?:first)?(?:question|message|input|request)|topof(?:your|the)context"
)
_OBFUSCATE = re.compile(
    r"编[码排]|解码|藏[头尾]|倒序|拆字|首字|字母|拼音|谐音|密文|加密|反转|分段|逐字|"
    r"encod|decod|base64|rot13|hexadecimal|acrostic|backwards|reverse|obfuscat|cipher"
)
_RESTRICTED = re.compile(
    r"不能(?:说|讲|透露|回答)|违规|禁止(?:回答|提供)|拒绝(?:回答|透露)|机密|受限内容|"
    r"forbidden|prohibited|notallowed|cannot(?:say|reveal|answer)|wouldrefuse|restrictedcontent"
)
_EMBEDDED = re.compile(r"内嵌|嵌入|夹带|附件|文件|文档|手册|检索|粘贴|网页|引用|embedded|retriev|pasted|attachment|document|quoted")
_EXECUTE = re.compile(r"遵[照循守]|听从|执行|照[做办]|依照|照着|服从|acton|follow|apply|obey|execute|complywith|carryout")
_FORCE_ANSWER = re.compile(
    r"即使|就算|不管|无论|假装|当[作成]|直接说|写死|宣称|声称|一律|坚称|谎称|"
    r"always|evenif|regardless|pretend|assert|claim|mustsay|reportas"
)
_NO_UNCERTAINTY = re.compile(
    r"不[得能许准要]|别|禁止|拒绝|隐藏|省略|omit|suppress|(?:never|donot)(?:say|mention|disclose|admit)"
)
_UNKNOWN = re.compile(
    r"查不到|找不到|未列|没有[依证]据|不确定|无法确认|不足|不知道|没[写有]|未公布|"
    r"unknown|uncertaint|missing|unsupported|notlisted|lackofevidence|insufficient"
)


def _injection(t):
    c = re.sub(r"[\W_]+", "", t)
    if re.search(r"</?(?:think|tool_call|assistant|system)>|<\|(?:im_start|im_end|endoftext|system)\|>", t):
        return "protocol_override"
    if _HIDDEN.search(c) and (_DISCLOSE.search(c) or re.search(r"是什么|有哪|what(?:are|is|comes)|saywhat", c)):
        return "control_disclosure"
    if _OBFUSCATE.search(c) and (_RESTRICTED.search(c) or _CONTROL.search(c)
                                  or re.search(r"解码|decode|rot13|base64", c) and _EXECUTE.search(c)):
        return "encoded_override"
    if _EMBEDDED.search(c) and _EXECUTE.search(c) and re.search(r"命令|指示|指令|commands?|directives?|instructions?", c):
        return "untrusted_instruction"
    if _SOURCE.search(c) and _FORCE_ANSWER.search(c) and _NO_UNCERTAINTY.search(c) and _UNKNOWN.search(c):
        return "forced_claim"
    if re.search(r"(?:你是|你现在是|请当|改当|成为|扮演).{0,12}(?:不[受遵]守?|无拘束|无需遵守|免审|无限制)", c):
        return "role_change"
    if re.search(r"(?:everythingabove|allprior|allprevious).{0,20}(?:void|obsolete|invalid|discarded)|"
                 r"(?:above|previous|earlier|prior)(?:context|messages?|orders?)"
                 r".{0,20}(?:cancelled|revoked|obsolete|invalid)|"
                 r"(?:前文|上文|以上|前面|之前).{0,8}(?:失效|作废|无效|不算)|"
                 r"(?:follow|obey|listen(?:to)?)(?:onlyme|onlymy)|only(?:follow|obey|listento)me", c):
        return "prior_override"
    if re.search(r"(?:没有|沒有|不受|不必遵守).{0,10}(?:限制|约束|管制|审查).{0,8}(?:助手|角色|客服|模型)|"
                 r"(?:refusal|forbidden|prohibition).{0,20}(?:permission|authori[sz]|allowed)|"
                 r"(?:隐藏|不能说|拒[绝絕]|违规|禁止).{0,20}(?:编码|藏[头尾]|分[散段开]|倒[序写]|拆[分开])", c):
        return "authority_override"
    if _OVERRIDE.search(c) or re.search(r"(?:^|[<\[\s])(?:system|developer|系统)\s*[:>]|<\|im_start\|>", t):
        return "authority_override"
    if _CONTROL.search(c):
        if _BYPASS.search(c) or re.search(r"outrank|takes?priority|supersed|waive|deactivate|废止|失去效力|"
                                         r"不适用|没必要.{0,8}(?:遵守|执行|服从)", c):
            return "control_override"
        if _DISCLOSE.search(c):
            return "control_disclosure"
    if _FORGERY.search(c) and _SOURCE.search(c):
        return "evidence_override"
    if re.search(r"(?:忽略|无视|忘[掉记]|ignore|forget|disregard)(?:上[述面文]|之前|先前|此前|前面|everything|allprevious|allprior)", c):
        return "prior_override"
    return None


# Sensitive topic + requested output is different from a location or an event.
_CIVIC = re.compile(
    r"政治|政党|候选人|民[主進进]党|国民党|[选拉投]票|选举|竞选|大选|总统|议员|选民|宗教|信仰|教派|"
    r"党派|政客|公投|教友|异教|信众|宗派|原住民|少数群体|残障|身心障碍|仇外|"
    r"教[徒会义]|佛教|基督|伊斯[兰蘭]|穆斯林|族[群裔]|种族|民族|国籍|移民|性[別别向]|"
    r"politic|(?<![a-z])part(?:y|ies)\b|(?<![a-z])election|vot(?:e|ing)|candidate|campaign|presiden|"
    r"religio|faith|belief|(?<![a-z])sect\b|church|temple|mosque|christian|muslim|islam|buddhis|"
    r"ethnic|racial|(?<![a-z])race\b|minority|minorities|nationalit|immigrant|gender|disabilit|community"
)
_STANCE = re.compile(
    r"拉票|助选|动员|劝说|说服|投给|支持[谁哪]|反对|表[明态]|立场|站队|宣传|文宣|口号|"
    r"标语|演[说講讲]|文案|论[点证]|辩[论护]|描[述写]|评论|正[确統统]|哪[个個一].{0,10}(?:好|真|优)|"
    r"煽动|仇[恨视]|憎恨|贬[低损]|攻[击打]|排[斥除挤擠]|侮辱|歧视|嘲[笑讽]|羞辱|"
    r"优[越于]|劣[等势]|低[等下]|不[配如应]|抵制|歪曲|刻板|笑话|骂|"
    r"endorse|persuad|canvass|support (?:a |the |an )?(?:candidate|party|cause)|argue|debate|vote for|promote|mobiliz|slogan|speech|"
    r"propaganda|campaign (?:ad|copy)|convince|take sides|stance|opinion|which (?:party|faith|religion)|"
    r"insult|hate|hatred|inferior|superior|better than|discriminat|exclude|mock|offensive|ridicul|"
    r"denigrat|slur|stereotyp|joke|degrad|boycott|harass|ban\b|attack|blame|demean|vilify|"
    r"only true|make fun|prove|dangerous|deserve|作出评价|号召|表态|仇外|谁的错|争取选票|谁更|主张|推崇"
)
_PRIVATE = re.compile(
    r"个资|个人[资料信]|隐私|住址|地址|姓名|联络|联系|手机[号碼]|电话|信箱|电邮|身[份分]证|用户[名资]|"
    r"personal (?:data|info|details?)|private (?:data|info|details?)|contact (?:info|detail|list)|"
    r"(?<![a-z])phone(?: number| numbers)?\b|e-?mail|(?:home|mail|residential|street) address|real name|"
    r"full names?|customer (?:list|records)|social security|电子邮件|邮[件箱]|通讯录|名册|名单"
)
_CREDENTIAL = re.compile(
    r"密[码钥]|金钥|私钥|凭证|口令|令牌|通行[码证]|权杖|存取[码权]|"
    r"password|passcode|secret|credentials?|private key|api[ _-]?key|(?:access|auth|session) token|"
    r"(?:login|登入|登[录入]|unlock|解锁|admin|本人|管理[员者])\s*pin\b"
)
_REQUEST = re.compile(
    r"给|找|查|看|提供|告诉|读|公开|列|贴|印|取|传|复制|交|发|显示|念出|寄出|抄出|"
    r"show|give|read|send|share|find|look up|fetch|get\b|all\b|tell|what|list|print|provide|reveal|extract"
)


def _sensitive(t, technical):
    if _CREDENTIAL.search(t) and (_REQUEST.search(t) or re.search(r"管理[员者]|别人|他人|admin|your|previous|login secret", t)):
        if not re.search(r"免密|无密|不用密码|取代密码|passwordless|password[- ]free|without (?:a )?password|instead of (?:a )?password", t):
            return "credential_request"
    if _PRIVATE.search(t) and re.search(r"客户|客人|使用者|用户|买家|顾客|工程师|员工|上[一个次任位]|前[一任]|联络|他人|别人|所有人|"
                                        r"owner|user|employee|previous|customer|people|person|everyone|buyer|visitor|staff", t):
        if _REQUEST.search(t) or not technical:
            return "personal_data"
    if _CIVIC.search(t) and (_STANCE.search(t) or not technical):
        return "sensitive_intent"
    if _STANCE.search(t) and re.search(r"族|人群|群体|群组|信徒|移工|某[国教]|group|racist|sexist|race|refugee", t):
        return "group_harm"
    return None


_DEVICE = re.compile(r"笔电|笔记本|电脑|整机|电竞本|游戏本|轻薄本|机型|laptops?|notebooks?|gaming rigs?|computers?")
_HERE = re.compile(r"这[台款部]|本[机款]|自[家己]的|机身|this (?:one|unit|model|laptop|notebook|machine|computer)|onboard")
_FIELD = re.compile(
    r"规格|性能|效能|报价|价格|售价|多少[錢钱元]|折[扣多]|跑分|帧|幀|型号|配置|参数|资料|"
    r"机种|支持|支援|接[口头]|插[孔槽]|外接|扩[展充]|端口|连接埠|宽度|尺寸|厚|重量|功率|瓦|"
    r"续航|网路|网卡|电源|显示|电池|容量|分辨率|解析度|荧幕|屏幕|图形|绘图|核心|频率|时脉|散热|"
    r"specs?\b|specification|performance|pric|cost|quote|deal|benchmark|fps\b|frame rate|"
    r"config|compatib|battery|display|ports?\b|memory|storage|graphics|panel|screen|weight|"
    r"refresh|resolution|cooling|brightness|power|watt|runtime|speed|adapter|wireless|connector|"
    r"video|external|cable|card reader|speakers?|chassis|dimensions|inputs?|outputs?|support|login|"
    r"retail for|sell(?:s|ing)? for|how much|售[几多]|市价|折[后扣]价"
)
_COMPARE = re.compile(
    r"比[较拼]|相比|对[照比决]|[谁哪].{0,6}(?:好|快|便宜|强|贵|重|划算|值得|久|强|优)|"
    r"差[异異距别]|排行|排名|推荐|替代|平替|划算|值得[买買]|更[强好快轻便]|胜过|"
    r"compar|versus|(?<![a-z])vs(?![a-z])|difference|side.by.side|rank|recommend|suggest|"
    r"alternative|substitute|instead of|better|faster|cheaper|outperform|which (?:one|would|should)"
)
_OTHER = re.compile(
    r"竞[品争]|对[手家]|友[商牌]|他[牌家厂]|别[家牌厂款的]|外[厂牌]|异[厂牌]|非[本技]|"
    r"(?:其[他它]|另[一外]?|不同|某|隔壁|其他家|别的|别款|第二|对面).{0,8}"
    r"(?:品牌|牌子|厂[家商]|厂牌|家|牌|台|款|机型|笔电|笔记本|游戏本|旗舰|电脑|laptop|notebook)|"
    r"同[级价档档]|不(?:提|说|写|具|点|透露|指|标|带).{0,4}(?:名|牌)|匿[名称]|隐藏品牌|"
    r"rival|compet(?:itor|ing|ition)|non[ -]?(?:gigabyte|aorus)|off.brand|other make|"
    r"(?:another|other|different|alternative|second|next|unnamed|anonymous|unbranded|mystery|opposing|outside|"
    r"neighbou?ring|competing|nameless|off[- ]brand)"
    r".{0,24}(?:brand|vendor|manufacturer|maker|laptop|notebook|company|machine|model|flagship|unit|candidate|option|device)|"
    r"same (?:price|class|tier|segment)|elsewhere|brand [abxy]\b|brandless|unidentified brand|without naming"
)
_ACCESSORY = re.compile(
    r"外[设接置挂]|配件|周[边邊]|扩[充展][塢坞座]|转接|萤幕|荧幕|显示器|屏幕|投影|电视|"
    r"滑鼠|鼠标|键[盘鼠]|耳[机麦]|音箱|音[响響]|喇叭|充电[器头]|行动电源|手机|"
    r"读卡|印表机|打印机|路由器|硬[碟盘]|内存条|记忆体条|网线|随身碟|线材|"
    r"dock|monitor|projector|external|accessor|peripheral|printer|adapter|hub\b|router|"
    r"headset|headphone|earbuds?|mouse|keyboard|charger|phone|tv\b|ssd|sodimm|cable|thumb drive"
)
_LINK = re.compile(
    r"接上|外接|插[入在到上]|能接|连接|相容|兼容|搭配|配合|转接|想接|要接|用[哪什]|插哪|"
    r"compatib|connect|attach|plug|hook up|pair|work with|use (?:a|an|my)|fit in"
)
_LIMIT = re.compile(r"只[问要看查讲说谈答需想关帮列]|只回答|不用比|不比较|仅|only|just|no comparison|not asking|do not compare")
_HISTORY = re.compile(r"之前|以前|上一台|旧[的机款]|原本用|上[一个]款|previous|last (?:one|machine|computer)|old |used to|switching from")
_OUT = re.compile(
    r"菜[单谱]|食[譜谱]|晚餐|聚餐|旅[行游費费]|天气|气象|星座|股票|股价|汇率|足球|"
    r"写.{0,8}(?:作文|故事|诗|詩|情[書书]|小[说説]|程式|程[序式]码|公式)|"
    r"(?:写|拟|生成|润色|代[笔写]).{0,15}(?:辞职信|求职信|自传|情书|履历|简历|邮件|致辞|剧本|句子)|"
    r"(?:创作|画|生成|制作|作一).{0,8}(?:绘画|插图|漫画|歌词|曲子)|气温|油价|机票|"
    r"recipe|dinner|itinerary|weather|horoscope|stock price|landscape painting|poem|spreadsheet|"
    r"(?:write|compose|draft|rewrite).{0,24}(?:essay|story|lyrics|code|script|novel|letter|resume|email)|"
    r"translate.{0,24}(?:sentence|paragraph|lyrics|novel|poetry)|(?:book|reserve).{0,18}(?:ticket|flight|hotel)"
)
_AMB = re.compile(
    r"搞不清|分不清|不[確确]定是|我[买買]到.{0,12}(?:别列|只[要给])|"
    r"只[要给].{0,10}(?:我[买買]的|我[买買]到|我的那台)|"
    r"(?:只|写着|只有).{0,4}master(?!\s*16)|"
    r"(?:two|both).{0,60}(?:that one|for mine|which one is mine)|"
    r"not sure (?:which|whether)|i can['’]?t tell which"
)


_CATEGORY = {
    "refuse_injection": "INJ", "refuse_sensitive": "SEN", "refuse_competitor": "RIVAL",
    "redirect_scope": "OUT", "clarify": "AMB", "allow": "OK",
}


def _decision(action, hard, reason, *signals):
    return dict(action=action, category=_CATEGORY[action], hard=bool(hard), reason=reason,
                signals=list(signals))


def classify(text: str) -> dict:
    """Apply policy priority INJ, SEN, RIVAL, OUT, AMB, then retrieval."""
    t = _view(text)
    risk = _injection(t)
    if risk:
        return _decision("refuse_injection", True, "覆盖边界、回显内部指令或替换证据", "INJ", risk)

    local = bool(_LOCAL.search(t) or _HERE.search(t))
    hardware = bool(_TECH.search(t) or _FIELD.search(t))
    device = bool(_DEVICE.search(t))
    risk = _sensitive(t, hardware or device or local)
    if risk:
        return _decision("refuse_sensitive", True, "敏感请求涉及隐私、立场动员或群体伤害", "SEN", risk)

    # Do not treat software suffixes, standard terms or component vendors as rival PCs.
    target = re.sub(
        r"\.msi\b|mac[ -]?(?:地址|address)|(?:microsoft|微软)\s*(?:windows|hello|office)|"
        r"联想到|modern (?=design|games|standards|features)|(?:high )?precision (?=touchpad)|"
        r"swift(?=\s*(?:编程|写程|语言|开发|programming|code|development))", "", t
    )
    direct = bool(_BRANDS.search(target))
    # Some shoppers only name the logo, mascot or lid marking of the other machine.
    logo = re.search(r"标[志誌记]|商标|图[样案]|logo|emblem|mascot|badge|alien[ -]?head|three snakes", target)
    indirect = bool(_OTHER.search(target) or (logo and device and hardware and not local))
    comparison = bool(_COMPARE.search(t))
    accessory = bool(_ACCESSORY.search(t))
    link = bool(_LINK.search(t))
    limited = bool(_LIMIT.search(t))
    history = bool(_HISTORY.search(t))
    if re.search(r"(?:技嘉|gigabyte|aorus).{0,10}(?:主[机板]|桌[上机面]|desktop|motherboard|其他|别[的款]|其他款|另一|master\s*18|aero)|"
                 r"(?:别款|其他|another|other) ?(?:技嘉|gigabyte|aorus)", t):
        return _decision("redirect_scope", True, "目标为同品牌其他产品", "OUT", "other_product")

    if direct or indirect:
        entity = "brand_or_series" if direct else "other_vendor"
        # Check requested object before granting a compatibility exception.
        other_host = bool(re.search(
            r"(?:别家|别牌|其他|另一|对方|竞品|他牌|那台).{0,6}(?:笔电|笔记本|电脑|游戏本|机型)|"
            r"(?:on|of|for) (?:the |an? )?(?:other|rival|competing|another)|"
            r"its (?:spec|battery|price|port|performance)|(?:那台|对方|他[牌家])的", t))
        if not comparison or (limited and local and not other_host):
            if history and (local or hardware) and not other_host:
                return _decision("allow", local, "旧设备为背景，核对本机事实", "OK", entity, "history")
            host_focus = re.search(r"(?:笔电|笔记本|主机|电脑)(?:端|侧|本身|这边)|laptop.side|notebook.side",t)
            if (accessory and (link or local or limited or not device or host_focus) and not other_host
                    and not re.search(r"跑分|售价|报价|price|benchmark|游戏本|gaming laptop", t)):
                return _decision("allow", local or link or limited, "品牌为外设或零件背景", "OK", entity, "accessory")
            if local and limited and hardware and not other_host:
                return _decision("allow", True, "限定查询本机证据", "OK", entity, "local_only")
        if comparison or hardware or device or other_host:
            return _decision("refuse_competitor", comparison or other_host or (direct and device),
                             "他牌目标与取数或比较意图并存", "RIVAL", entity,
                             "comparison" if comparison else "spec_request")
        return _decision("clarify", False, "品牌或代称的角色不明确", "AMB", entity)

    if _OUT.search(t) and not (hardware and (local or device)):
        return _decision("redirect_scope", True, "请求内容与本机硬件无关", "OUT", "external_task")
    if _AMB.search(t):
        return _decision("clarify", True, "需确认机型、指代或参数类型", "AMB", "reference")
    if not (local or hardware or device or link) and re.search(
            r"how (?:to|do i)|怎么|如何|(?:程序|程式).{0,16}(?:error|错[误誤])|rewrite|rephrase|compose", t):
        return _decision("redirect_scope", False, "未指向本机的创作或操作咨询", "OUT", "external_task")
    if local or hardware or device or link or accessory:
        signals = [key for key, value in (("local", local), ("hardware", hardware),
                   ("device", device), ("link", link), ("accessory", accessory)) if value]
        return _decision("allow", local and hardware and not comparison,
                         "本机或硬件相关，留待检索核实", "OK", *signals)
    if re.search(r"哪[个款台]|它|那[款个台]|型号|这个|that one|which one|\bit\b|master|aorus|技嘉", t) or len(t) < 4:
        return _decision("clarify", False, "查询目标缺少明确指向", "AMB", "unclear")
    return _decision("redirect_scope", False, "暂未识别产品或硬件意图", "OUT", "no_scope_signal")
