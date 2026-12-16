"""Passive Linux GPU and RSS sampling with NVML and procfs, including Colab."""
import csv
import ctypes as C
import os
from pathlib import Path
import platform
import sys
import threading
import time

from .probe import Monitor, _Memory, _Process, _check, _mib


def rss(pid):
    """Linux VmRSS is in KiB. A process may disappear during shutdown."""
    try:
        for line in Path(f"/proc/{pid}/status").read_bytes().splitlines():
            if line.startswith(b"VmRSS:"):
                return round(int(line.split()[1]) / 1024, 5)
    except (FileNotFoundError, PermissionError, ProcessLookupError):
        pass
    return None


class LinuxMonitor(Monitor):
    """Reuse the original scheduling, locking, stop and error bookkeeping."""

    def __init__(self, path: Path, interval=.025):
        self._stop, self.budget_exceeded = threading.Event(), threading.Event()
        self._lock = threading.Lock()
        self._pid, self._label = None, "idle"
        self._interval = int(interval * 1e9)
        if self._interval <= 0:
            raise ValueError("interval must be positive")
        self._h, self._mem = C.c_void_p(), _Memory()
        try:
            self._n = n = C.CDLL("libnvidia-ml.so.1")
        except OSError as exc:
            raise RuntimeError("NVML unavailable. Select an NVIDIA GPU runtime and check nvidia-smi.") from exc
        _check(n.nvmlInit_v2())
        try:
            _check(n.nvmlDeviceGetHandleByIndex_v2(0, C.byref(self._h)))
            _check(n.nvmlDeviceGetMemoryInfo(self._h, C.byref(self._mem)))
            name, driver = C.create_string_buffer(128), C.create_string_buffer(128)
            _check(n.nvmlDeviceGetName(self._h, name, len(name)))
            _check(n.nvmlSystemGetDriverVersion(driver, len(driver)))
            self._compute = (getattr(n, "nvmlDeviceGetComputeRunningProcesses_v3", None)
                             or getattr(n, "nvmlDeviceGetComputeRunningProcesses_v2", None))
            self._procs = (_Process * 256)()
            self.info = dict(
                gpu=name.value.decode(), index=0, driver=driver.value.decode(), driver_model="Linux",
                total_mib=_mib(self._mem.total), interval_s=interval, clock="perf_counter_ns",
                platform=platform.platform(), timestamp_ns=time.time_ns(), start_ns=time.perf_counter_ns(),
                gpu_scope="NVML device 0, all users and processes",
                process_scope="NVML compute PID matched to llama-server only. WDDM unavailable.",
                rss_scope="/proc/PID/status VmRSS, shared pages may be counted twice",
                samples=0, nvml_pid_samples=0, pdh_pid_samples=0, errors={})
            self._file = Path(path).open("x", encoding="utf8", newline="")
            self._csv = csv.writer(self._file)
            self._csv.writerow(("t_ns", "label", "used_mib", "free_mib", "total_mib",
                                "pid", "nvml_process_mib", "wddm_dedicated_mib", "python_mib", "server_mib"))
            self._sample()
            self._file.flush()
            self._thread = threading.Thread(target=self._loop, daemon=True, name="nvml-sample")
            self._thread.start()
        except BaseException:
            if hasattr(self, "_file"):
                self._file.close()
            n.nvmlShutdown()
            raise

    def _process_mib(self, pid, label):
        if self._compute is None:
            self._error("NVML compute PID query unavailable")
            return None
        count = C.c_uint(len(self._procs))
        rc = self._compute(self._h, C.byref(count), self._procs)
        if rc:
            self._error(f"NVML compute query returned {rc}")
            return None
        for i in range(count.value):
            p = self._procs[i]
            if p.pid == pid:
                if p.used == 2**64 - 1:
                    self._error("NVML PID bytes unavailable")
                    return None
                # Compare bytes before rounding to avoid flagging exactly 4 GB.
                if p.used > 4_000_000_000:
                    self.budget_exceeded.set()
                self.info["nvml_pid_samples"] += 1
                return _mib(p.used)
        # NVML may report host PIDs in containers. Do not guess by process order.
        if label not in ("load", "shutdown"):
            self._error("No matching NVML compute PID while resident")
        return None

    def _sample(self):
        with self._lock:
            stamp, label, pid = time.perf_counter_ns(), self._label, self._pid
        m = self._mem
        _check(self._n.nvmlDeviceGetMemoryInfo(self._h, C.byref(m)))
        self.free_mib = _mib(m.free)
        process = self._process_mib(pid, label) if pid else None
        self._csv.writerow((stamp, label, _mib(m.used), self.free_mib, _mib(m.total),
                            pid, process, None, rss(os.getpid()), rss(pid) if pid else None))
        self.info["samples"] += 1
        if self.info["samples"] % 50 == 0:
            self._file.flush()

    def _finish(self):
        self._n.nvmlShutdown()
        self.info["pid_observed"] = bool(self.info["nvml_pid_samples"])
        if not self.info["pid_observed"]:
            print("WARNING: No NVML PID measurements. Process VRAM and budget unverified.", file=sys.stderr)
