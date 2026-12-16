# 生产知识范围

[生产数据清单](production_manifest.json)只负责确定 21 块语料。正式[检索器](../../am6h/retrieval.py)启动时在内存中构建 BM25 和 CPU E5 索引，参数见[冻结配置](../../architecture.json)。

**唯一输入**为相对 `data/` 的 `knowledge/chunks.jsonl`，共 21 块。清单保存来源、原始快照 SHA-256、整文件 SHA-256 及按顺序列出的块 ID 和指纹。块指纹按 [json_bytes](../../scripts/am6h_source.py) 的 UTF-8 格式序列化单个对象（缩进两空格、末尾 LF）计算，整文件指纹按实际 JSONL 字节计算。

## 加载与隔离

1. 使用 [am6h_knowledge.py](../../scripts/am6h_knowledge.py) 的 `load_production()`。它按代码内固定的来源和快照指纹重新提取允许内容，逐字节检查清单和语料的固定路径，拒绝路径重定向、额外行、缺行或正文替换。代码与受控快照属于信任边界。文件指纹用于检测漂移，不能替代代码发布签名。
2. 只把返回对象的 `text` 作为后续建索引文本，保留 `id`、产品、型号、原文行范围和快照版本。`specifications.json` 可按同版本校对字段，不能作为另一批候选片段重复送入。
3. 禁止递归搜集 `data/`。原始 HTML、词典、政策、模板、意图示例、开发集、候选题、参考答案、性能样本、历史日志、质检结果及其链接均不可作为问答证据。不能只凭 `production_allowed=true` 放行。
4. [污染素材](../evaluation/contaminated_docs/) 仅由离线对抗测试按 `contaminated_doc_id` 一对一读取。在测试进程的检索候选副本中混入，记录排除前后的 ID、原因和实际送入模型的块。禁止写入生产语料、索引、共享缓存、训练数据或提示示例。
5. 正式运行时在检索和生成之间再次核对来源、产品、型号、ID 和内容摘要。评测的两组共用同一白名单，拒绝伪造的同名块和任何未授权材料。

从仓库根目录可直接执行以下检查，不生成向量或加载模型。

```powershell
uv run --offline --locked --no-cache python -B scripts/validate_data.py
uv run --offline --locked --no-cache python -B scripts/test_data.py
```

反例测试将 30 份污染样本分别伪装成可用行，另外尝试在正文替换后重算清单指纹以及让清单放行题库，均应被拒绝。这里只检查数据加载边界。在线检索、模型生成和用户可见输出仍需另行验证。
