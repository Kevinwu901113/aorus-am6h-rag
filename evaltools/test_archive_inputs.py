"""Offline integrity and replay isolation tests. Only disposable copies are changed."""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from . import archive_inputs as archive
from . import archive251
from .metrics import reference_grades, replay


class ArchiveTests(unittest.TestCase):
    def test_tampering(self):
        root = archive.ROOT
        with TemporaryDirectory() as folder:
            dest = Path(folder)
            names = {archive.LOCK, *archive.original_inputs(root), *archive.runtime_files(root)}
            for name in names:
                (dest / name).parent.mkdir(exist_ok=True, parents=True)
                shutil.copyfile(root / name, dest / name)
            for directory in ("original_v25", "paired", "holdout", "decisions"):
                shutil.copytree(root / "reports" / directory, dest / "reports" / directory)
            snapshots = archive.check(dest)
            self.assertIn("architecture.json", snapshots)
            for path in (dest / "architecture.json", dest / "am6h/config.py", dest / archive.LOCK,
                         dest / "eval_v2/holdout.jsonl", dest / "reports/holdout/run.json",
                         dest / "reports/paired/grades.csv", archive.snapshot(dest, "architecture.json")):
                with self.subTest(path=path):
                    original = path.read_bytes()
                    path.write_bytes(original + b"changed")
                    with self.assertRaises(ValueError):
                        archive.check(dest)
                    path.write_bytes(original)
            self.assertEqual(archive.check(dest), snapshots)

    def test_ordinary_replays_do_not_use_snapshots(self):
        with TemporaryDirectory() as folder, redirect_stdout(StringIO()):
            copied = Path(folder) / "reports/holdout"
            shutil.copytree(archive.ROOT / "reports/holdout", copied)
            self.assertIn("architecture.json", replay(copied)["changed_inputs"])

    def test_archive_cannot_be_rewritten(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            for suite in ("reports/paired", "reports/holdout", *archive251.EVALUATIONS):
                with self.subTest(suite=suite), patch("evaltools.metrics.ROOT", root), \
                        self.assertRaisesRegex(ValueError, "read-only"):
                    replay(root / suite, write=True)

    def test_revision_rejects_changed_reports_inputs_and_snapshots(self):
        root = archive.ROOT
        copies = archive251.check(root)
        self.assertIn("architecture.json", copies)
        for path in (root / archive251.COLD / "samples.csv",
                     root / archive251.ADVERSARIAL / "run.json",
                     root / "reports/revision/consumer/grades.csv",
                     root / "eval_v2/frozen.jsonl", copies["architecture.json"]):
            # Inject a mismatched digest only. Do not touch the original files.
            def altered(p):
                return "0"*64 if p == path else archive.digest(p)
            with self.subTest(path=path), patch.object(archive251, "digest", altered), \
                    self.assertRaises(ValueError):
                archive251.check(root)
        with self.assertRaisesRegex(ValueError, "original"):
            archive251.refresh(root / archive.LOCK)

    def test_revision_copy_does_not_get_a_snapshot(self):
        with TemporaryDirectory() as folder, redirect_stdout(StringIO()):
            copied = Path(folder) / "reports/revision/holdout"
            shutil.copytree(archive.ROOT / "reports/revision/holdout", copied)
            self.assertIn("architecture.json", replay(copied)["changed_inputs"])

    def test_paired_grade_precedence(self):
        dataset = "eval_v2/frozen.jsonl"
        checksum = archive.digest(archive.ROOT / dataset)
        with TemporaryDirectory() as folder:
            root = Path(folder)
            for version in ("revision", "conservative"):
                dest = root/"reports"/version/"paired"
                dest.mkdir(parents=True)
                for name in ("run.json", "summary.json", "grades.csv"):
                    shutil.copyfile(archive.ROOT/"reports/revision/paired"/name, dest/name)
                self.assertEqual(reference_grades(root, dataset, checksum), dest/"grades.csv")
            self.assertIsNone(reference_grades(root, dataset, "different"))
            (dest/"grades.csv").write_bytes(b"edited")
            with self.assertRaisesRegex(ValueError, "reference grades"):
                reference_grades(root, dataset, checksum)

    def test_no_data_substitution_or_unknown_package(self):
        with self.assertRaisesRegex(ValueError, "substitute"):
            archive.has_snapshot("am6h/intent_head.json", "original", {"am6h/intent_head.json": "edited"})
        with self.assertRaisesRegex(ValueError, "original"):
            archive.refresh(archive.ROOT / archive.LOCK)


if __name__ == "__main__":
    unittest.main()
