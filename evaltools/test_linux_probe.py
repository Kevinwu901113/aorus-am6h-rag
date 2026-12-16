"""Exercise Linux sampling and platform selection without a GPU or driver."""
from contextlib import closing, redirect_stderr
import ctypes as C
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from . import capture, linux_probe, probe
from .metrics import resources


class FakeNVML:
    def __init__(self):
        self.stops = 0
        self.processes = []

    def nvmlInit_v2(self):
        return 0

    def nvmlShutdown(self):
        self.stops += 1

    def nvmlDeviceGetHandleByIndex_v2(self, index, handle):
        return index

    def nvmlDeviceGetMemoryInfo(self, handle, pointer):
        m = C.cast(pointer, C.POINTER(probe._Memory)).contents
        m.total, m.used = 16 << 30, 5 << 30
        m.free = m.total - m.used
        return 0

    def nvmlDeviceGetName(self, handle, name, size):
        name.value = b"Test GPU"
        return 0

    def nvmlSystemGetDriverVersion(self, name, size):
        name.value = b"Test driver"
        return 0

    def nvmlDeviceGetComputeRunningProcesses_v2(self, handle, count, rows):
        C.cast(count, C.POINTER(C.c_uint)).contents.value = len(self.processes)
        for row, (pid, used) in zip(rows, self.processes):
            row.pid, row.used = pid, used
        return 0


class SamplingTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.root / "resources.csv"
        self.driver = FakeNVML()
        self.loader = self.enterContext(patch.object(C, "CDLL", return_value=self.driver))

    def test_selection_and_manifest(self):
        for target, expected in [("linux", linux_probe.LinuxMonitor), ("win32", probe.Monitor)]:
            with patch.object(capture.sys, "platform", target):
                self.assertIs(capture.monitor_class(), expected)
        with patch.object(capture.sys, "platform", "darwin"), self.assertRaises(RuntimeError):
            capture.monitor_class()
        self.loader.assert_not_called()
        files = capture.files(capture.FROZEN)
        for name in ["evaltools/probe.py", "evaltools/linux_probe.py"]:
            self.assertEqual(files[name], capture.sha(capture.ROOT / name))

    def test_procfs_units_and_exited_process(self):
        with patch.object(Path, "read_bytes", return_value=b"Name: test\nVmRSS:\t1536 kB\n"):
            self.assertEqual(linux_probe.rss(42), 1.5)
        with patch.object(Path, "read_bytes", side_effect=FileNotFoundError):
            self.assertIsNone(linux_probe.rss(42))

    def test_matching_pid_only_and_decimal_limit(self):
        with patch.object(linux_probe, "rss", return_value=15.0), closing(
            linux_probe.LinuxMonitor(self.path, interval=60)
        ) as meter:
            meter.set_pid(42)
            meter.mark("ready")
            self.driver.processes = [(13, 5 << 30), (42, 4_000_000_000)]
            meter._sample()
            self.assertFalse(meter.budget_exceeded.is_set())
            self.driver.processes = [(42, 4_000_000_001)]
            meter._sample()
            self.assertTrue(meter.budget_exceeded.is_set())
        self.assertTrue(meter.info["pid_observed"])
        self.assertEqual(meter.info["nvml_pid_samples"], 2)
        self.assertFalse(meter.info["errors"])
        all_rows = resources(self.root, {"sampling": meter.info})["all"]
        self.assertEqual(all_rows["used_mib"]["max"], 5120)
        self.assertEqual(all_rows["rss_mib"]["max"], 30)
        self.assertEqual(all_rows["nvml_process_mib"]["max"], 3814.69727)
        self.assertEqual(all_rows["wddm_dedicated_mib"]["n"], 0)
        self.assertEqual(self.driver.stops, 1)

    def test_unavailable_pid_does_not_misattribute_card_usage(self):
        err = StringIO()
        with redirect_stderr(err), closing(linux_probe.LinuxMonitor(self.path, interval=60)) as meter:
            meter.set_pid(42)
            meter.mark("ready")
            for pid, used in [(13, 5 << 30), (42, 2**64 - 1)]:
                self.driver.processes = [(pid, used)]
                meter._sample()
        self.assertIn("budget unverified", err.getvalue())
        self.assertFalse(meter.info["pid_observed"])
        self.assertEqual(sum(meter.info["errors"].values()), 2)
        self.assertFalse(meter.budget_exceeded.is_set())
        all_rows = resources(self.root, {"sampling": meter.info})["all"]
        self.assertEqual(all_rows["nvml_process_mib"]["n"], 0)

    def test_setup_errors_do_not_overwrite_a_run(self):
        self.path.write_bytes(b"saved")
        with self.assertRaises(FileExistsError):
            linux_probe.LinuxMonitor(self.path)
        self.assertEqual(self.driver.stops, 1)
        self.assertEqual(self.path.read_bytes(), b"saved")
        self.loader.side_effect = OSError("not installed")
        with self.assertRaisesRegex(RuntimeError, "NVML unavailable"):
            linux_probe.LinuxMonitor(self.path)
