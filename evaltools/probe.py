"""Passive Windows GPU sampling. No third-party libraries or CUDA contexts."""
import csv
import ctypes as C
import os
import platform
import threading
import time
from pathlib import Path


class _Memory(C.Structure):
    _fields_ = [(k, C.c_ulonglong) for k in ("total", "free", "used")]


class _Process(C.Structure):
    _fields_ = [("pid", C.c_uint), ("used", C.c_ulonglong),
                ("gpu_instance", C.c_uint), ("compute_instance", C.c_uint)]


class _CounterItem(C.Structure):
    # PDH_FMT_COUNTERVALUE_ITEM_W, PDH_FMT_LARGE union
    _fields_ = [("name", C.c_wchar_p), ("status", C.c_uint), ("value", C.c_longlong)]


def _check(code):
    if code:
        raise RuntimeError(f"0x{code & 0xffffffff:08X}")


def _mib(n):
    return round(n / 1048576, 5)


class _WorkingSet(C.Structure):
    _fields_ = [("cb", C.c_uint), ("faults", C.c_uint)] + [
        (k, C.c_size_t) for k in ("peak", "current", "p1", "p2", "p3", "p4", "p5", "p6")]


def _rss(pid):
    kernel = C.windll.kernel32
    kernel.OpenProcess.restype = C.c_void_p
    handle = C.c_void_p(kernel.OpenProcess(0x0410, False, pid))
    if not handle:
        return None
    try:
        ws = _WorkingSet()
        ws.cb = C.sizeof(ws)
        if C.windll.psapi.GetProcessMemoryInfo(handle, C.byref(ws), ws.cb):
            return _mib(ws.current)
    finally:
        kernel.CloseHandle(handle)


