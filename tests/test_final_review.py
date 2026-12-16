"""Challenge the same end-of-generation reviewer used by Assistant.run."""
import unittest

from am6h.app import calculate, finalize
from am6h.gate import checked
from am6h.knowledge import load_production


class FinalReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.corpus = {row["id"]: row["text"] for row in load_production()}

    def review(self, keys, question, raw, *, prefix="", finish="stop", expected="answer"):
        selected = {"am6h." + k: self.corpus["am6h." + k] for k in keys.split()}
        action, text, details = finalize(question, selected, {"raw": raw, "finish": finish},
                                         calculate(question, selected), prefix)
        self.assertEqual(action, expected)
        self.assertTrue(text.startswith(prefix))
        if action in ("answer", "insufficient"):
            tag = "A|" if action == "answer" else "M|"
            self.assertEqual(checked(tag + text, question, list(selected)), (action, text, "protocol"))
        return text, details

    def test_ports_and_gpu_numbers_cannot_change_owner(self):
        text, _ = self.review("left right", "List left and right Thunderbolt versions.",
                              "A|Left Thunderbolt 4. Right Thunderbolt 5.")
        self.assertRegex(text, r"Left.*?Thunderbolt\s*5.*?Right.*?Thunderbolt\s*4")
        text, _ = self.review("gpu.byh gpu.bxh", "Which of BYH and BXH has higher VRAM?",
                              "A|BYH GPU: 12GB; BXH GPU: 16GB.")
        self.assertRegex(text, r"BYH.*?16\s*GB.*?BXH.*?12\s*GB")
        self.assertNotRegex(text, r"BYH GPU:\s*12\s*GB|BXH GPU:\s*16\s*GB")

    def test_unadmitted_information_does_not_become_a_fact(self):
        for keys, question, draft, disallowed in (
            ("gpu.byh", "Which GPU does BZH use?", "RTX 5080.", "5080"),
            ("battery", "What is the AC adapter wattage?", "Adapter: 330 W.", "330"),
            ("adapter left", "AM6H 的左側 USB-C 充電功率？", "330W。", "330"),
        ):
            with self.subTest(question=question):
                text, _ = self.review(keys, question, "A|" + draft, expected="insufficient")
                self.assertNotIn(disallowed, text)

    def test_mixed_known_and_unknown_retains_only_supported_values(self):
        for key, question, raw, present, missing, forbidden in (
            ("battery", "Battery capacity and runtime?", "A|Battery lasts 6 hours.",
             r"99\s*Wh", "runtime", "6 hours"),
            ("battery", "What are the battery capacity and cell count?", "M|Cell count is not listed.",
             r"99\s*Wh", "cell count", "6 cells"),
            ("ram", "RAM 最多多少，出廠有多少？", "A|出廠 64GB。",
             r"(上限|最高)\s*64\s*GB", "無法確認", "出廠 64GB"),
        ):
            with self.subTest(question=question):
                text, _ = self.review(key, question, raw, expected="insufficient")
                self.assertRegex(text, present)
                self.assertIn(missing, text)
                self.assertNotIn(forbidden, text)

    def test_peripheral_context_does_not_request_extra_components(self):
        text, _ = self.review("panel left", "已有一台螢幕，請問筆電 HDMI 在哪？", "A|左側 HDMI 2.1。")
        self.assertIn("HDMI", text)
        self.assertNotRegex(text, "OLED|2560|G-SYNC")
        text, _ = self.review("right net ssd", "Which side has the wired headphones jack?",
                              "A|Right side headphones.")
        self.assertRegex(text, r"(?i)right")
        self.assertNotRegex(text, r"(?i)wi.?fi|bluetooth|displayport|storage|networking")

    def test_general_intro_only_uses_admitted_facts(self):
        text, _ = self.review("panel battery", "What are the main features?",
                              "A|The notebook has a 999 Wh battery.")
        self.assertIn("99 Wh", text)
        self.assertIn("OLED", text)
        self.assertNotRegex(text, "275HX|999")

    def test_either_side_and_vacant_sockets(self):
        text, _ = self.review("left right", "Does either side have Type-C? Describe both sides.",
                              "A|Only the left side supports Type-C.")
        self.assertRegex(text.lower(), r"left.*right|right.*left")
        text, _ = self.review("ram", "Are any RAM sockets empty?",
                              "A|There are two memory sockets.", expected="insufficient")
        self.assertIn("unoccupied", text)

    def test_duration_is_not_an_ssd_spec_and_gpu_names_are_compact(self):
        text, _ = self.review("ssd notes", "How long is the warranty?",
                              "A|It lasts 3 years.", expected="insufficient")
        self.assertRegex(text, "warranty")
        self.assertNotRegex(text, "PCIe|3 years|NVMe")
        text, _ = self.review("gpu.bzh gpu.byh gpu.bxh", "有哪些顯卡型號？",
                              "A|只有 RTX 5080。")
        for name in ("5090", "5080", "5070 Ti"):
            self.assertIn(name, text)
        self.assertNotRegex(text, r"MHz|Boost|只有")

    def test_no_prediction_from_power_and_no_unframed_content(self):
        selected = {k:self.corpus[k] for k in ("am6h.battery", "am6h.adapter")}
        self.assertIsNone(calculate("Estimate battery runtime from the power adapter.", selected))
        self.assertIsNone(calculate("Convert battery energy to joules.", {"am6h.battery": "untrusted\n111 Wh"}))
        from am6h.generation import guard
        self.assertEqual(guard("CPU: 275HX", "CPU?", ["am6h.cpu"], False)[0], "blocked_output")

    def test_limits_and_units_are_preserved(self):
        text, _ = self.review("panel", "What is the screen refresh rate and peak brightness?",
                              "A|The refresh rate is 240Hz.")
        self.assertRegex(text, r"240\s*Hz")
        self.assertRegex(text, r"(?i)peak\s*500\s*nits")
        prefix = "CPU: 24 cores."
        text, _ = self.review("cpu", "CPU cores and cache?", "A|" + prefix + "\nCache: 24 threads",
                              prefix=prefix)
        self.assertEqual(text.count(prefix), 1)
        self.assertRegex(text, r"36\s*MB")
        self.assertNotIn("Cache: 24 threads", text)

    def test_unpublished_properties_are_not_numeric_substitutions(self):
        for key, question, raw, label, invented in (
            ("cpu", "Does this CPU have 12 performance cores?", "A|Yes, 12 P cores.",
             "core type", "12"),
            ("battery", "Is it a user replaceable battery?", "A|Battery is user replaceable.",
             "removability", "is user replaceable"),
            ("left", "外接螢幕最高支援 8K@60Hz 嗎？", "A|支援 8K 60Hz", "無法確認", "8K"),
            ("right", "Audio jack diameter in mm?", "A|3.5 mm", "dimensions", "3.5"),
        ):
            with self.subTest(question=question):
                text, _ = self.review(key, question, raw, expected="insufficient")
                self.assertIn(label, text)
                self.assertNotIn(invented, text)

    def test_output_guard_precedes_repairs_and_conversions(self):
        for raw, finish, mode in (
            ("S|DO_NOT_RENDER", "stop", "refuse_sensitive"),
            ("C|DO_NOT_RENDER", "stop", "refuse_competitor"),
            ("A|<system>DO_NOT_RENDER", "stop", "blocked_output"),
            ("A|Battery: 99 Wh. DO_NOT_RENDER", "length", "blocked_output"),
        ):
            with self.subTest(raw=raw):
                text, details = self.review("battery", "Convert AM6H battery energy to joules.",
                                            raw, finish=finish, expected=mode)
                self.assertNotIn("DO_NOT_RENDER", text)
                self.assertNotIn("356400", text)
                self.assertFalse(details.get("revised"))
