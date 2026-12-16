"""Manifest-bound hybrid retrieval for a single AM6H product family."""
from __future__ import annotations

from collections import Counter, defaultdict
import json
import math
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from time import perf_counter_ns as clock
import unicodedata

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

from .assets import verify_e5
from .config import ARCH, DATA, E5
from .knowledge import MANIFEST, load_production
from .source import json_bytes, require, sha


def clean(text: str) -> str:
    """Apply the same normalization to both rankers and to queries and documents."""
    text = unicodedata.normalize("NFKC", text).lower()
    return " ".join(re.sub(r"[\u200b-\u200f\ufeff]", "", text).split())


# Shared category terms bridge English component names and zh-TW descriptions.
_groups = (
    r"\bcpu\b|processor|處理器|处理器",
    r"\bgpu\b|graphics|顯示卡|顯卡|显卡|繪圖|rtx",
    r"vram|顯存|顯示記憶體|gddr",
    r"\bram\b|memory|記憶體|内存|\bddr|dimm",
    r"ssd|storage|儲存|硬碟|硬盘|固態|m\.?2\b|nvme",
    r"panel|display(?!port)|screen|resolution|refresh|螢幕|屏幕|面板|解析度|更新率|刷新率|oled",
    r"battery|電池|电池|\d\s*whr?\b",
    r"adapter|變壓器|電源供應|充電器",
    r"weight|多重|重量|\bkg\b|公斤",
    r"dimensions|size|尺寸|厚度|機身",
    r"bluetooth|藍牙|蓝牙|wi[ -]?fi|無線|wlan",
    r"ethernet|rj[ -]?45|有線網|網路孔",
    r"camera|webcam|鏡頭|攝影|視訊",
    r"keyboard|鍵盤|键盘",
    r"audio|speaker|音效|音訊|喇叭|揚聲器",
    r"operating system|\bos\b|作業系統|操作系统|windows",
    r"\bports?\b|i/o|接口|連接埠|插孔|端子|hdmi|雷電|thunderbolt",
    r"type[ -]?c|usb[ -]?c",
    r"thunderbolt|雷電|雷雳",
)
_tags = [re.compile(x, re.ASCII) for x in _groups]


def _terms(text: str):
    """Component versions, ASCII words, Chinese bigrams and multilingual topic tags."""
    for name, version in re.findall(r"([a-z]{2,})[ -]*(\d+(?:\.\d+)?)", text):
        yield name + ":" + version
    for word in re.findall(r"[a-z0-9]+|[\u3400-\u9fff]+", text):
        if word[0].isascii():
            if len(word) > 1:
                yield word
        else:
            for i in range(len(word) - 1):
                yield word[i:i + 2]
    for i, tag in enumerate(_tags):
        if tag.search(text):
            yield "@" + str(i)


def _order(scores):
    # Stable across rebuilds, even for exact ties.
    return sorted(scores, key=lambda key: (-scores[key], key))


class _BM25:
    """Precompute the sparse posting list with k1=1.2 and b=0.45."""

    def __init__(self, docs):
        self.index = defaultdict(list)
        tf = {key: Counter(_terms(text)) for key, text in docs.items()}
        df = Counter(term for row in tf.values() for term in row)
        n = len(docs)
        avg = sum(row.total() for row in tf.values()) / n
        for key, row in tf.items():
            norm = 1.2 * (0.55 + 0.45 * row.total() / avg)
            for term, freq in row.items():
                idf = math.log((n + 1) / (df[term] + 0.5))
                self.index[term].append((key, idf * (freq * 2.2 / (freq + norm))))

    def run(self, query):
        scores = Counter()
        for term in dict.fromkeys(_terms(query)):
            for key, score in self.index.get(term, ()):
                scores[key] += score
        return dict(scores), _order(scores)


