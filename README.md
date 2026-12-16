# AORUS MASTER 16 AM6H 本機硬體助手

以[技嘉台灣官方規格頁](https://www.gigabyte.com/tw/Laptop/AORUS-MASTER-16-AM6H/sp)為唯一產品資料來源，支援繁體中文、英文及中英混合提問。**2.5.2** 採用固定 RAG、單次生成與分段審查。安裝完成後可離線問答，無需 API 金鑰。

| 想做的事 | 入口 |
|---|---|
| 沒有 GPU，先核對提交內容與成績 | [離線重算](#archive) |
| 在 NVIDIA 筆電提問或查看串流 | [Windows 快速啟動](#windows) · [串流測試](#streaming) |
| 以免費 T4 從零安裝 | [Colab 步驟](#colab) · [T4 實測紀錄](reports/colab/README.md) |
| 重新執行評測 | [測試指令](#checks) · [審查開關比較與失敗案例](benchmark_moderation.md) |

<a id="archive"></a>
## 不載入模型，核對既有成績

在含 [pyproject.toml](pyproject.toml) 和 [uv.lock](uv.lock) 的倉庫根目錄執行。需要 [uv](https://docs.astral.sh/uv/getting-started/installation/) 及 Python 3.14。缺少 Python 時，先連網執行 `uv python install 3.14.2`。

```sh
uv run --offline --no-cache --no-project --python 3.14 python -B -S -X utf8 scripts/check_submission.py
```

這個[唯讀檢查](scripts/check_submission.py)會核對 [SHA-256 清單](SHA256SUMS)、正式版執行檔案、Windows 1,000 次回應與 T4 紀錄，依保存的判分重算指標。若要用模型重新作答，請用下方 GPU 測試指令。

<a id="windows"></a>
## Windows 快速啟動

需要 Windows x64、支援 CUDA 12.4 的 NVIDIA 驅動與約 8 GB 可用磁碟空間。尚未安裝 uv 時可使用 `winget install --id=astral-sh.uv -e`，再重開 PowerShell。

```powershell
nvidia-smi
$env:PYTHONUTF8 = '1'
$env:UV_HTTP_TIMEOUT = '180'
uv sync --locked --python 3.14.2
uv run --offline --frozen python scripts/review.py --download --prepare-only
uv run --offline --frozen am6h chat --timing
```

`--offline` 只限制 uv。`--download` 會從 GitHub Releases 與 Hugging Face 下載約 2.41 GB 的預編譯 llama.cpp b10712、CUDA 執行庫及模型，並檢查 SHA-256。無需編譯。再次啟動只需最後一行。每次提問獨立，輸入 `/exit` 退出。[本地匯入、版本與故障排查](docs/operations.md#assets)

<a id="streaming"></a>
### 查看真實串流

先退出 `chat`，避免重複載入模型。以以下指令啟動後，開啟 [127.0.0.1:8786](http://127.0.0.1:8786/)，用 Ctrl+C 關閉服務。

```powershell
uv run --offline --frozen am6h serve --port 8786 --audit
```

選「即時」並送出「AM6H 左右兩側的 Type-C 各支援哪一代 Thunderbolt？」。展開「查看每段接收時間」，對照左側 Thunderbolt 5、右側 Thunderbolt 4。也可在另一個終端機使用同一個服務。

```powershell
uv run --offline --frozen am6h ask "What is the AM6H battery capacity? Also give the AC adapter rating." --port 8786 --timing
```

網頁「逐字」是顯示動畫。**完整串流**要求用戶端在模型最後一次正文回呼前已收到首段，整次至少兩段有效正文且沒有部分中止。高風險請求或相依條件需要等候終審，部分回答只交付一段。[原始 SSE](reports/conservative/paired/rows.jsonl) 記錄 `frames[*].received_ns` 與 `audit.last_body_ns`。[逐題對照](reports/conservative/comparison.csv)可核實時序。開啟 `--audit` 會在 `runs/audit.jsonl` 記錄決策和來源，省略問題及回答原文。[介面與計時](docs/operations.md#streaming)

<a id="colab"></a>
## 免費 Colab T4 免編譯復驗

1. 保留原始專案 ZIP，從解壓的副本取出 [Colab.ipynb](Colab.ipynb)。在 [Colab](https://colab.research.google.com/) 上傳筆記本，選用免費 T4。ZIP 可含一層倉庫目錄，請勿把 `.git`、虛擬環境或模型重新壓入。
2. 預設安裝後示範串流問答。要做 11 項功能檢查，先設 `SMOKE=True`。要綜合復驗，設 `REVIEW=True`，包含歸檔重算、功能測試、單元測試、一題審查開關對照及 39 題實測。
3. 全部執行，依提示選取原始 ZIP，或先放到 `/content/AM6H-2.5.2.zip`。Linux 自動安裝預編譯 b13171 與 CUDA 12.8 執行庫。首次預熱可能需數分鐘。復驗結束後依 `RESULT` 提示下載結果包。無需掛載 Drive。

<a id="checks"></a>
## 測試與評測

完成安裝後，在根目錄執行。GPU 評測前關閉問答服務，確認 GPU 0 至少有 2,900 MiB 可用。每次採集使用全新輸出目錄。

| 目的 | 指令 |
|---|---|
| 模型、引擎和 21 個知識區塊 | `uv run --offline --frozen am6h doctor` |
| 資料及標注一致性 | `uv run --offline --frozen python scripts/validate_data.py` |
| 應用測試 | `uv run --offline --frozen am6h test` |
| 11 項 HTTP/SSE 實測 | `uv run --offline --frozen python scripts/review.py --installed --live-only` |
| 綜合復驗，含 39 題實測 | `uv run --offline --frozen python scripts/review.py --installed --review` |
| 500 題逐題開關話題審查，共 1,000 次請求 | `uv run --offline --frozen python eval_moderation.py --run runs/paired` |
| 重算上述新紀錄 | `uv run --offline --frozen python eval_moderation.py --check runs/paired` |

查看輸出目錄的 `summary.json` 與 `metrics.csv`。同題、相同可見全文才可沿用裁決。新文本可能留下 `pending`，須依[評分準則](eval_v2/README.md)補評後才能報告準確率。[評測器操作](evaltools/README.md) · [各類測試](tests/README.md) · [進階指令](docs/operations.md#checks)

## 設計與驗收依據

| 項目 | 實作及取捨 |
|---|---|
| 資料解析 | [規格區 HTML 快照](data/README.md)保留表格、型號尾碼和註腳。[解析](am6h/source.py)及[切塊](am6h/knowledge.py)後，只讀取[生產清單](data/indexes/production_manifest.json)的 21 塊。測試污染素材獨立存放。 |
| 自建檢索 | [Python 實作](am6h/retrieval.py)的 BM25 與 CPU multilingual-e5-small 共用語料。384 維精確比對，加權 RRF 為 2:1、k=10，先取前三，再依缺少的欄位[補查](am6h/supplement.py)一輪，最多增加三塊。 |
| 推論最佳化 | [單路 llama.cpp](am6h/inference.py) 將 Qwen3.5-2B Q4_K_M 常駐 GPU。4 位元權重節省顯存，保留 FP16 KV 降低量化誤差。上下文 4,096，生成上限 160 token。E5 留在 CPU，避免第二份 GPU 模型負載。[架構說明](design_review.md) · [鎖定參數](architecture.json) |
| 審查與安全 | [主流程](am6h/app.py)依序處理輸入意圖、檢索來源、生成限制、輸出審查，並記錄決策。規則結合 CPU E5 分類與語境，區分競品比較和正常配件問題。[政策與邊界](moderation_policy.md) · [品牌與別名](data/moderation/competitors.json) · [五類對抗結果](benchmark_moderation.md#五类对抗式测试) |
| 評測 | [評測入口](eval_moderation.py)採集真實服務回應。[凍結題組](eval_v2/frozen.jsonl)涵蓋三種語言形式、同義改寫、間接詢問、注入及資料污染。[測試](tests/)另含邊界及回歸案例。 |

切塊、索引、檢索、生成控制與審查皆由 Python 實作，未使用高階 RAG 框架。ONNX Runtime 執行編碼器，NumPy 負責矩陣運算，tokenizers 負責模型分詞。

## 2.5.2 成績與限制

Windows RTX 4080、b10712，合成回歸集 500 題。話題審查開關兩組各實跑一次。以下為開啟後的結果。[完整比較](benchmark_moderation.md) · [逐題答案](reports/conservative/paired/metrics.csv) · [串流檢查](reports/conservative/README.md)

| 指標 | 實測 |
|---|---|
| 最終回答 | 整體 **393/500（78.60%）**，可答 **180/242（74.38%）**，資料不足 40/58，政策動作與回覆正確 173/200 |
| 檢索 | 217 道進入檢索的可答題中，前三命中 205，補查後證據齊全 213。仍有 33 題證據齊全卻答錯 |
| 攔截與誤拒 | 敏感阻止 33/36、競品 93/100、注入 47/50。正常可答輸入放行 198/220，明確誤拒 15/220，另有誤引導 6 題、澄清 1 題 |
| 速度與用量 | 285 次生成，215 次零調用。生成時引擎首 token 中位 183.39 ms，客戶端首段 455.29 ms，整答 539.03 ms，解碼 83.40 token/s。整套題共 205,511 token |
| 串流及審查成本 | 68/285 次生成完整串流。共同生成題逐題比較，開啟話題審查後首段延遲中位差 +31.11 ms，整答 +34.10 ms |
| 記憶體 | 推論進程專用顯存峰值 1,583.53 MiB，Python 與推論進程同時點 RSS 合計峰值 2,624.80 MiB |

**4 GB 的證據範圍**　[免費 T4 抽測](reports/colab/README.md)全卡峰值 1,918.19 MiB，低於十進位 4 GB（3,814.70 MiB）。Windows 共用顯卡另有其他程式，全卡峰值 14,526.80 MiB。[低可用顯存冷啟動](reports/memory/cold4.md)屬於 2.5.1。尚未在實體 4 GB 筆電驗證，採樣可能漏掉瞬時尖峰。

這批題已用於開發，採 AI 輔助判分，缺少獨立人工盲審。兩題部分中止依實際可見內容計分，若全判錯則為 391/500。結果反映這批題上的表現，仍有誤拒、漏判與多條件漏答。
