"""Run the people-counting pipeline against the rig's cameras.

  naive       one OS process per camera; each loads its own model and does decode -> detect -> track
              on every frame, one after another. This is how a first version usually looks.
  batched     one process; a reader thread per camera keeps only the newest frame; one model runs a
              single batched call over all cameras; optional sampling (--detect-fps) and resizing.
  sharded     K batched worker processes, each with a group of cameras (used by the load tests).
  supervised  sharded, plus a supervisor that restarts dead, hung or bloated workers (pipeline/supervise.py).
              Use --duration 0 to run until stopped, --metrics-port 9100 for live Prometheus metrics.

Examples
  python -m pipeline.run --mode naive   --cams 4  --duration 60 --run-dir runs/naive-4
  python -m pipeline.run --mode batched --cams 30 --detect-fps 5 --resize 640x360 --duration 60 --run-dir runs/b-30

Every 5 s each camera's counters are appended to <run-dir>/stats*.jsonl (the load test reads them),
and per-minute counts go to <run-dir>/counts.db (python -m pipeline.report <run-dir>/counts.db).
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

from . import store
from .common import (STREAM_FPS, STREAM_TYPE, cam_url, deadline_for, install_stop, parse_cams,  # noqa: F401
                     resize_arg, split_groups, worker_cmd)
from .events import Heartbeat
from .sysmon import start_memory_log

if TYPE_CHECKING:                     # for annotations only; not imported at run time
    from .reader import CamStats

# The heavy imports (torch, ultralytics, PyAV, trackers) live inside the functions that analyse video.
# `python -m pipeline.run --mode supervised` also starts here, and the supervisor must stay small: with these
# at the top of the file it was 3.6 GB on the L4, because torch maps the CUDA libraries in on import.


def _video_imports():
    from .analytics import CameraAnalytics
    from .detector import PersonDetector
    from .metrics import PipelineCollector, serve
    from .reader import CamStats, RtspSource, ThreadedReader
    return CameraAnalytics, PersonDetector, PipelineCollector, serve, CamStats, RtspSource, ThreadedReader


class StatsWriter:
    """Appends every camera's counters to a JSON-lines file every `period` seconds, from its own thread,
    so stats keep flowing even while a camera is stuck reconnecting."""

    def __init__(self, path: Path, stats: dict[int, CamStats], meta: dict, period: float = 5.0):
        self.path, self.stats, self.meta, self.period = path, stats, meta, period
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._loop, daemon=True)

    def start(self):
        self.thread.start()
        return self

    def write(self):
        now = time.time()
        with open(self.path, "a") as f:
            for cam, s in self.stats.items():
                f.write(json.dumps({"t": now, "cam": cam, **self.meta, **s.snapshot()}) + "\n")

    def _loop(self):
        while not self.stop.wait(self.period):
            self.write()

    def close(self):
        self.stop.set()
        self.write()


# ---------------------------------------------------------------- naive: one camera, one process

def run_single(a):
    CameraAnalytics, PersonDetector, PipelineCollector, serve, CamStats, RtspSource, _ = _video_imports()
    stop = threading.Event()
    install_stop(stop)
    run_dir = Path(a.run_dir)
    stats = CamStats()
    src = RtspSource(a.cam, cam_url(a.host, a.cam, a.stream, a.via_proxy), a.detect_fps, resize_arg(a.resize),
                     stats, stop, hwaccel=a.hwaccel)
    det = PersonDetector(a.weights, a.imgsz)
    ana = CameraAnalytics(a.cam, fps=a.detect_fps or STREAM_FPS[a.stream])
    serve(a.metrics_port, PipelineCollector(f"cam{a.cam:02d}", {a.cam: stats}, {a.cam: ana}, det))
    con = store.connect(run_dir / "counts.db")
    writer = StatsWriter(run_dir / f"stats_cam{a.cam:02d}.jsonl", {a.cam: stats},
                         {"mode": "naive", "pid": os.getpid()}).start()
    deadline = deadline_for(a.duration)
    for fr in src.frames():                      # decode the next frame...
        t = time.time()
        dets = det([fr.img])[0]                  # ...then detect + track it before reading another one
        ana.update(dets, (fr.img.shape[1], fr.img.shape[0]), fr.pts_s)
        stats.infer_s += time.time() - t
        stats.inferred += 1
        if (row := ana.minute_row()):
            store.write_row(con, row)
        if time.time() > deadline or stop.is_set():
            break
    stop.set()
    if (row := ana.flush_row()):
        store.write_row(con, row)
    writer.close()
    with open(run_dir / f"detector_cam{a.cam:02d}.json", "w") as f:
        json.dump(det.timing(), f)


def run_sharded(a):
    """K batched worker processes, each owning a contiguous group of cameras: the parallelism of `naive`
    (no single Python process is the ceiling) with the batching of `batched` (few, large GPU calls)."""
    run_dir = Path(a.run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    store.connect(run_dir / "counts.db").close()
    procs = []
    for wid, g in enumerate(split_groups(parse_cams(a.cams), a.workers)):
        procs.append(subprocess.Popen(worker_cmd(a, wid, g), stdout=open(run_dir / f"worker{wid}.log", "w"),
                                      stderr=subprocess.STDOUT))
    _wait_children(procs, a.duration)


def _wait_children(procs, duration):
    stop = threading.Event()
    install_stop(stop)
    deadline = time.time() + duration + 90 if duration > 0 else float("inf")   # model loading takes a while
    while any(p.poll() is None for p in procs) and not stop.is_set() and time.time() < deadline:
        time.sleep(0.5)
    for p in procs:
        if p.poll() is None:
            p.terminate()
    for p in procs:
        try:
            p.wait(10)
        except subprocess.TimeoutExpired:
            p.kill()


def run_naive(a):
    run_dir = Path(a.run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    store.connect(run_dir / "counts.db").close()   # create it (and switch to WAL) once, before N processes race
    procs = []
    for cam in parse_cams(a.cams):
        cmd = [sys.executable, "-m", "pipeline.run", "--mode", "single", "--cam", str(cam),
               "--stream", a.stream, "--detect-fps", str(a.detect_fps), "--duration", str(a.duration),
               "--run-dir", a.run_dir, "--weights", a.weights, "--imgsz", str(a.imgsz), "--host", a.host]
        if a.resize:
            cmd += ["--resize", a.resize]
        if a.hwaccel:
            cmd += ["--hwaccel", a.hwaccel]
        if a.via_proxy:
            cmd += ["--via-proxy"]
        if a.metrics_port:
            cmd += ["--metrics-port", str(a.metrics_port + cam)]
        log = open(run_dir / f"cam{cam:02d}.log", "w")
        procs.append(subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT))
    stop = threading.Event()
    install_stop(stop)
    deadline = time.time() + a.duration + 60 if a.duration > 0 else float("inf")   # model loading takes a while
    while any(p.poll() is None for p in procs) and not stop.is_set() and time.time() < deadline:
        time.sleep(0.5)
    for p in procs:
        if p.poll() is None:
            p.terminate()
    for p in procs:
        try:
            p.wait(10)
        except subprocess.TimeoutExpired:
            p.kill()


# ---------------------------------------------------------------- batched: all cameras, one process

def run_batched(a):
    CameraAnalytics, PersonDetector, PipelineCollector, serve, CamStats, RtspSource, ThreadedReader = _video_imports()
    stop = threading.Event()
    install_stop(stop)
    run_dir = Path(a.run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    cams = parse_cams(a.cams)
    stats = {c: CamStats() for c in cams}
    det = PersonDetector(a.weights, a.imgsz)     # load the model before starting readers
    readers = {c: ThreadedReader(RtspSource(c, cam_url(a.host, c, a.stream, a.via_proxy), a.detect_fps,
                                            resize_arg(a.resize), stats[c], stop, hwaccel=a.hwaccel)).start()
               for c in cams}
    fps = a.detect_fps or STREAM_FPS[a.stream]
    ana = {c: CameraAnalytics(c, fps=fps) for c in cams}
    con = store.connect(run_dir / "counts.db")
    suffix = f"_w{a.worker_id}" if a.worker_id is not None else ""
    worker = f"w{a.worker_id}" if a.worker_id is not None else "main"
    collector = serve(a.metrics_port, PipelineCollector(worker, stats, ana, det))
    heartbeat = Heartbeat(run_dir / f"heartbeat{suffix or '_main'}")
    writer = StatsWriter(run_dir / f"stats{suffix}.jsonl", stats, {"mode": "batched", "pid": os.getpid()}).start()
    memlog = start_memory_log(run_dir / f"mem{suffix}.jsonl", extra={"worker": worker})
    pub = None
    if a.floor_calib:                            # M7: send floor points to the cross-camera matcher
        from .floor import FloorMap
        from .matcher import FloorPublisher
        reid = None
        if a.reid:
            from .reid import ReID
            reid = ReID()
        pub = FloorPublisher(FloorMap.load(Path(a.floor_calib)), worker, port=a.matcher_port, reid=reid)
    deadline = deadline_for(a.duration)
    while not stop.is_set() and time.time() < deadline:
        heartbeat.beat()                         # from this loop, so a hang here is visible to the supervisor
        collector.heartbeat = time.time()
        batch = [f for f in (r.take() for r in readers.values()) if f is not None]
        if not batch:
            time.sleep(0.002)
            continue
        t = time.time()
        dets = det([f.img for f in batch])       # one call for every camera that has a new frame
        for fr, d in zip(batch, dets):
            tracks = ana[fr.cam].update(d, (fr.img.shape[1], fr.img.shape[0]), fr.pts_s)
            if pub is not None:
                pub.publish(fr.cam, tracks, fr.img, fr.wall)
        share = (time.time() - t) / len(batch)
        for fr in batch:
            stats[fr.cam].infer_s += share
            stats[fr.cam].inferred += 1
        for c in cams:
            if (row := ana[c].minute_row()):
                store.write_row(con, row)
    stop.set()
    for c in cams:                               # keep the unfinished minute (the store adds, never replaces)
        if (row := ana[c].flush_row()):
            store.write_row(con, row)
    writer.close()
    memlog.set()
    with open(run_dir / f"batches{suffix}.json", "w") as f:
        json.dump(det.timing(), f)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mode", choices=["naive", "batched", "sharded", "supervised", "single"], required=True)
    ap.add_argument("--workers", type=int, default=4, help="(sharded) number of batched worker processes")
    ap.add_argument("--worker-id", type=int, help=argparse.SUPPRESS)
    ap.add_argument("--cams", default="1", help="N (= 1..N), or a list like 1-4,7")
    ap.add_argument("--cam", type=int, help="(single mode) which camera")
    ap.add_argument("--stream", choices=list(STREAM_TYPE), default="main")
    ap.add_argument("--detect-fps", type=float, default=0.0, help="frames per second to analyse; 0 = every frame")
    ap.add_argument("--resize", help="resize frames during colour conversion, e.g. 640x360")
    ap.add_argument("--duration", type=float, default=60, help="seconds; 0 = run until stopped")
    ap.add_argument("--run-dir", default="runs/manual")
    ap.add_argument("--weights", default="yolo11n.pt")
    ap.add_argument("--imgsz", type=int, default=640)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--hwaccel", choices=["videotoolbox", "cuda"], help="hardware video decode (default: CPU)")
    ap.add_argument("--via-proxy", action="store_true", help="read camera N via Toxiproxy port 9000+N")
    ap.add_argument("--metrics-port", type=int, help="Prometheus port (sharded/supervised: base, worker k = base+k)")
    ap.add_argument("--supervisor-port", type=int, default=9099, help="(supervised) supervisor's own metrics port")
    ap.add_argument("--hang-timeout", type=float, default=60, help="(supervised) restart a worker whose loop stalls this long")
    ap.add_argument("--startup-grace", type=float, default=240, help="(supervised) seconds allowed for model/engine loading")
    ap.add_argument("--mem-limit-mb", type=float, default=0, help="(supervised) restart a worker above this RSS; 0 = off")
    ap.add_argument("--mem-growth-limit-mb", type=float, default=0,
                    help="(supervised) restart a worker whose RSS grew this much since it warmed up; 0 = off")
    ap.add_argument("--worker-env", action="append", default=[], metavar="WORKERS:VAR=VAL",
                    help="(supervised) extra environment for some workers, e.g. 1,3,5:MALLOC_ARENA_MAX=2 (A/B tests)")
    ap.add_argument("--floor-calib", help="site floor map JSON: enables cross-camera de-duplication (M7); "
                                          "workers send floor points to a matcher process the supervisor runs")
    ap.add_argument("--matcher-port", type=int, default=9150, help="UDP port of the matcher (localhost)")
    ap.add_argument("--reid", action="store_true", help="also send one appearance embedding per ended track (gap matching)")
    ap.add_argument("--topology", help="(supervised) JSON {cam: [cams reachable out of view]} for gap matching")
    a = ap.parse_args()
    if a.mode == "supervised":
        from .supervise import run_supervised
        return run_supervised(a)
    {"naive": run_naive, "batched": run_batched, "sharded": run_sharded, "single": run_single}[a.mode](a)


if __name__ == "__main__":
    main()
