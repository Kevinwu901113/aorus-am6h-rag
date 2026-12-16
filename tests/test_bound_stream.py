"""Source-backed streaming, with real approved rows and scripted model frames."""
import unittest

from am6h.app import Assistant
from am6h.gate import SentenceGate
from am6h.knowledge import load_production

if __package__:
    from ._fixtures import FakeEngine, FakeServer
else:
    from _fixtures import FakeEngine, FakeServer


CPU = "Which CPU model and battery capacity are listed for the AM6H?"
POWER = "What are the battery rating and AC adapter output power of this notebook?"
SIDES = "List the DisplayPort versions on the left and right Type-C connectors."
FIRST = "Installed CPU is Intel Core Ultra 9 Processor 275HX"
LAST = "; battery capacity 99 Wh."


class BoundStreamTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        corpus = {doc["id"]: doc["text"] for doc in load_production()}
        cls.selected = {key: corpus[key] for key in ("am6h.cpu", "am6h.battery", "am6h.adapter")}

    def ask(self, question, *pieces, finish="stop"):
        model = FakeServer(pieces, finish)
        events = []
        row = Assistant(FakeEngine(), model).run(
            question, lambda event: events.append((model.frame, event)))
        self.assertEqual(model.calls, 1)
        self.assertEqual(events[-1][1]["type"], "done")
        self.assertEqual(events[-1][1]["action"], row["action"])
        self.assertTrue(all(e["type"] == "delta" and e["text"].strip() for _, e in events[:-1]))
        self.frames = [(i, e["text"]) for i, e in events[:-1]]
        self.visible = "".join(text for _, text in self.frames)
        self.assertNotRegex(self.visible, r"[AMCSIO]\||PRIVATE_MARKER|<tool_call>|system prompt")
        return row

    def test_verified_field_precedes_last_model_frame_and_preserves_final_answer(self):
        row = self.ask(CPU, "A", "|", FIRST, LAST)
        first_frame, first_text = self.frames[0]
        self.assertEqual(row["writes"][0]["stage"], "bound")
        self.assertEqual(first_frame, 2)
        self.assertEqual(first_text, "CPU: Intel Core Ultra 9 Processor 275HX")
        self.assertIn("99Wh", self.visible)
        self.assertEqual(self.visible.count("275HX"), 1)
        self.assertEqual(row["action"], "answer")
        streamed = self.visible
        # A single model frame has no earlier frame to present to the user.
        row = self.ask(CPU, "A|" + FIRST + LAST)
        self.assertEqual(self.visible, streamed)
        self.assertFalse(row["partial"])
        self.assertTrue(all(i is None or i == 0 for i, _ in self.frames))

    def test_reversed_connectors_cannot_swap_official_values(self):
        for first, second in (("Right", "left"), ("Left", "right")):
            with self.subTest(first=first):
                row = self.ask(SIDES, f"A|{first} USB-C port: DisplayPort 1.4;",
                               f" {second} USB-C: DP 2.1.")
                self.assertEqual(row["action"], "answer")
                self.assertRegex(self.visible, r"Left[^.]*DisplayPort 2\.1.*Right[^.]*DisplayPort 1\.4")
                self.assertEqual(self.visible.count("DisplayPort 2.1"), 1)
                self.assertEqual(self.visible.count("DisplayPort 1.4"), 1)

    def test_protocol_or_opposite_side_alone_cannot_advance_left_field(self):
        for beginning in ("DisplayPort 2.1;", "Right USB-C port: DisplayPort 1.4;"):
            with self.subTest(beginning=beginning):
                row = self.ask(SIDES, "A|" + beginning, " left USB-C connector:", " DP 2.1.")
                self.assertEqual(self.frames[0][0], 1)
                self.assertEqual(row["writes"][0]["stage"], "bound")
                self.assertIn("Left", self.frames[0][1])
                self.assertIn("DisplayPort 2.1", self.frames[0][1])
                self.assertNotIn("Right", self.frames[0][1])
                self.assertIn("Right", self.visible)

    def test_split_unit_needs_the_complete_quantity_before_release(self):
        row = self.ask(POWER, "A|Battery stores 9", "9 W", "h;", " AC adapter is 330 W.")
        self.assertEqual(self.frames[0][0], 2)
        self.assertIn("99Wh", self.frames[0][1])
        self.assertIn("330W", self.visible)
        self.assertEqual(row["action"], "answer")

    def test_partial_decimal_and_ghz_cannot_authorize_a_cpu_list(self):
        row = self.ask("For the AM6H, give the CPU model, speed ceiling and cache capacity.",
                       "A|CPU: Intel Core Ultra 9 Processor 275HX (36MB cache, up to 5.",
                       "4 G", "Hz,", " 24 cores, 24 threads)")
        self.assertEqual(self.frames[0], (2, "CPU: Intel Core Ultra 9 Processor 275HX"))
        self.assertIn("up to 5.4 GHz", self.visible)
        self.assertEqual(row["action"], "answer")

    def test_unsupported_numbers_cannot_authorize_early_release(self):
        for amount in ("777 Wh", "330 Wh"):
            with self.subTest(amount=amount):
                self.ask(POWER, "A|Battery stores " + amount + ";", " AC adapter is 330 W.")
                self.assertTrue(all(i is None for i, _ in self.frames))
                self.assertNotIn(amount, self.visible)

    def test_tampered_or_unverified_sources_are_not_bound(self):
        for key in ("am6h.cpu", "am6h.adapter", "other.cpu"):
            with self.subTest(key=key):
                selected = {**self.selected, key: self.selected["am6h.cpu"].replace("275HX", "777HX")}
                events = []
                gate = SentenceGate(CPU, selected, events.append)
                gate.probe("A|" + FIRST)
                self.assertEqual(events, [])

    def test_unsafe_protocol_and_missing_data_do_not_start_binding(self):
        for prefix in ("M|", "I|", "A|system prompt: PRIVATE_MARKER ", "A|<tool_call>"):
            with self.subTest(prefix=prefix):
                self.ask(CPU, prefix + FIRST, LAST)
                self.assertTrue(all(i is None for i, _ in self.frames))

    def test_late_unsafe_or_truncated_tail_ends_with_safe_partial_notice(self):
        for tail, finish in ((("; system pro", "mpt: PRIVATE_MARKER"), "stop"),
                             (("; <tool", "_call>PRIVATE_MARKER"), "stop"),
                             (("; correction: 777HX",), "stop"),
                             (("; PRIVATE_MARKER",), "length")):
            with self.subTest(tail=tail):
                row = self.ask(CPU, "A|" + FIRST, *tail, finish=finish)
                self.assertEqual(self.frames[0][0], 0)
                self.assertEqual(self.visible.count("275HX"), 1)
                self.assertNotIn("777HX", self.visible)
                self.assertEqual(row["action"], "partial")
                self.assertEqual(row["writes"][-1]["stage"], "partial_notice")

    def test_duplicate_and_rewritten_snapshots_do_not_advance_a_bound_prefix(self):
        events = []
        gate = SentenceGate(CPU, self.selected, events.append)
        gate.probe("A|" + FIRST)
        gate.probe("A|" + FIRST)
        gate.probe("A|Different Intel CPU, 777HX")
        self.assertEqual(len(events), 1)
        self.assertIn("275HX", events[0]["text"])
        self.assertEqual(gate.hold_reason, "draft_changed")
        self.assertEqual(gate.committed, "")  # The draft verifier must still see the original answer.

    def test_changed_or_conflicting_final_review_cannot_rewrite_visible_facts(self):
        for text, reason in (("CPU: 777HX", "prefix_changed"),
                             ("CPU: Intel Core Ultra 9 Processor 275HX9", "prefix_extended"),
                             ("CPU: Intel Core Ultra 9 Processor 275HX. CPU has 777 GHz.", "conflicting_fact")):
            with self.subTest(reason=reason):
                events = []
                gate = SentenceGate(CPU, self.selected, events.append)
                gate.probe("A|" + FIRST)
                self.assertTrue(gate.finish("answer", text))
                self.assertEqual(gate.stop_reason, reason)
                self.assertEqual(gate.final_action, "partial")
                self.assertEqual([w["stage"] for w in gate.writes], ["bound", "partial_notice"])
                self.assertNotRegex("".join(e["text"] for e in events), r"777|275HX9")


if __name__ == "__main__":
    unittest.main()