class Monitor:
    """Samples GPU index 0. Use a fresh CSV per run and close in a finally block."""
    def __init__(self, path: Path, interval=.02):
        self._stop = threading.Event()
        self.budget_exceeded = threading.Event()
        self._lock = threading.Lock()
        self._pid, self._label = None, "idle"
        self._interval = int(interval * 1e9)
        if self._interval <= 0:
            raise ValueError("interval must be positive")
        self._q, self._counter = C.c_void_p(), C.c_void_p()
        self._h, self._mem = C.c_void_p(), _Memory()
        self._n = n = C.WinDLL("nvml.dll")
        _check(n.nvmlInit_v2())
        try:
            _check(n.nvmlDeviceGetHandleByIndex_v2(0, C.byref(self._h)))
            _check(n.nvmlDeviceGetMemoryInfo(self._h, C.byref(self._mem)))
            name, driver = C.create_string_buffer(128), C.create_string_buffer(128)
            _check(n.nvmlDeviceGetName(self._h, name, len(name)))
            _check(n.nvmlSystemGetDriverVersion(driver, len(driver)))
            model = C.c_uint()
            rc = n.nvmlDeviceGetDriverModel(self._h, C.byref(model), None)
            self.info = dict(gpu=name.value.decode(), index=0, driver=driver.value.decode(),
                             driver_model="unknown" if rc else ("WDDM" if model.value == 0 else "TCC"),
                             total_mib=_mib(self._mem.total), interval_s=interval,
                             clock="perf_counter_ns", platform=platform.platform(),
                             timestamp_ns=time.time_ns(), start_ns=time.perf_counter_ns(),
                             gpu_scope="NVML device 0, all users and processes",
                             process_scope="NVML compute PID, Windows dedicated bytes aggregated over adapters for this PID only",
                             samples=0, nvml_pid_samples=0, pdh_pid_samples=0, errors={})
            self._buf = C.create_string_buffer(1024 * 1024)
            self._procs = (_Process * 256)()
            self._pdh_ok = self._setup_pdh()
            self._compute = getattr(n, "nvmlDeviceGetComputeRunningProcesses_v3", None)
            self._file = Path(path).open("x", encoding="utf-8", newline="")
        except Exception:
            self._finish()
            raise
        self._csv = csv.writer(self._file)
        self._csv.writerow(("t_ns", "label", "used_mib", "free_mib", "total_mib",
                            "pid", "nvml_process_mib", "wddm_dedicated_mib", "python_mib", "server_mib"))
        self._sample()
        self._file.flush()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="gpu-sample")
        self._thread.start()

    def _error(self, message):
        errors = self.info["errors"]
        errors[message] = errors.get(message, 0) + 1

    def _setup_pdh(self):
        try:
            self._p = p = C.WinDLL("pdh.dll")
            _check(p.PdhOpenQueryW(None, 0, C.byref(self._q)))
            _check(p.PdhAddEnglishCounterW(self._q, r"\GPU Process Memory(*)\Dedicated Usage",
                                          0, C.byref(self._counter)))
            return True
        except Exception as exc:
            self._error(f"PDH init {exc}")
            return False

    def _dedicated(self, pid):
        if not self._pdh_ok:
            return None
        try:
            _check(self._p.PdhCollectQueryData(self._q))
            size, count = C.c_uint(len(self._buf)), C.c_uint()
            _check(self._p.PdhGetFormattedCounterArrayW(self._counter, 0x400, C.byref(size),
                                                       C.byref(count), self._buf))
            prefix = f"pid_{pid}_"
            matches = [x.value for x in (_CounterItem * count.value).from_buffer(self._buf)
                       if x.name.startswith(prefix) and x.status in (0, 1) and x.value >= 0]
            if matches:
                self.info["pdh_pid_samples"] += 1
                return _mib(sum(matches))
            self._error("PDH PID missing or no GPU allocation")
        except Exception as exc:
            self._error(f"PDH sample {exc}")

    def _nvml_process(self, pid):
        if self._compute is None:
            return None
        count = C.c_uint(len(self._procs))
        rc = self._compute(self._h, C.byref(count), self._procs)
        if rc:
            self._error(f"NVML process query {rc}")
            return None
        for i in range(count.value):
            proc = self._procs[i]
            if proc.pid == pid:
                if proc.used == 2**64 - 1:
                    self._error("NVML process bytes unavailable (WDDM)")
                    self._compute = None
                    return None
                self.info["nvml_pid_samples"] += 1
                return _mib(proc.used)
        self._error("NVML no compute context for PID")

    def set_pid(self, pid: int):
        with self._lock:
            self._pid = int(pid) if pid else None

    def mark(self, label: str):
        with self._lock:
            self._label = str(label)

    def _sample(self):
        with self._lock:
            t, label, pid = time.perf_counter_ns(), self._label, self._pid
        m = self._mem
        _check(self._n.nvmlDeviceGetMemoryInfo(self._h, C.byref(m)))
        self.free_mib = _mib(m.free)
        process = self._nvml_process(pid) if pid else None
        dedicated = self._dedicated(pid) if pid else None
        if max(process or 0, dedicated or 0) > 4e9 / 2**20:
            self.budget_exceeded.set()
        self._csv.writerow((t, label, _mib(m.used), _mib(m.free), _mib(m.total),
                            pid, process, dedicated, _rss(os.getpid()), _rss(pid) if pid else None))
        self.info["samples"] += 1
        if self.info["samples"] % 50 == 0:
            self._file.flush()

    def _loop(self):
        deadline = time.perf_counter_ns()
        while not self._stop.is_set():
            deadline += self._interval
            if self._stop.wait(max(0, deadline - time.perf_counter_ns()) / 1e9):
                return
            try:
                self._sample()
            except Exception as exc:
                self._error(f"sample failed {exc}")
            deadline = max(deadline, time.perf_counter_ns() - self._interval)

    def _finish(self):
        if self._q.value:
            self._p.PdhCloseQuery(self._q)
        self._n.nvmlShutdown()

    def close(self):
        if not self._stop.is_set():
            self._stop.set()
            self._thread.join()
            try:
                self._file.close()
            finally:
                self.info["end_ns"] = time.perf_counter_ns()
                self._finish()
