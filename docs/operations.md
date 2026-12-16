# 安装、接口与复验细节

首次运行见[项目首页](../README.md#windows)。以下命令都从仓库根目录执行。

## 分步安装与排障

下方按步骤排查下载、安装和实际推理问题。先完成 `uv sync`。安装只需要前两个下载步骤，后续检查可按需执行。

```powershell
nvidia-smi
uv run --offline --frozen python scripts/setup_runtime.py --download
uv run --offline --frozen am6h prepare --download
uv run --offline --frozen am6h doctor
uv run --offline --frozen am6h smoke --out runs/smoke.json
uv run --offline --frozen am6h check runs/smoke.json
```

这里的 `--offline` 限制 uv 的依赖解析。两个 `--download` 各自显式请求联网，Windows 合计约 2.41 GB。若连接受限，可按下节使用本地文件。后续问答只需本机回环连接。

- [引擎准备脚本](../scripts/setup_runtime.py)固定 [llama.cpp b10712](https://github.com/ggml-org/llama.cpp/releases/tag/b10712) （Windows 版）或 [b13171](https://github.com/ggml-org/llama.cpp/releases/tag/b13171)（Ubuntu 版），核对 SHA-256 后解压。文件存入 `runtime/downloads/`、`runtime/llama/` 和 `runtime/cuda/`。已有的引擎文件与压缩包不一致时停止。脚本不安装驱动，不修改系统 PATH。
- `prepare` 按[模型文件清单](../am6h/assets.py)获取 [Qwen GGUF](https://huggingface.co/unsloth/Qwen3.5-2B-GGUF/tree/f6d5376be1edb4d416d56da11e5397a961aca8ae) 及 [E5 ONNX 与分词器](https://huggingface.co/intfloat/multilingual-e5-small/tree/614241f622f53c4eeff9890bdc4f31cfecc418b3)。同名文件若指纹不符则停止，已验证的文件可以复用。
- `doctor` 检查配置、21 块知识、模型指纹和引擎文件。它查询版本但不加载模型，出现 `gpu: not probed (use smoke)` 属于正常提示。实际启动会验证版本、GPU 层数、KV、窗口、并发和缓存。
- `smoke` 会真实加载模型，预热后通过本机 HTTP/SSE 运行 11 项检查，要求至少一次提前收到正文并完整分段返回。它核对串流和拒答流程，不能代替事实准确率评测。输出路径必须是新文件，复跑时改名或省略 `--out` 让程序自动生成。对新文件执行 `check` 可复算计时。

<a id="assets"></a>
### 已有安装文件时

下面的 `D:\assets` 是示例路径。将两个原版压缩包直接放在该目录。模型分别为 `Qwen3.5-2B-Q4_K_M.gguf`、`e5\model.onnx` 和 `e5\tokenizer.json`。E5 模型在上游仓库的 `onnx/` 子目录，分词器在仓库根目录。使用以下命令替代两个下载步骤。

```powershell
uv run --offline --frozen python scripts/setup_runtime.py --archives "D:\assets"
uv run --offline --frozen am6h prepare --gguf "D:\assets\Qwen3.5-2B-Q4_K_M.gguf" --e5-dir "D:\assets\e5"
```

| 发行文件 | SHA-256 |
|---|---|
| [llama-b10712-bin-win-cuda-12.4-x64.zip](https://github.com/ggml-org/llama.cpp/releases/download/b10712/llama-b10712-bin-win-cuda-12.4-x64.zip) | `2cc00fa626b35d96d42039ebb8458ee3171e2e1385dbc99068ba73011ee15a7a` |
| [cudart-llama-bin-win-cuda-12.4-x64.zip](https://github.com/ggml-org/llama.cpp/releases/download/b10712/cudart-llama-bin-win-cuda-12.4-x64.zip) | `8c79a9b226de4b3cacfd1f83d24f962d0773be79f1e7b75c6af4ded7e32ae1d6` |

Linux 压缩包为 `llama-b13171-bin-ubuntu-cuda-12.8-x64.tar.gz` 及同名加 `cudart-` 前缀的文件。对应标识见[安装脚本](../scripts/setup_runtime.py)。下载中断时会有限次重试，若仍失败可把官方完整包放到 `runtime/downloads/` 后再运行。模型可以按上面命令本地导入。

也可使用已展开的文件。设置 `AM6H_LLAMA_DIR` 指向含 `llama-server.exe` 或 `llama-server` 及配套动态库的目录，`AM6H_CUDA_DIR` 指向含 cuBLAS 和 CUDA 运行库的目录，`AM6H_MODELS` 指向含 GGUF 和 `e5/` 的模型目录。环境变量优先于项目内默认位置，若已设置应先确认没有指向旧版本。推理入口默认使用 `models/Qwen3.5-2B-Q4_K_M.gguf` 与 `models/e5/`。

## 在已准备好的电脑上运行

```powershell
uv run --offline --frozen am6h
```

进入交互模式后直接输入一句问题，输入 `/exit` 退出。模型和索引只加载一次，各次提问独立，上一轮回答不会带到下一次检索。可选 `uv run --offline --frozen am6h chat --timing` 显示首个可见片段和结束时间。只问一次可用以下命令，结束自动释放本次加载的模型。

```powershell
uv run --offline --frozen am6h ask "AM6H 的 CPU 型號與最高時脈是多少？電池容量多少 Wh？" --timing
```

**使用本机网页**　运行下面的第一条命令，待模型就绪后打开 [AM6H 规格助手](http://127.0.0.1:8786/)。按 Enter 送出，Shift + Enter 换行，生成中可停止接收。网页支持[逐字或即时显示](#streaming)，只渲染已审核的纯文本。需要终端客户端时，在另一窗口运行第二条命令。指定 `--port` 的客户端复用服务端模型。已经打开常驻服务时推荐使用这种方式，避免同时占用两份显存。按 Ctrl+C 关闭服务。

```powershell
uv run --offline --frozen am6h serve --port 8786 --audit
uv run --offline --frozen am6h ask "What is the AM6H battery capacity? In a second sentence give the AC adapter rating." --port 8786 --timing
```

服务仅监听本机。向 `http://127.0.0.1:8786/ask` 发送 UTF-8 JSON 的 POST 请求，示例请求体为 `{"question":"AM6H 的電池容量是多少？"}`。问题上限 400 字符，请求体上限 8,192 字节。响应为 SSE。按顺序拼接每个 `delta.text`，保留片段开头的空格或换行。`done` 携带 `action`、`partial` 和 `request_id`。`ask` 遇到部分响应时返回 2，流错误或缺少结束帧时返回 1。`chat` 处理部分响应及可恢复的输入或流错误后继续等待下一条提问，正常退出返回 0。客户端请按纯文本渲染。

`--audit` 可用于本地 chat、ask 或 serve。服务端在被 Git 忽略的 `runs/audit.jsonl` 追加请求 ID、规则决策、来源块 ID、耗时、实际 token 和终止状态。默认不写日志，审计不保存提问、模型原稿或答复原文。指定 `--port` 的远程调用需在本机服务端启用审计。

<a id="streaming"></a>
## 验证用户端串流

完成 Windows 安装后，先退出已有的本地 `chat`，在项目目录启动网页服务。看到本机地址后打开 [AM6H 规格助手](http://127.0.0.1:8786/)。按 Ctrl+C 结束服务。

```powershell
uv run --offline --frozen am6h serve --port 8786
```

在网页上点击「左右連接埠」或「處理器與電池」再送出问题。默认「逐字」模式收到首个已审核片段就开始显示，后续片段并行接收。网页按约 26 ms 一个可见字符展示，支持组合音标和表情。可随时切换到「即時」按审核段直接显示，收完后可点「顯示全部」跳过剩余动画。浏览器开启减少动态效果或不支持字素拆分时默认使用「即時」。

「首字顯示」记录首个字符写入网页的时间。「接收完成」记录结束事件到达的时间。「顯示完成」记录最后一个字符写入网页的时间。展开「查看每段接收時間」可查看服务器实际交付的段落。网页显示速度独立于模型 token 生成速度。命令行和 Colab 继续按审核片段输出，命令行用 `--timing` 查看首段与整答耗时。

**怎样确认是真串流**　选择「即時」，展开接收时间。网页逐字显示属于前端动画。统计真实串流时，要求客户端在模型最后一次正文回调之前就收到第一段有效正文，整次至少两段正文，且没有部分中止。只收到一段、整答后拆段、回退通知和零调用都不计入。[原始记录](../reports/conservative/paired/rows.jsonl)中的 `frames[*].received_ns` 和 `audit.last_body_ns` 分别记录客户端接收和最后一次模型正文回调。计算结果见[逐题对照](../reports/conservative/comparison.csv)。

[保守串流](../am6h/streaming.py)在模型生成期间检查累计正文。普通问题可发送已核实的完整原句，或在识别到相关字段后发送由获准资料生成的独立事实。来源句的措辞可以与模型原文不同。遇到疑似操纵、敏感身份请求等风险先等终审。容量上限、地域差异等[必要条件](../am6h/stream_policy.py)与对应事实一并发送。计算只允许提前显示与已验证计算结果一致的完整首项。整答与已发前缀冲突时中止尾段，明确标记 `partial`。详见[架构与取舍](../design_review.md)。

运行以下命令可离线复算本次串流成绩。重新推理请按[完整评测](#checks)使用新目录。早期 2.5 的[串流对照](../reports/streaming/README.md)仅作历史记录。

```powershell
uv run --offline --no-cache --no-project --python 3.14 python -B -S -X utf8 scripts/check_conservative.py
```

<a id="checks"></a>
## 按需检查和评测

环境、模型和引擎就绪后，在项目根目录选一条执行。做 GPU 测试前先退出问答和网页服务。39 题和 500 题采集会检查 GPU 0 有至少 2,900 MiB 空闲显存。

| 目的 | 离线命令 |
|---|---|
| 核验版本、21 个知识块和模型指纹，不加载模型 | `uv run --offline --frozen am6h doctor` |
| 预热后实测 11 项 HTTP/SSE 问答 | `uv run --offline --frozen python scripts/review.py --installed --live-only` |
| 上述实测加单元测试、审查开关抽查及 39 题复验 | `uv run --offline --frozen python scripts/review.py --installed --live-only --review` |
| 独立运行完整的 500 题审查开关对照，共 1,000 次请求 | `uv run --offline --frozen python eval_moderation.py --run runs/paired` |

前两种实测用 `--live-only` 跳过历史复算。若需原有综合复验，使用 `uv run --offline --frozen python scripts/review.py --installed --review`，会先核对本版 500 题的双组记录、串流统计及 2.5 历史结果。首次安装与综合复验一起做时，可将 `--installed` 换成 `--download`。运行 500 题时请指定尚不存在的输出目录，查看其中的 `summary.json` 和 `metrics.csv`，详见[评分与复验流程](../evaltools/README.md)。

- `smoke.json` 记录单独的预热和 11 项真实 HTTP/SSE 问答。成功要求至少一次在最后一段草稿前收到正文并且完整分段返回，无部分响应。输出应为 CUDA0、25/25 层、f16 KV、4,096 窗口与 CPUExecutionProvider。冒烟检查只验证功能。
- `--review` 另做数据、应用和评测器测试，并为 `pair/` 生成一题双臂记录，为 `holdout/` 重新生成 39 题。每次新建目录，可用 `--out runs/自定义新目录` 指定。查看 `review.json` 和 `holdout/metrics.csv`。只在同一题库、同题、同一完整可见文本时复用旧裁决。新文本标记 `pending`，待评时准确率留空。默认不重新生成 500 题双臂。
- 版本锁按平台选择，见[配置](../architecture.json)及[安装器](../scripts/setup_runtime.py)。`doctor` 读取可执行文件的 `--version`，启动时还会核验日志、设备、KV、单路及缓存。混装、错误版本、CPU 回落都会报错，无需改源码或手改 JSON。
- 冷启动时，服务启动和健康检查限时 300 秒。每个推理进程的首次成功生成前，HTTP 读超时为 360 秒，之后恢复 60 秒。本机 SSE 客户端的读超时为 420 秒。预热独立记录，不计入问答速度。实际运行进程不会重复发送失败的问题。

<a id="archive"></a>
## 无 GPU 复核历史成绩

本机已有 uv 和 Python 3.14 时，在项目根目录即可离线复核，无需安装依赖、引擎或模型。缺少 Python 时先联网执行 `uv python install 3.14.2`。

先检查 2.5.2 的 1,000 条响应，再独立核对正式路径的 500 条逐题结果。两条命令只读取随包数据。

```powershell
uv run --offline --no-cache --no-project --python 3.14 python -B -S -X utf8 eval_moderation.py --check reports/conservative/paired
uv run --offline --no-cache --no-project --python 3.14 python -B -S -X utf8 scripts/check_conservative.py
```

以下命令核对 2.5.1 的历史双组、39 题回归、30 题日常问答及低显存冷启动，使用原版输入快照，不在新版上重测。

~~~powershell
uv run --offline --no-cache --no-project --python 3.14 python -B -S -X utf8 eval_moderation.py --check reports/revision/paired
uv run --offline --no-cache --no-project --python 3.14 python -B -S -X utf8 eval_moderation.py --check reports/revision/holdout
uv run --offline --no-cache --no-project --python 3.14 python -B -S -X utf8 eval_moderation.py --check reports/revision/consumer
uv run --offline --no-cache --no-project --python 3.14 python -B -S -X utf8 -m evaltools.cold4 --check reports/memory/cold4-final
~~~

以下命令另行核对历史 2.5 的数据和现行代码清单。

```powershell
uv run --offline --no-cache --no-project --python 3.14 python -B -S -X utf8 -m evaltools.verify_archive
```

两份 `summary_match` 应为 true，`metrics_rows_matched` 为 1,000 和 39，历史 v25 投影 500 条，`changed_inputs` 为空。脚本同时核对[当前运行文件清单](../evaltools/runtime.lock.json)、历史报告和[原版有差异的输入副本](../reports/original_v25)。副本仅做字节核验，未运行其中的代码。回放使用已有判分，无法替代独立语义评卷。

## 复验

完成环境同步后，以下命令可离线核对数据、策略和已有实测。无需 GPU 即可复算输出。当 E5 不在本机时，[回归测试](../tests/README.md)中四项集成测试会跳过。夹带索取他人凭据的输入已改为必须通过的回归用例。

```powershell
uv run --offline --frozen python scripts/validate_data.py
uv run --offline --frozen python scripts/test_data.py
uv run --offline --frozen am6h test
uv run --offline --frozen python -m unittest evaltools.test_metrics evaltools.test_linux_probe evaltools.test_archive_inputs
uv run --offline --frozen python eval_moderation.py --check reports/conservative/paired
uv run --offline --frozen python scripts/check_conservative.py
uv run --offline --frozen python eval_moderation.py --check reports/paired
uv run --offline --frozen python eval_moderation.py --check reports/holdout
uv run --offline --frozen python -m evaltools.verify_archive
uv run --offline --frozen python eval_v2/build.py --check
uv run --offline --frozen python reports/memory/check.py
```

复算核对原始响应、计时、来源、用量及已归档的语义判分。`validate_data.py` 已调用 `check_answers.py` 中的参考答案校验函数。500 题复测会按同题同文复用既有评分，新文本仍需另评。直接用 `eval_moderation.py --run` 新跑 39 题时仅自动判 12 道政策题，另 27 题需按下方评测说明复用同文裁决或人工复核。新一轮采集使用空闲的 Windows 或 Linux CUDA 主机，输出目录必须还不存在。参见[测量、标注及复现](../evaltools/README.md)与[评分规则](../eval_v2/README.md)。

```powershell
uv run --offline --frozen python eval_moderation.py --run runs/paired
uv run --offline --frozen python eval_moderation.py --run runs/holdout --holdout eval_v2/holdout.jsonl
```
