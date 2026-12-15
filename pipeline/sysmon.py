"""GPU busy % and GPU memory, on NVIDIA (nvidia-smi) or Apple silicon (ioreg, no sudo needed), and where a
process's own memory sits (process_memory: RSS split into malloc in use / malloc free-but-held / the rest)."""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path


def _nvidia(query: str) -> float | None:
    try:
        out = subprocess.run(["nvidia-smi", f"--query-gpu={query}", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=3)
        if out.returncode == 0 and out.stdout.strip():
            return float(out.stdout.split()[0])
    except (FileNotFoundError, subprocess.TimeoutExpired, ValueError):
        pass
    return None


def _ioreg(key: str) -> float | None:
    try:
        out = subprocess.run(["ioreg", "-r", "-d", "1", "-w", "0", "-c", "IOAccelerator"],
                             capture_output=True, text=True, timeout=3).stdout
        k = f'"{key}"='
        if k in out:
            return float(out.split(k, 1)[1].split(",")[0].split("}")[0])
    except (FileNotFoundError, subprocess.TimeoutExpired, ValueError):
        pass
    return None


def gpu_util_pct() -> float | None:
    v = _nvidia("utilization.gpu")
    return v if v is not None else _ioreg("Device Utilization %")


def gpu_mem_used_mb() -> float | None:
    v = _nvidia("memory.used")
    if v is not None:
        return v
    b = _ioreg("In use system memory")
    return b / 1e6 if b is not None else None


# ---------------------------------------------------------------- where a worker's memory sits
# The L4 soak saw workers grow ~100 MB/h. RSS alone can't say why. glibc's mallinfo2() can:
#   malloc_in_use_mb  bytes the program (Python or a native library via malloc) is holding: grows = a real leak
#   malloc_free_mb    freed bytes glibc keeps inside its heaps instead of returning them: grows = fragmentation/
#                     retention, an allocator problem (fix with allocator settings, not code)
#   other_mb          RSS not from malloc at all: CUDA/NVDEC driver mappings, libraries, TensorRT
#   py_blocks         Python's own live small objects (sys.getallocatedblocks): grows = a Python-level leak
# One call walks every arena under its lock: microseconds to a millisecond, so once a minute costs nothing.
class _MallInfo2(ctypes.Structure):
    _fields_ = [(n, ctypes.c_size_t) for n in ("arena", "ordblks", "smblks", "hblks", "hblkhd", "usmblks",
                                                "fsmblks", "uordblks", "fordblks", "keepcost")]


def _mallinfo2():
    if not sys.platform.startswith("linux"):
        return None
    try:
        fn = ctypes.CDLL("libc.so.6").mallinfo2       # glibc >= 2.33 (Debian 12 has 2.36)
    except (OSError, AttributeError):
        return None
    fn.restype = _MallInfo2
    return fn


_MALLINFO = _mallinfo2()


def process_memory() -> dict:
    out = {"py_blocks": sys.getallocatedblocks()}
    try:
        import psutil
        out["rss_mb"] = round(psutil.Process().memory_info().rss / 1e6, 1)
    except Exception:  # noqa: BLE001: accounting must never take a worker down
        pass
    if _MALLINFO is not None:
        try:
            m = _MALLINFO()
            mb = 1e6
            out.update(malloc_in_use_mb=round((m.uordblks + m.hblkhd) / mb, 1),
                       malloc_free_mb=round(m.fordblks / mb, 1),
                       malloc_mmap_mb=round(m.hblkhd / mb, 1),
                       malloc_heap_mb=round(m.arena / mb, 1))
            if "rss_mb" in out:
                out["other_mb"] = round(out["rss_mb"] - (m.arena + m.hblkhd) / mb, 1)
        except Exception:  # noqa: BLE001
            pass
    return out


def start_memory_log(path: Path, period: float = 60.0, extra: dict | None = None) -> threading.Event:
    """Append process_memory() to `path` every `period` s from a daemon thread. Set the returned event to stop."""
    stop = threading.Event()
    env = {k: v for k, v in os.environ.items() if k.startswith("MALLOC_")}

    def loop():
        while True:
            with open(path, "a") as f:
                f.write(json.dumps({"t": round(time.time(), 1), "pid": os.getpid(), **(extra or {}),
                                    "env": env, **process_memory()}) + "\n")
            if stop.wait(period):
                return
    threading.Thread(target=loop, daemon=True, name="memlog").start()
    return stop
