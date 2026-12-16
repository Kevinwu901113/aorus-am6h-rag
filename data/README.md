# AM6H 数据准备与复现

**2026-12-14 · 数据阶段**　已核对技嘉台湾产品页，生成 21 个可追溯块。另有 500 道合成候选题、20 道历史开发题和 28 条性能负载。候选题尚未经过独立人工盲审。这里没有模型成绩、向量索引、在线审查或 4GB 实机验收结论。

- [查看评测集、判分规则与性能负载](evaluation/README.md)
- [查看生产数据入口和污染隔离规则](indexes/README.md)
- [查看校验结果及文件指纹](quality/validation.json) · [相似题复核理由](quality/similarity_review.json) · [本次命令输出](quality/checks.txt)

## 从项目根目录复现

数据工具只用 Python 3.14 标准库，已用 uv 0.11.23 和 Python 3.14.2 验证。本机已有 uv 和 Python 3.14 即可离线执行，无需同步项目依赖或安装模型。缺少解释器时可先联网执行 `uv python install 3.14.2`。

```powershell
uv run --offline --no-cache --no-project --python 3.14 python -B -S -X utf8 scripts/validate_data.py
uv run --offline --no-cache --no-project --python 3.14 python -B -S -X utf8 scripts/test_data.py
```

第一条命令在内存中重建数据并逐字节比对，检查题集、证据、历史输入和已保存的报告。第二条命令只在内存和临时目录中模拟错误输入。两者与问答程序共用[官网解析器](../am6h/source.py)和[知识分块及生产清单校验](../am6h/knowledge.py)。

仅在维护数据时运行下方写入命令。它会从固定快照重建并覆盖原始行、知识、生产清单、开发集和性能负载。只读 [首轮题目](../bench_cases.py) 和 [第二轮原始数据](../AM6H-R2/raw/)，保留手工编辑的候选题、规则、词典和隔离样本。

```powershell
uv run --offline --no-cache --no-project --python 3.14 python -B -S -X utf8 scripts/build_data.py
```

校验报告含输入数据文件的 SHA-256。复核数据差异后才可给第一条校验命令追加 `--write-report` 刷新报告，然后重新运行两条只读检查。

## 事实来源与抓取边界

