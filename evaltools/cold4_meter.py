"""Read NVML and WDDM. Only the two test PIDs are logged."""
import csv
import ctypes as C
import os
from pathlib import Path
import threading
from time import perf_counter_ns as clock

from .probe import _check, _rss, _Memory, _CounterItem, _Process

MIB=1048576
LIMIT=4000000000/MIB
COLUMNS=("ns","read_ms","stage","free","used","total","server","dedicated","shared","holder",
         "held_dedicated","held_shared","budget","ram_python","ram_server","ram_holder","gpu_pct","compute_count","other_compute_only")


class Util(C.Structure):
    _fields_=[("gpu",C.c_uint),("memory",C.c_uint)]


class Meter:
    def __init__(self,folder,pressure,interval_ms=25):
        self.server=self.holder=None
        self.stage="idle"
        self.data=[]
        self.fault=None
        self.pressure=pressure
        self.exposed=False
        self.end=threading.Event()
        self.labels={}
        self.luids=set()
        self.interval=interval_ms*10**6
        self.nv=nv=C.WinDLL("nvml.dll")
        _check(nv.nvmlInit_v2())
        self.h=h=C.c_void_p()
        count=C.c_uint()
        _check(nv.nvmlDeviceGetCount_v2(C.byref(count)))
        if count.value!=1:
            raise RuntimeError("This probe expects one NVML GPU")
        _check(nv.nvmlDeviceGetHandleByIndex_v2(0,C.byref(h)))
        name=C.create_string_buffer(128)
        driver=C.create_string_buffer(128)
        _check(nv.nvmlDeviceGetName(h,name,len(name)))
        _check(nv.nvmlSystemGetDriverVersion(driver,len(driver)))
        if b"RTX 4080" not in name.value:
            raise RuntimeError("This pressure profile is limited to a single RTX 4080")
        self.device=dict(name=name.value.decode(),driver=driver.value.decode(),interval_ms=interval_ms)
        self.p=p=C.WinDLL("pdh.dll")
        self.q=q=C.c_void_p()
        _check(p.PdhOpenQueryW(None,0,C.byref(q)))
        self.handles=[]
        for f in ("Dedicated","Shared"):
            obj=C.c_void_p()
            _check(p.PdhAddEnglishCounterW(q,"\\GPU Process Memory(*)\\"+f+" Usage",0,C.byref(obj)))
            self.handles.append(obj)
        self.buf=C.create_string_buffer(2**20)
        _check(p.PdhCollectQueryData(q))
        self.file=(Path(folder)/"samples.csv").open("x",encoding="utf-8",newline="")
        self.writer=csv.writer(self.file)
        self.writer.writerow(COLUMNS)
        self.thread=threading.Thread(target=self.loop,daemon=True)
        self.thread.start()

    def fetch(self,handle,pids):
        n=C.c_uint()
        size=C.c_uint(len(self.buf))
        _check(self.p.PdhGetFormattedCounterArrayW(handle,0x400,C.byref(size),C.byref(n),self.buf))
        readings={}
        for field in (_CounterItem*n.value).from_buffer(self.buf):
            pieces=field.name.split("_",2)
            if len(pieces)!=3 or not pieces[1].isdigit():
                continue
            pid=int(pieces[1])
            if pid in pids and field.status in (0,1) and field.value>=0:
                self.luids.add(pieces[2])
                readings[pid]=readings.get(pid,0)+field.value/MIB
        return tuple(readings.get(pid) for pid in pids)

    def sample(self):
        t=clock()
        label,pid,hold,active=self.stage,self.server,self.holder,self.exposed
        m=_Memory()
        _check(self.nv.nvmlDeviceGetMemoryInfo(self.h,C.byref(m)))
        free=m.free/MIB
        util=Util()
        _check(self.nv.nvmlDeviceGetUtilizationRates(self.h,C.byref(util)))
        def pids(fetch):
            jobs=(_Process*256)()
            n=C.c_uint(len(jobs))
            _check(fetch(self.h,C.byref(n),jobs))
            return {job.pid for job in jobs[:n.value]}
        compute=pids(self.nv.nvmlDeviceGetComputeRunningProcesses_v3)
        graphics=pids(self.nv.nvmlDeviceGetGraphicsRunningProcesses_v3) if compute else set()
        other=len(compute-graphics-{hold,pid})
        _check(self.p.PdhCollectQueryData(self.q))
        (d,b),(s,c)=[self.fetch(h,(pid,hold)) for h in self.handles]
        budget=free+(d or 0)
        rec=(t,round((clock()-t)/1e6,4),label,free,m.used/MIB,m.total/MIB,pid,d,s,hold,b,c,budget,
             _rss(os.getpid()),_rss(pid) if pid else None,_rss(hold) if hold else None,util.gpu,len(compute),other)
        self.data.append(dict(zip(COLUMNS,rec)))
        self.writer.writerow(rec)
        if len(self.data)%40==0:
            self.file.flush()
        if active:
            if other:
                raise RuntimeError("Unexpected GPU compute process")
            if d is not None and d>LIMIT:
                raise RuntimeError("Server exceeded dedicated budget")
            if self.pressure:
                if free<1280:
                    raise RuntimeError("Safety headroom exhausted")
                if b is None or c is None:
                    raise RuntimeError("Pressure counters missing")
                if free>=LIMIT:
                    raise RuntimeError("Pressure lost")

    def loop(self):
        next_ns=clock()
        try:
            while not self.end.is_set():
                self.sample()
                next_ns=max(clock(),next_ns+self.interval)
                self.end.wait(max(0,next_ns-clock())/1e9)
        except Exception as exc:
            self.fault=exc

    def mark(self,name):
        self.stage=name
        self.labels.setdefault(name,[]).append(clock())

    def check(self):
        if self.fault:
            raise self.fault
        if not self.thread.is_alive():
            raise RuntimeError("Sampler stopped")
        if self.data and clock()-self.data[-1]["ns"]>10**9:
            raise RuntimeError("Sampler stalled")

    def close(self):
        self.end.set()
        self.thread.join()
        self.file.close()
        self.p.PdhCloseQuery(self.q)
        self.nv.nvmlShutdown()
