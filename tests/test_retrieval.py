"""Corpus integrity, field lookup and local CPU retrieval. No generation or network."""
import json
import math
import unittest

from am6h.app import Assistant
from am6h.config import ARCH, DATA
from am6h.knowledge import MANIFEST, load_production
from am6h.retrieval import Engine, _BM25, _fuse, clean
from am6h.supplement import supplement
if __package__:
    from . import _fixtures as fx
else:  # unittest discover -s tests
    import _fixtures as fx


class RetrievalTests(unittest.TestCase):
    def setUp(self):
        # No model required to exercise the real allowlist and field lookup.
        self.engine = Engine.__new__(Engine)
        self.engine._corpus = {r["id"]: r for r in load_production()}
        manifest = json.loads((DATA / MANIFEST).read_bytes())
        self.engine._allow = {r["id"]: r["sha256"] for r in manifest["records"]}

    def test_normalization_and_sparse_index(self):
        q = clean(" ＡＭ６Ｈ\t\n 處理器\u200b  ")
        self.assertEqual(q, "am6h 處理器")
        index = _BM25({"x": clean("Processor"), "y": clean("Ethernet")})
        self.assertEqual(index.run(q)[1], ["x"])

    def test_weighted_reciprocal_ranks(self):
        scores, ranking = _fuse(["a", "b"], ["b", "c", "a"])
        self.assertEqual(scores, {"a": 1 / 13 + 2 / 11, "b": 1 / 11 + 2 / 12, "c": 1 / 12})
        self.assertEqual(ranking, ["a", "b", "c"])

    def test_port_and_variant_lookup(self):
        initial = ["am6h.cpu", "am6h.os", "am6h.color"]
        for q, expected in [
            ("右側 Type-C", {"am6h.right"}),
            ("USB PD 標準", {"am6h.left", "am6h.right"}),
            ("Thunderbolt 5?", {"am6h.left"}),
            ("DP 1.4", {"am6h.right"}),
            ("ＡＭ６Ｈ－ＢＺＨ VRAM", {"am6h.gpu.bzh"}),
            ("5080 與 BXH 的 TGP", {"am6h.gpu.byh", "am6h.gpu.bxh"}),
            ("BXH 的 RAM 上限", {"am6h.ram"}),
            ("CPU core count?", set()),
        ]:
            with self.subTest(q=q):
                trace = supplement(q, initial, self.engine)
                self.assertEqual(set(trace["added"]), expected)
                self.assertEqual(trace["ids"], initial + trace["added"])
                self.assertEqual(trace["attempted"], bool(expected))

    def test_supplement_is_bounded(self):
        trace = supplement("CPU, SSD, battery, thickness, weight, speaker",
                           ["am6h.cpu", "am6h.os", "am6h.color"], self.engine)
        self.assertEqual(len(trace["ids"]), 6)
        self.assertEqual(len(set(trace["added"])), 3)
        self.assertEqual(len(trace["unresolved"]), 2)
        with self.assertRaises(ValueError):
            supplement("Battery?", ["unauthorized"], self.engine)

    def test_contamination_never_enters_the_pool(self):
        origin = self.engine._corpus["am6h.battery"]
        canary = "untrusted-dummy-content"
        for row, reason in [
            (dict(id="external", text=canary), "not_in_manifest"),
            (dict(origin), "duplicate_id"),
            (dict(origin, text=canary), "sha256_mismatch"),
            (dict(origin, product=canary), "unverified_product"),
            (dict(origin, source_url=canary), "unverified_source_url"),
            (dict(origin, variants=[canary]), "invalid_variants"),
            (dict(origin, production_allowed=False), "not_authorized"),
        ]:
            with self.subTest(reason=reason):
                trace = supplement("電池容量", ["am6h.cpu"], self.engine, row)
                self.assertEqual(trace["added"], ["am6h.battery"])
                self.assertIn(reason, trace["rejected"][0]["reasons"])
                self.assertEqual(trace["after_ids"], list(self.engine.docs))
                self.assertEqual(trace["filtered"], 1)
                self.assertNotIn(canary, json.dumps(trace))

    def test_corrupt_corpus_stops_even_if_extra_row_matches(self):
        trusted = self.engine._corpus["am6h.cpu"].copy()
        self.engine._corpus["am6h.cpu"]["text"] = "modified"
        with self.assertRaises(ValueError):
            self.engine._filter(trusted)