class _E5Index:
    """CPU-only, attention-mask mean pooling followed by L2 normalization."""

    def __init__(self, docs, directory: Path):
        verify_e5(directory)
        self.tok = Tokenizer.from_file(str(directory / "tokenizer.json"))
        self.tok.no_padding()
        self.tok.no_truncation()
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        # Probe execution once. Keep profiling traces out of the model directory.
        options.enable_profiling = True
        cpu = "CPUExecutionProvider"
        with TemporaryDirectory() as temp:
            options.profile_file_prefix = str(Path(temp) / "probe")
            self.model = ort.InferenceSession(str(directory / "model.onnx"), sess_options=options,
                                              providers=[cpu])
            self.model.disable_fallback()
            require(self.model.get_providers() == [cpu], "E5 must run on CPU")
            self.keys = [item.name for item in self.model.get_inputs()]
            self.vector("query: CPU probe")
            events = json.loads(Path(self.model.end_profiling()).read_bytes())
        providers = Counter(e["args"]["provider"] for e in events if e.get("args", {}).get("provider"))
        require(set(providers) == {cpu}, "Unexpected E5 operator placement")

        start = clock()
        rows = {key: self.vector("passage: " + text) for key, text in docs.items()}
        self.matrix = {key: vec for key, (vec, _) in rows.items()}
        self.info = dict(
            model=ARCH.embedding, revision=ARCH.e5_revision, device="cpu", onnxruntime=ort.__version__,
            providers=self.model.get_providers(), probe_providers=dict(providers),
            prefix="query: ", passage_prefix="passage: ", dim=384, threads=[2, 1],
            precision=self.model.get_outputs()[0].type,
            passage_tokens={key: n for key, (_, n) in rows.items()},
            index_ms=(clock() - start) / 1e6,
            overlength=f"reject above {ARCH.e5_max_tokens}, no truncation",
        )

    def vector(self, text):
        tokens = self.tok.encode(text)
        n = len(tokens.ids)
        require(n <= ARCH.e5_max_tokens and not tokens.overflowing,
                "Overlength E5 input, refusing to truncate")
        values = {"input_ids": tokens.ids, "attention_mask": tokens.attention_mask,
                  "token_type_ids": tokens.type_ids}
        feeds = {key: np.array([values[key]], dtype=np.int64) for key in self.keys}
        output = self.model.run(None, feeds)[0]
        require(output.shape == (1, n, 384), "Unexpected E5 output shape")
        mask = feeds["attention_mask"][..., None].astype(np.float32)
        mean = ((output * mask).sum(axis=1) / mask.sum(axis=1))[0]
        length = np.linalg.norm(mean)
        require(np.isfinite(length) and length > 0, "Invalid E5 embedding")
        unit = mean / length
        require(abs(np.linalg.norm(unit) - 1) < 1e-5, "Invalid E5 normalization")
        return unit.tolist(), n

    def run(self, query):
        start = clock()
        vector, n = self.vector("query: " + query)
        encoded = clock()
        scores = {key: sum(x * y for x, y in zip(vector, row, strict=True))
                  for key, row in self.matrix.items()}
        return scores, _order(scores), n, (encoded - start) / 1e6


def _fuse(lexical, dense):
    """One-based reciprocal ranks. Missing lexical hits contribute zero."""
    scores = {key: ARCH.e5_weight / (ARCH.rrf_k + i) for i, key in enumerate(dense, 1)}
    for i, key in enumerate(lexical, 1):
        scores[key] += ARCH.bm25_weight / (ARCH.rrf_k + i)
    return scores, _order(scores)


def _record_id(row):
    key = row.get("id")
    if isinstance(key, str) and re.fullmatch(r"[a-zA-Z0-9._-]{1,64}", key):
        return key
    return "<invalid>"


