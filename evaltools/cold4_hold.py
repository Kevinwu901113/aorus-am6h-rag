"""Short-lived child. Touch private CUDA allocations, check canaries, release on stdin EOF."""
import ctypes as C
import json
import os
import sys
import threading
import time
from .probe import _check, _Memory

MIB=1048576


def send(**row):
    print(json.dumps(dict(t_ns=time.perf_counter_ns(),**row)),flush=True)


def main():
    # The supervising process alone supplies the start signal over its private pipe.
    target,timeout=3312,90
    if sys.stdin.readline().strip()!="begin-cold4":
        raise RuntimeError("Run through evaltools.cold4 --run instead")
    nv=C.WinDLL("nvml.dll")
    gpu=C.c_void_p()
    _check(nv.nvmlInit_v2())
    _check(nv.nvmlDeviceGetHandleByIndex_v2(0,C.byref(gpu)))
    def free():
        m=_Memory()
        _check(nv.nvmlDeviceGetMemoryInfo(gpu,C.byref(m)))
        return m.free/MIB

    cmd=threading.Event()
    def orders():
        sys.stdin.readline()
        cmd.set()
    threading.Thread(target=orders,daemon=True).start()
    start=time.monotonic()
    cu=C.WinDLL("nvcuda.dll")
    _check(cu.cuInit(0))
    device=C.c_int()
    _check(cu.cuDeviceGet(C.byref(device),0))
    context=C.c_void_p()
    _check(cu.cuDevicePrimaryCtxRetain(C.byref(context),device))
    _check(cu.cuCtxSetCurrent(context))
    def driver_free():
        f=C.c_size_t()
        total=C.c_size_t()
        _check(cu.cuMemGetInfo_v2(C.byref(f),C.byref(total)))
        return f.value/MIB
    blocks=[]
    total=0
    reason="normal"
    try:
        send(phase="context",pid=os.getpid(),free_mib=free(),driver_free_mib=driver_free())
        if free()<8704:
            raise RuntimeError("Not enough idle VRAM")
        while not cmd.is_set():
            left=free()
            if left<target-192:
                raise RuntimeError("Concurrent load during allocation")
            n=min(256,int(left-target)//16*16)
            if n<16:
                break
            if total+n>12288 or time.monotonic()-start>15:
                raise RuntimeError("Abort: reservation did not converge")
            ptr=C.c_uint64()
            _check(cu.cuMemAlloc_v2(C.byref(ptr),C.c_size_t(n*MIB)))
            val=1+len(blocks)%250
            blocks.append((ptr,n,val))
            _check(cu.cuMemsetD8_v2(ptr,val,C.c_size_t(n*MIB)))
            _check(cu.cuCtxSynchronize())
            total+=n
            time.sleep(.025)
            send(phase="allocated",allocated_mib=total,free_mib=free(),block_mib=n)
        if cmd.is_set():
            return
        if not blocks or free()>3550 or free()<3100:
            raise RuntimeError("Unsafe or ineffective reservation")
        send(phase="ready",allocated_mib=total,free_mib=free(),driver_free_mib=driver_free())
        while not cmd.wait(.04):
            if free()<1280:
                reason="low_headroom"
                break
            if time.monotonic()-start>timeout:
                reason="watchdog"
                break
        if reason=="normal" and free()>=1280:
            for ptr,n,val in blocks:
                for off in (0,n*MIB-16):
                    b=(C.c_ubyte*16)()
                    _check(cu.cuMemcpyDtoH_v2(b,C.c_uint64(ptr.value+off),C.c_size_t(16)))
                    if any(v!=val for v in b):
                        raise RuntimeError("Canary mismatch")
            send(phase="checked",canaries=2*len(blocks),driver_free_mib=driver_free(),free_mib=free())
    finally:
        for ptr,n,val in reversed(blocks):
            _check(cu.cuMemFree_v2(ptr))
        _check(cu.cuCtxSetCurrent(None))
        _check(cu.cuDevicePrimaryCtxRelease_v2(device))
        send(phase="released",reason=reason,free_mib=free(),released_mib=total)
        nv.nvmlShutdown()
    if reason!="normal":
        raise RuntimeError(reason)


if __name__=="__main__":
    main()
