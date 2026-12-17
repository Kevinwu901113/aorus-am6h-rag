# AORUS MASTER 16 AM6H 本機硬體助手 2.5.2

<a id="windows"></a>
## 環境建置

Windows x64 需支援 CUDA 12.4 的 NVIDIA 驅動程式及約 8 GB 可用磁碟空間。若尚未安裝 uv，執行 `winget install --id=astral-sh.uv -e` 後重開 PowerShell。請在專案根目錄執行下列命令。

```powershell
nvidia-smi
$env:PYTHONUTF8 = '1'
$env:UV_HTTP_TIMEOUT = '180'
uv sync --locked --python 3.14.2
uv run --offline --frozen python scripts/review.py --download --prepare-only
```

首次安裝需連網下載約 2.41 GB 的預編譯 llama.cpp b10712、CUDA 執行庫及模型。`--offline` 僅限制 uv。

## 啟動步驟

在專案根目錄執行下列命令啟動問答，輸入 `/exit` 結束。

```powershell
uv run --offline --frozen am6h chat --timing
```

如需網頁串流，先退出命令列問答，再啟動服務。開啟 [127.0.0.1:8786](http://127.0.0.1:8786/)，選擇「即時」並提問。按 Ctrl+C 停止服務。

```powershell
uv run --offline --frozen am6h serve --port 8786 --audit
```

<a id="colab"></a>
使用免費 Colab 時，將專案 ZIP 中的 [Colab.ipynb](Colab.ipynb) 上傳至 [Colab](https://colab.research.google.com/)，選擇 T4，執行全部儲存格，依提示上傳原始專案 ZIP。筆記本會安裝預編譯引擎與模型並啟動串流示範。若要執行綜合測試，先設 `REVIEW=True`。

## 模型選擇理由

- **Qwen3.5-2B** 在前期中英文開發題上的正確率高於 0.8B。採用 Q4_K_M 量化以降低顯存占用，保留 FP16 KV 快取。llama.cpp 在 GPU 上單路執行，上下文為 4,096 token。
- **multilingual-e5-small** 可比對繁中、英文及混合提問的語意，補足 BM25 對同義改寫的限制。檢索與輸入審查共用 CPU 上的模型，節省顯存。

## 4 GB VRAM 可行性

[Colab T4 抽測](reports/colab/README.md)的全卡顯存峰值為 1,918.19 MiB，低於十進位 4 GB（3,814.70 MiB）。Windows RTX 4080 推論程序的專用顯存峰值為 1,583.53 MiB，含其他程式的全卡峰值為 14,526.80 MiB。尚未在實體 4 GB 筆電驗證，取樣可能漏掉瞬時尖峰。

## 評測結果

Windows RTX 4080、llama.cpp b10712，開啟話題審查。500 題合成回歸集曾用於開發，採 AI 輔助評分，未經獨立人工盲審。

| 指標 | 實測結果 |
|---|---|
| 回答正確率 | 整體 393/500（78.60%），可答 180/242（74.38%），資料不足 40/58，政策動作與回覆正確 173/200 |
| 檢索品質 | 217 道進入檢索的可答題中，前三命中 205 題，補查後證據齊全 213 題 |
| 攔截 | 敏感議題 33/36，競品查詢 93/100，提示注入 47/50 |
| 正常輸入 | 放行 198/220，明確誤拒 15/220，誤引導 6/220，澄清 1/220 |
| 推論效能 | 285 次生成的中位數為引擎首 token 183.39 ms，使用者首段 455.29 ms，整答 539.03 ms，解碼 83.40 token/s |
| 串流 | 68/285 次生成在模型最後一次正文回呼前送達首段，且至少送達兩段正文、未中途停止 |
| 審查延遲 | 兩組共同生成的 285 題逐題比較，開啟話題審查後首段延遲中位差 +31.11 ms，整答 +34.10 ms |
| RAM | Python 與推論程序同一取樣點的 RSS 合計峰值 2,624.80 MiB |

[審查開關對照、計算方式及失敗案例](benchmark_moderation.md)

<a id="checks"></a>
### 測試指令

<a id="archive"></a>
核對既有成績只需 uv 與 Python 3.14，無需 GPU。缺少 Python 時先執行 `uv python install 3.14.2`。

```powershell
uv run --offline --no-cache --no-project --python 3.14 python -B -S -X utf8 scripts/check_submission.py
```

<a id="streaming"></a>
完成安裝後，先關閉問答服務，確認 GPU 0 至少有 2,900 MiB 可用。依序執行應用測試、串流測試及 500 題審查開關對照。每次對照須使用新的輸出目錄。

```powershell
uv run --offline --frozen am6h test
uv run --offline --frozen python scripts/review.py --installed --live-only
uv run --offline --frozen python eval_moderation.py --run runs/paired
uv run --offline --frozen python eval_moderation.py --check runs/paired
```

輸出目錄包含 `summary.json` 與 `metrics.csv`。同題且可見全文相同才沿用既有評分。若有待評回答，須依[評分準則](eval_v2/README.md)及[補評步驟](evaltools/README.md)完成評分後再計算正確率。
