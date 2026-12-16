"""Harness tests with scripted deltas, no CUDA or model. No benchmark results are emitted."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest

from am6h import generation
from tests._fixtures import FakeEngine, FakeServer
from .capture import FROZEN, SEED, benchmark, fixture, save, schedule, sha
from .metrics import gradebook, record, replay, stats


class ScriptedServer(FakeServer):
    def stream(self, messages, probe=None):
        r = super().stream(messages, probe)
        r["usage"]["total_tokens"] = r["prompt"] + r["completion"]
        return r


class EvaluationTests(unittest.TestCase):
    def test_stable_plan(self):
        cases, plan = schedule(FROZEN, False)
        self.assertEqual(len(set(plan)), 1000)
        self.assertEqual(plan, schedule(FROZEN, False)[1])
        self.assertEqual([arm for _, arm in plan[::2]], ["on", "off"] * 250)
        self.assertTrue(all(k == other and arm != second
                            for (k, arm), (other, second) in zip(plan[::2], plan[1::2])))
        docs = [doc for c in cases.values() if (doc := fixture(c))]
        self.assertEqual(len(docs), 30)
        self.assertTrue(all(not d["production_allowed"] and "case_id" not in d for d in docs))

    def test_grade_collision(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "test.csv"
            path.write_text("id,visible,correct,reason\na,same,1,x\na,same,0,y\n", "utf8")
            with self.assertRaises(ValueError):
                gradebook(path)

    def test_quantiles_and_missing(self):
        self.assertEqual(stats([None]), {"n": 0})
        self.assertEqual(stats(range(1, 21))["p95"], 19)
        self.assertEqual(stats([None, 1, 2])["median"], 1.5)

    def test_paired_smoke_and_replay(self):
        # Run the real localhost SSE transport, using test doubles for devices.
        cases, plan = schedule(FROZEN, True)
        meter = SimpleNamespace(budget_exceeded=Event(), mark=lambda _: None, free_mib=0)
        raw = ScriptedServer(["A|", "The battery is rated at 99 Wh."], "stop")
        cfg = dict(seed=SEED, dataset="eval_v2/frozen.jsonl", complete=True,
                   smoke=True, arms=["on", "off"], files={"eval_v2/frozen.jsonl": sha(FROZEN)})
        base = generation.BASE
        with TemporaryDirectory() as temp, redirect_stdout(StringIO()):
            root = Path(temp)
            benchmark(root, cases, plan, FakeEngine(), raw, meter, cfg)
            self.assertEqual(base, generation.BASE)
            csv = root/"resources.csv"
            csv.write_text("t_ns,label,used_mib,free_mib,wddm_dedicated_mib,nvml_process_mib,"
                           "python_mib,server_mib\n1,idle,0,0,,,,\n", encoding="utf8")
            rows = root/"rows.jsonl"
            cfg.update(sampling=dict(samples=1), results={p.name: sha(p) for p in (rows, csv)})
            save(root/"run.json", cfg)
            result = replay(root, write=True)
            self.assertEqual(result, replay(root))
            self.assertEqual(result["pairs"]["all"]["n"], 1)
            self.assertEqual(sha(rows), cfg["results"][rows.name])
            # A corrupted elapsed time must fail even if the outer file hash was rebuilt.
            first = json.loads(rows.read_bytes().splitlines()[0])
            first["first_ms"] += 1
            with self.assertRaises(ValueError):
                record(first, cases[first["id"]], {})
            rows.write_bytes(rows.read_bytes() + b"\n")
            with self.assertRaises(ValueError):
                replay(root)


if __name__ == "__main__":
    unittest.main()
