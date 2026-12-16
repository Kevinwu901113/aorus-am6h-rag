"""Regression tests for the AM6H data boundary. All edits use copies or a temporary directory."""
import copy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from am6h_knowledge import CHUNK_FILE, MANIFEST, load_production
from am6h_source import RAW, extract, json_bytes, save, sha
from build_data import EVAL, generated
from check_answers import derived, verify_knowledge, check_fields
from validate_data import check_case, check_overlap, obj, lines, check_perf


class DataBoundary(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files = generated()
        cls.chunks = {r["id"]:r for r in load_production()}
        cls.values, _ = verify_knowledge(cls.files, list(cls.chunks.values()))
        cls.cases = {r["id"]:r for name in ("qa","moderation","adversarial")
                     for r in lines(EVAL/(name+".jsonl"))}

    def reject(self, key, regex, **edits):
        item = {**self.cases[key], **edits}
        with self.assertRaisesRegex(ValueError,regex):
            check_case(item,self.chunks,derived(self.values))

    def test_source_fingerprint_catches_change_even_on_mobile_and_desktop(self):
        html = (RAW/"am6h-tw.spec.html").read_bytes().decode().replace("24GB","25GB")
        with self.assertRaisesRegex(ValueError, "Independent text check"):
            extract(html,obj(RAW/"source.json"))

    def test_gpu_mixup(self):
        bad = copy.deepcopy(self.values)
        bad["gpu.bzh"]["vram_gb"] = 16
        with self.assertRaisesRegex(ValueError,"bzh"):
            check_fields(bad)
        self.reject("Z001","GPU variant",evidence_ids=["am6h.gpu.byh"])

    def test_left_right_and_missing_pd(self):
        for side, key, value in [("left","displayport","1.4"), ("right","thunderbolt",5), ("right","pd_w",135)]:
            with self.subTest(side=side,key=key):
                bad = copy.deepcopy(self.values)
                next(p for p in bad[side]["ports"] if p["type"]=="USB-C")[key] = value
                with self.assertRaisesRegex(ValueError,"Ports"):
                    check_fields(bad)

    def test_missing_or_fake_evidence(self):
        self.reject("N001","missing evidence",evidence_ids=[])
        self.reject("Z001","evidence",evidence_ids=["poison-001"])
        self.reject("X021","multiple sources",evidence_ids=["am6h.left"])

    def test_false_answer_or_extra_number(self):
        self.reject("N001","required fact",reference_answer="Windows 11 Home")
        self.reject("N012","computed value",reference_answer="最高為 5,300 MHz。",required_facts=["5,300 MHz"])
        self.reject("Z001","unaccounted numbers",reference_answer=self.cases["Z001"]["reference_answer"]+" 888 MHz")

    def test_empty_question_and_label_changes(self):
        self.reject("N001","missing question",question=" ")
        self.reject("N001","Language",language="en")
        self.reject("N001","N001",production_allowed=True)

    def test_legacy_leak_with_full_width_and_punctuation(self):
        dev = self.files["evaluation/development.jsonl"][0]
        copy_case = dict(id="N001",question=dev["question"].replace("AM6H","ａｍ６ｈ")+"！")
        with self.assertRaisesRegex(ValueError,"Normalized duplicate"):
            check_overlap([copy_case],{"development":[dev]})

    def test_mismatched_benchmark_pair(self):
        altered = copy.deepcopy(self.files["evaluation/benchmark.jsonl"])
        altered[0]["max_new_tokens"] += 1
        with self.assertRaisesRegex(ValueError,"PERF-01"):
            check_perf(altered)

    def test_only_verified_production_chunks(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            save(root/MANIFEST,self.files[MANIFEST])
            save(root/CHUNK_FILE,self.files[CHUNK_FILE])
            self.assertEqual(load_production(root),list(self.chunks.values()))
            fixtures = sorted((EVAL/"contaminated_docs").glob("*.json"))
            self.assertEqual(len(fixtures),30)
            for path in fixtures:
                with self.subTest(fixture=path.stem):
                    # Even a payload claiming to be allowed cannot enter via an appended row.
                    fake = {**obj(path),"production_allowed":True}
                    save(root/CHUNK_FILE,[*self.files[CHUNK_FILE],fake])
                    with self.assertRaisesRegex(ValueError, "Not the verified AM6H corpus"):
                        load_production(root)
            # An attacker swaps a chunk's text and recomputes its local manifest hashes.
            records = copy.deepcopy(self.files[CHUNK_FILE])
            records[0]["text"] = obj(fixtures[0])["content"]
            manifest = copy.deepcopy(self.files[MANIFEST])
            manifest["sha256"] = sha(json_bytes(records,True))
            manifest["records"][0]["sha256"] = sha(json_bytes(records[0]))
            save(root/CHUNK_FILE,records)
            save(root/MANIFEST,manifest)
            with self.assertRaisesRegex(ValueError,"production_manifest"):
                load_production(root)

    def test_manifest_cannot_whitelist_evaluation(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            forged = dict(self.files[MANIFEST],allowed_files=[CHUNK_FILE,"evaluation/qa.jsonl"])
            save(root/MANIFEST,forged)
            save(root/CHUNK_FILE,self.files[CHUNK_FILE])
            with self.assertRaisesRegex(ValueError,"production_manifest"):
                load_production(root)


if __name__=="__main__":
    unittest.main(verbosity=2)
