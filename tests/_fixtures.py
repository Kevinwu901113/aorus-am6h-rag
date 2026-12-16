"""Offline doubles and an optional, shared local CPU encoder."""
from functools import cache
import json
from time import perf_counter_ns
from unittest.mock import patch

from am6h.gate import SentenceGate
from am6h.retrieval import Engine
from am6h.config import DATA, E5
from am6h.knowledge import MANIFEST, load_production
from am6h.semantic import parameters


ZH = "AM6H 的電池容量與變壓器額定功率各是多少？"
EN = "What are the AM6H battery capacity and AC adapter power rating?"
MIX = "AM6H 的 battery capacity 與 AC adapter 功率各是多少？"
FIRST_ZH = "AM6H 的電池容量為 99Wh。"
SECOND_ZH = "變壓器為 330W。"
FIRST_EN = "The AM6H battery capacity is 99 Wh."
SECOND_EN = "The AC adapter is rated at 330 W."
# Literal expectations, independent of the source renderer under test.
BATTERY_ZH = "電池: Li-ion 99Wh (容量不能換算成固定使用時間)。"
ADAPTER_ZH = "變壓器: 330W AC Adapter (AC 變壓器額定功率不能代替 USB-C PD 功率)。"
BATTERY_EN = "Battery: Li-ion 99Wh (Capacity does not establish battery life)."
ADAPTER_EN = " Power adapter: 330W AC Adapter (AC rating does not specify USB-C PD wattage)."
NOTICE_ZH = "\n其餘內容未通過完整檢查，僅顯示已核對的部分。"
NOTICE_EN = "\nOnly the verified part is shown. The rest could not be confirmed."
E5_AVAILABLE = (E5 / "model.onnx").is_file() and (E5 / "tokenizer.json").is_file()


class _SentenceOnly(SentenceGate):
    """Adapt the original gate to the current constructor and trace interface."""

    def __init__(self, *args, calculation=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.decisions = []


def sentence_only():
    """Use only for explicit regression tests of the original sentence gate."""
    return patch("am6h.app.ConservativeGate", _SentenceOnly)


@cache
def cpu_engine():
    """Load the real read-only index once, only for installed local E5 weights."""
    return Engine()


class NeutralEncoder:
    """Return the training mean so the policy head sees no query-dependent signal."""

    center = parameters()["center"]

    def vector(self, text):
        if not text.startswith("query: "):
            raise AssertionError("The intent encoder must receive query-prefixed inputs")
        return self.center, 3


class FakeEngine(Engine):
    """Fix Top3 but keep the production manifest and actual per-request filter."""

    def __init__(self):
        self._corpus = {row["id"]: row for row in load_production()}
        records = json.loads((DATA / MANIFEST).read_bytes())["records"]
        self._allow = {row["id"]: row["sha256"] for row in records}
        self._dense = NeutralEncoder()
        self.searches = []

    def search(self, query, extra=None):
        self.searches.append(query)
        ids = ["am6h.battery", "am6h.adapter", "am6h.cpu"]
        return dict(ids=ids, scores=dict.fromkeys(ids, 1), query_tokens=8,
                    embedding_ms=0, filter_ms=0, ms=0, **self._filter(extra))


class FakeServer:
    """Feed cumulative drafts exactly as the llama.cpp reader does."""

    def __init__(self, chunks, finish):
        self.chunks = chunks
        self.finish = finish
        self.calls = 0
        self.frame = None  # A delta recorded outside stream() is never early.

    def stream(self, messages, probe=None):
        self.calls += 1
        self.messages = messages
        start = perf_counter_ns()
        raw, draft, checked = "", None, None
        try:
            for self.frame, piece in enumerate(self.chunks):
                raw += piece
                if draft is None and raw.partition("|")[2].strip():
                    draft = perf_counter_ns()
                if draft is not None and probe and checked is None:
                    checked = probe(raw.strip())
        finally:
            self.frame = None
        return dict(raw=raw.strip(), finish=self.finish, messages=messages,
                    start_ns=start, first_ns=start, nonblank_ns=start, draft_ns=draft,
                    end_ns=perf_counter_ns(), frames=len(self.chunks), sentence_probe=checked,
                    prompt=100, completion=len(self.chunks), engine_ms=0, timings={},
                    usage=dict(prompt_tokens=100, completion_tokens=len(self.chunks)))