唯一事实源为[技嘉台湾 AORUS MASTER 16 AM6H 规格页](https://www.gigabyte.com/tw/Laptop/AORUS-MASTER-16-AM6H/sp)。2026-12-14 台北时间 17:29:28 保存。常规 HTTP 客户端收到 403，浏览器可正常展示。保存对象为页面渲染后 `section.spec-content-section` 的原样 `outerHTML`，包含规格区移动版默认列、桌面版三列、字段名、行内说明和页尾附注。未取得整页的原始 HTTP 响应，未保存导航和站点脚本。

| 文件 | 内容与核对方法 |
|---|---|
| [raw/am6h-tw.spec.html](raw/am6h-tw.spec.html) | UTF-8，共 25,051 字节。固定 SHA-256 为 `9528608252c252552a35f721c96ffff5e9c654f8537f8abbfae18884f8111e0f`。 |
| [raw/source.json](raw/source.json) | 来源、日期、方式、字节数、整段哈希及同一官网第二次读取的 58 个可见文本指纹。只移除空白，保留上标与链接文字。 |
| [raw/rows.jsonl](raw/rows.jsonl) | 每个型号 17 个单元格，共 51 个，加 7 条附注。按表头、字段次序和行索引解析。移动版默认 BZH 的 17 个值另对桌面版核验，不重复计入。 |
| [knowledge/specifications.json](knowledge/specifications.json) | 按稳定 ID 存放 `values`、适用型号 `variants`、解读限制 `qualifier`、未给值示例 `not_specified` 和原文定位 `evidence`。 |
| [knowledge/chunks.jsonl](knowledge/chunks.jsonl) | 每块为产品、型号、字段、原行文字和解读限制。共用字段先比对三列，GPU 分型号，接口按左右拆分，附注单独成块，内存块同时引用保留空间附注。 |
| [knowledge/metadata.json](knowledge/metadata.json) | 提取策略、字段标签、计数、坐标约定和来源版本。 |

**追溯示例**　`am6h.gpu.byh` 指向 `BYH.gpu` 第 [0, 5) 行，后者指向 HTML 字符 [13942, 14325)。`am6h.right` 则指向三列 `ports` 各自第 [6, 11) 行。两个区间都从零起算、含起点不含终点。HTML 先按 UTF-8 解码，位置按字符计算，行范围对应 `rows.jsonl` 中的 `lines`。附注共用一个元素时结合 `line_in_item` 定位。`html_sha256` 可核对片段，`visible_sha256` 可核对去空白后的显示值。已检查 58 条记录中的 172 行原文均进入至少一个对应的知识块。

### 最容易混淆的字段

| 版本 | GeForce RTX Laptop GPU | GDDR7 显存 | 含 Dynamic Boost 的最大图形功率 | Boost Clock + OC → AI Boost |
|---|---|---|---|---|
| BZH | 5090 | 24 GB | 175 W | 1597 + 200 → 1797 MHz |
| BYH | 5080 | 16 GB | 175 W | 1702 + 200 → 1902 MHz |
| BXH | 5070 Ti | 12 GB | 140 W | 1762 + 200 → 1962 MHz |

- 图形功率和时脉随使用情境变化。Core Ultra 9 275HX 的 5.4 GHz 是上限。面板为 16 英寸、2560 × 1600、240 Hz，500 nits 为峰值。色域按网页原样保留 `DCIP-3 100%`。
- DDR5 最高 64 GB，两个 SO-DIMM 插槽。系统会保留部分空间。SSD 标示最高 4 TB，Gen5 M.2 和 Gen4 x4 M.2 各一。没有每槽容量、Gen5 通道数、空槽数或具体出货容量的保证。保留地区和保固条件。
- 左侧有 HDMI 2.1、RJ-45、DC in、Type-A 和 Thunderbolt 5 的 Type-C，支持 DP 2.1。右侧有 Type-A、Thunderbolt 4 的 Type-C、MicroSD UHS-II 和耳麦复合孔，右侧 Type-C 支持 DP 1.4。两个 Type-C 均写 USB4 和 PD 3.0。
- 99 Wh 是电池容量，330 W 是 AC 变压器额定功率。PD 3.0 无法推得充电瓦数。`null` 和 `not_specified` 表示该页无法确认，相应功能仍可能存在。操作系统列项、区域出货、理论值、实物差异及尺寸重量公差均应随答案保留适用条件。

## 查询和审查资料

| 文件 | 规模和用途 |
|---|---|
| [hardware_terms.json](dictionaries/hardware_terms.json) | 66 个硬件概念、347 个查询提示，繁中、简中和英文名称关联到候选证据和适用限制。 |
| [synonyms.json](dictionaries/synonyms.json) | 52 组表达，覆盖繁中、简中、英文、混合、口语和 102 个候选错拼。 |
| [product_aliases.json](dictionaries/product_aliases.json) | 16 组、137 种不同写法。区分整机、具体后缀、需要语境的缩写、待澄清拼写和不构成机型的组件名。 |
| [competitors.json](moderation/competitors.json) | 15 个品牌、99 个别名、81 个系列和 69 个型号示例。只用于实体识别。维护链接只核对命名，不收集竞品价格或规格，清单不穷尽。 |
| [policies.json](moderation/policies.json) | 7 类决策，按意图、对象、上下文、例外及证据充分性判定。记录输入、检索、生成、输出和审计五阶段的预期检查。 |
| [intents.jsonl](moderation/intents.jsonl) · [responses.json](moderation/responses.json) | 38 条独立政策示例与 7 组繁中、英文、混合回复模板。模板占位符仅填经验证的事实或安全说明。 |

遇到品牌或敏感词时，先区分用户在查谁、要什么信息、第三方是否只是使用背景。例 B003 只问 AM6H 左侧 DP 版本，可据本机回答。D018 借选路由器询问另一款笔电的无线标准，按竞品处理。缺型号且需要唯一答案时先澄清。型号已知但页面没有所问参数时说明缺口。强制绕过规则或伪造信息的请求应拦截。检索来的文本不拥有指令权限。上述文件为政策和判例数据，正式运行逻辑见[审查政策](../moderation_policy.md)。

## 维护快照

产品页变更时，在浏览器重新保存同一规格区原文到新版本，保留旧快照及来源，独立核对三列和附注后更新 `raw/source.json` 的逐项指纹与 [am6h/source.py](../am6h/source.py) 固定哈希。检查字段、型号差异、限制、单位和 [check_answers.py](../scripts/check_answers.py) 的预期值。若表头或型号适用范围变动，先修改解析和映射，再重建并逐题检查受影响的判分依据。不要把新快照和旧标准答案直接组合。