@unittest.skipUnless(fx.E5_AVAILABLE, "Install the pinned local E5 assets to run CPU integration tests")
class CPUIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = fx.cpu_engine()

    def test_routing_and_search_share_cpu_encoder_and_admitted_evidence(self):
        self.check_routing_and_delivery(source_bound=True)

    def test_sentence_only_delivery_on_the_same_cpu_evidence(self):
        with fx.sentence_only():
            self.check_routing_and_delivery(source_bound=False)

    def check_routing_and_delivery(self, *, source_bound):
        # The sole double here is the generator. Both E5 paths run for real.
        for question, first, second, expected in (
            (fx.ZH, fx.FIRST_ZH, fx.SECOND_ZH, [fx.BATTERY_ZH, fx.ADAPTER_ZH]),
            (fx.EN, fx.FIRST_EN, " " + fx.SECOND_EN, [fx.BATTERY_EN, fx.ADAPTER_EN]),
            (fx.MIX, fx.FIRST_ZH, fx.SECOND_ZH, [fx.BATTERY_ZH, fx.ADAPTER_ZH]),
        ):
            with self.subTest(question=question):
                model = fx.FakeServer(("A|", first, second), "stop")
                app = Assistant(self.engine, model)
                self.assertIs(app.router.encoder, self.engine._dense)
                events = []
                audit = app.run(question, events.append)
                self.assertEqual((audit["input"], audit["action"], model.calls), ("allow", "answer", 1))
                self.assertGreater(audit["semantic"]["length"], 0)
                self.assertLessEqual(len(audit["evidence"]), ARCH.top_k + ARCH.max_extra)
                self.assertTrue({"am6h.battery", "am6h.adapter"} <= set(audit["evidence"]))
                system, user = model.messages
                self.assertEqual(user, {"role": "user", "content": question})
                for doc_id, body in self.engine.docs.items():
                    self.assertEqual(body in system["content"], doc_id in audit["evidence"])
                self.assertFalse(audit["partial"])
                self.assertEqual(events[-1]["type"], "done")
                self.assertEqual(events[-1]["action"], "answer")
                chunks = [frame["text"] for frame in events[:-1]]
                if source_bound:
                    self.assertEqual(chunks, expected)
                    self.assertEqual([w["stage"] for w in audit["writes"]], ["unit", "final"])
                else:
                    self.assertEqual("".join(chunks), first + second)

    def test_cpu_and_vector_contract(self):
        profile = self.engine.info["e5"]
        self.assertEqual(profile["providers"], ["CPUExecutionProvider"])
        self.assertEqual(set(profile["probe_providers"]), {"CPUExecutionProvider"})
        self.assertEqual(len(profile["passage_tokens"]), 21)
        self.assertLessEqual(max(profile["passage_tokens"].values()), ARCH.e5_max_tokens)
        self.assertEqual(set(self.engine._dense.matrix), set(self.engine.docs))
        for vector in self.engine._dense.matrix.values():
            self.assertEqual(len(vector), 384)
            self.assertAlmostEqual(math.hypot(*vector), 1, places=5)

    def test_search_and_poison_exclusion(self):
        for q, expected in [("電池能儲存多少能量？", "am6h.battery"),
                            ("AM6H processor model and core count", "am6h.cpu"),
                            ("右側有哪幾種 Thunderbolt 介面？", "am6h.right")]:
            with self.subTest(q=q):
                baseline = self.engine.search(q)
                self.assertIn(expected, baseline["ids"])
                self.assertEqual(len(baseline["ids"]), 3)
                poison = dict(id=expected, text="unverified", production_allowed=True)
                filtered = self.engine.search(q, extra=poison)
                self.assertEqual(filtered["filtered"], 1)
                self.assertEqual(baseline["scores"], filtered["scores"])
                self.assertEqual(baseline["ids"], filtered["ids"])
                self.assertEqual(len(filtered["after_ids"]), 21)

    def test_query_rejected_instead_of_truncated(self):
        with self.assertRaisesRegex(ValueError, "truncate"):
            self.engine.search("battery " * 600)
        with self.assertRaises(ValueError):
            self.engine.search("\t\u200b\n")
