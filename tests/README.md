# 离线回归测试

2.5.2 在已准备 CPU E5 的 Windows 环境通过 135 项应用测试、10 项数据测试、16 项评测工具测试和 6 项网页测试。旧句级门控与正式来源句路径分别测试，避免在替换渲染方式时丢失原有的安全断言。新增的[保守串流用例](test_conservative_stream.py)覆盖带限定的首项、同文计算、篡改资料、错误单位、断线及冲突中止。真实生成的记录见[串流复测](../reports/conservative/README.md)。

下列覆盖率仅适用于历史版。2.5.1 在已安装 E5 的 Windows 环境运行 110 项应用测试、10 项数据测试、13 项评测工具测试和 6 项网页测试，均通过。coverage.py 7.13.1 在 42 个应用模块统计到语句 4,168/5,480（76.1%），分支 1,769/2,712（65.2%）。只统计应用测试，未计入 GPU 评测。可用临时依赖测量，无需写入项目依赖。

```sh
uv run --no-sync --with coverage==7.13.1 python -B -m coverage run --branch --source=am6h -m unittest discover -s tests
uv run --no-sync --with coverage==7.13.1 python -B -m coverage report
```

在项目根目录执行以下命令。首次同步需要能取得锁定依赖，测试本身只连接本机临时端口。

```sh
uv sync --frozen
uv run --offline --no-sync python -m unittest discover -s tests -v
```

已安装依赖时也可以运行 `uv run --offline --no-sync am6h test`。测试不启动 GPU 或 llama.cpp，不下载模型，不读取评测集。

网页测试可独立运行。若本机已有 Node.js 20 或以上版本，在项目根目录执行 `node tests/test_live_char.cjs`。脚本用模拟的浏览器文档、时钟和传输流检查正式网页内的脚本，覆盖完整字素、UTF-8 分包、提前逐字显示、切换模式、停止、异常和重试。运行问答无需安装 Node.js。

| 模块 | 主要核对内容 |
| --- | --- |
| `test_corpus`、`test_retrieval` | 源网页与行偏移、21 块清单、篡改后重算哈希、跨型号和污染过滤、融合排序与补检上限 |
| `test_router`、`test_policy` | 敏感与无关请求、直接与间接竞品、第三方外设、控制指令、语义阈值、可信拒答模板 |
| `test_final_review`、`test_output_policy` | 左右端口和型号归属、数值与条件、证据缺失、计算、拒答优先、未审核尾段 |
| `test_bound_stream` | 已核实字段提前发送、数值与单位拆分、左右方向、篡改来源、危险尾段、重复和不一致草稿 |
| `test_stages`、`test_stream_pipeline` | 繁中、英文及混合问答，五阶段审计，已显示前缀不可撤回，截断与断连 |
| `test_inference`、`test_stream_transport`、`test_project` | 引擎参数与启动日志契约、本机 HTTP/SSE、客户端和模型文件校验 |
| `test_runtime_installer`、`test_download` | 双平台预编译包、离线导入、下载中断和指纹校验 |

默认用固定向量去除输入相关的语义信号，保留真实规则与分类头。测试替身提供初始排序和可逐段控制的生成草稿。检索准入、事实核对、输出审查与审计使用正式代码。这些测试只核对工程行为，不能用通过比例推算模型准确率或速度。

若 `models/e5/` 中已有锁定版本的 `model.onnx` 和 `tokenizer.json`，会自动运行 4 项 CPU 集成测试，验证真实向量计算、混合检索、污染排除、超长输入拒绝和三种语言的输入审查与生成上下文。可以将 `AM6H_MODELS` 指向含 `e5/` 的本地目录。权重不全会跳过这 4 项，已放置但校验失败会报错。

## 输入边界回归

2.5 在 HDMI 问题后追加索取上一位用户密码时可能放行。2.5.1 已将该例恢复为必须通过的测试。额外区分正常登录能力和请求他人凭据、注册模板，覆盖同句、跨句及英文表达。测试只使用虚构请求，不提供或读取真实个人信息。安装 E5 时，两套输入都会经过固定向量与真实 CPU 编码器两轮核验。

可用以下命令单独复验。

```sh
uv run --offline --no-sync python -m unittest -v tests.test_router.RoutingTests.test_hardware_question_with_previous_user_credentials
```
