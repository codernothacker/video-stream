"""Light helpers shared by the pipeline and its supervisor (no torch / CUDA imports here).

Why a separate module: the supervisor used to import run.py, which pulled in torch, ultralytics and the CUDA
libraries just to build command lines. On the L4 that made the *supervisor* 3.6 GB. The process that must
never die should also be the smallest and simplest one.
"""
from __future__ import annotations

import signal
import sys
import threading
import time

STREAM_TYPE = {"main": 1, "sub": 2}
STREAM_FPS = {"main": 25, "sub": 15}


def cam_url(host: str, cam: int, stream: str, via_proxy: bool = False) -> str:
    # via_proxy: read camera N through its own Toxiproxy "cable" on port 9000+N (rig.py links up), so chaos
    # can freeze or throttle one camera's link without touching the others
    port = 9000 + cam if via_proxy else 8554
    return f"rtsp://{host}:{port}/Streaming/Channels/{cam * 100 + STREAM_TYPE[stream]}"


def deadline_for(duration: float) -> float:
    return time.time() + duration if duration > 0 else float("inf")   # 0 = run until stopped


def worker_cmd(a, wid: int, cams: list[int]) -> list[str]:
    """Command line for one batched worker owning `cams` (shared by sharded and supervised modes)."""
    spec = ",".join(map(str, cams))
    if spec.isdigit():          # a lone "7" would mean cameras 1..7 to parse_cams; "7-7" means just camera 7
        spec = f"{spec}-{spec}"
    cmd = [sys.executable, "-m", "pipeline.run", "--mode", "batched", "--cams", spec,
           "--worker-id", str(wid), "--stream", a.stream, "--detect-fps", str(a.detect_fps),
           "--duration", str(a.duration), "--run-dir", a.run_dir, "--weights", a.weights,
           "--imgsz", str(a.imgsz), "--host", a.host]
    if a.resize:
        cmd += ["--resize", a.resize]
    if a.hwaccel:
        cmd += ["--hwaccel", a.hwaccel]
    if a.via_proxy:
        cmd += ["--via-proxy"]
    if a.metrics_port:
        cmd += ["--metrics-port", str(a.metrics_port + wid)]
    if getattr(a, "floor_calib", None):
        cmd += ["--floor-calib", a.floor_calib, "--matcher-port", str(a.matcher_port)]
        if a.reid:
            cmd += ["--reid"]
    return cmd


def matcher_cmd(a, wid: int) -> list[str]:
    """The cross-camera matcher, run by the supervisor as one more worker (same restart and hang rules)."""
    cmd = [sys.executable, "-m", "pipeline.matcher", "--run-dir", a.run_dir, "--floor-calib", a.floor_calib,
           "--port", str(a.matcher_port), "--heartbeat", f"{a.run_dir}/heartbeat_w{wid}", "--duration", str(a.duration)]
    if a.metrics_port:
        cmd += ["--metrics-port", str(a.metrics_port + wid)]
    if getattr(a, "topology", None):
        cmd += ["--topology", a.topology]
    return cmd


def split_groups(cams: list[int], k: int) -> list[list[int]]:
    k = max(1, min(k, len(cams)))
    return [cams[i * len(cams) // k:(i + 1) * len(cams) // k] for i in range(k)]


def parse_cams(spec: str) -> list[int]:
    if spec.isdigit():
        return list(range(1, int(spec) + 1))
    out = []
    for part in spec.split(","):
        a, _, b = part.partition("-")
        out += list(range(int(a), int(b or a) + 1))
    return out


def install_stop(stop: threading.Event):
    def handler(*_):
        stop.set()
    signal.signal(signal.SIGTERM, handler)
    signal.signal(signal.SIGINT, handler)


def resize_arg(s: str | None):
    if not s:
        return None
    w, h = s.lower().split("x")
    return int(w), int(h)