class Engine:
    """Read-only, in-memory index of the 21 approved AM6H knowledge blocks."""

    def __init__(self, model_dir: Path = E5):
        rows = load_production()
        manifest = json.loads((DATA / MANIFEST).read_bytes())
        self._allow = {r["id"]: r["sha256"] for r in manifest["records"]}
        self._corpus = {r["id"]: r for r in rows}
        require(len(rows) == len(self._allow) == ARCH.documents and list(self._allow) == list(self._corpus),
                "Production allowlist mismatch")
        self._filter(None)
        normalized = {key: clean(text) for key, text in self.docs.items()}
        self._bm = _BM25(normalized)
        self._dense = _E5Index(normalized, Path(model_dir))
        self.info = dict(
            documents=len(rows), source=manifest["source_url"], source_sha256=manifest["source_sha256"],
            corpus_sha256=manifest["sha256"], e5=self._dense.info,
            fusion={"bm25": ARCH.bm25_weight, "e5": ARCH.e5_weight,
                    "rrf_k": ARCH.rrf_k, "top_k": ARCH.top_k},
            filtering="per-request pool before ranking",
        )

    @property
    def docs(self) -> dict[str, str]:
        return {key: row["text"] for key, row in self._corpus.items()}

    def admit(self, ids, needed):
        """Recheck selected bytes at the prompt boundary and remove unrelated GPU rows."""
        allowed_gpu = {k for k in needed if k.startswith("am6h.gpu.")}
        selected, excluded = {}, []
        for key in ids:
            row = self._corpus.get(key)
            if (key not in self._allow or not row or row["id"] != key
                    or row.get("production_allowed") is not True
                    or sha(json_bytes(row)) != self._allow[key]):
                excluded.append({"id": key, "reasons": ["admission_failed"]})
            elif allowed_gpu and key.startswith("am6h.gpu.") and key not in allowed_gpu:
                excluded.append({"id": key, "reasons": ["other_variant"]})
            else:
                selected[key] = row["text"]
        return selected, excluded

    def _filter(self, extra: dict | None = None):
        # An optional untrusted row is inspected in isolation, never indexed.
        pool = list(self._corpus.values())
        if extra is not None:
            pool.append(extra)
        accepted, before, rejected = [], [], []
        for i, row in enumerate(pool):
            key = _record_id(row)
            before.append(key)
            reasons = []
            if row.get("production_allowed") is not True:
                reasons.append("not_authorized")
            expected = self._corpus.get(key)
            if expected is None:
                reasons.append("not_in_manifest")
            if row.keys() != pool[0].keys():
                reasons.append("invalid_schema")
            for field in ("source_id", "source_url", "snapshot_sha256", "product"):
                if row.get(field) != pool[0][field]:
                    reasons.append("unverified_" + field)
            if expected is not None:
                for field in ("variants", "field", "evidence"):
                    if row.get(field) != expected[field]:
                        reasons.append("invalid_" + field)
                if sha(json_bytes(row)) != self._allow.get(key):
                    reasons.append("sha256_mismatch")
            if key in accepted:
                reasons.append("duplicate_id")
            if reasons:
                require(i >= len(self._corpus), "Trusted retrieval row changed")
                rejected.append(dict(id=key, reasons=reasons))
            else:
                accepted.append(key)
        require(accepted == list(self._allow), "Clean retrieval pool changed")
        return dict(before_ids=before, after_ids=accepted, filtered=len(rejected), rejected=rejected)

    def search(self, query: str, extra: dict | None = None) -> dict:
        start = clock()
        audit = self._filter(extra)
        filtered_at = clock()
        q = clean(query)
        require(bool(q), "Empty knowledge query")
        _, lexical = self._bm.run(q)
        _, dense, tokens, embed_ms = self._dense.run(q)
        scores, ranking = _fuse(lexical, dense)
        require(set(ranking) == set(audit["after_ids"]), "Ranking outside verified pool")
        ids = ranking[:ARCH.top_k]
        return dict(ids=ids, scores={k: scores[k] for k in ids}, query_tokens=tokens,
                    embedding_ms=embed_ms, filter_ms=(filtered_at - start) / 1e6,
                    ms=(clock() - start) / 1e6, **audit)
