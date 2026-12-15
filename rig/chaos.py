#!/usr/bin/env python3
"""Scheduled chaos: the failures a building throws at the pipeline, on a timer.

  python rig/chaos.py --run-dir runs/soak-x --every 480 --stream sub          # one event every ~8 min
  python rig/chaos.py --run-dir runs/dev --every 60 --scale 0.3 --once-each   # dev: each type once, short

Events (each logged to <run-dir>/events.jsonl as chaos_start / chaos_end; also posted to Grafana as an
annotation when Grafana is reachable):
  camera_down   a camera goes offline for 30-180 s                  (M1 experiment 1)
  camera_flap   a camera drops out 3 times in a row                 (M1 experiment 2)
  nvr_restart   the NVR (MediaMTX) is down for 10-30 s, every camera drops at once (M1 experiment 5)
  link_freeze   one camera's link stops delivering, connection stays open, 20-60 s (M1 experiment 3)
  link_slow     one camera's link is capped below its bitrate for 60 s (M1 experiment 4)
  worker_kill   SIGKILL one pipeline worker (tests the supervisor)

Events run one at a time, so their effects are easy to attribute. link_* need the pipeline to read via the
proxies (pipeline --via-proxy, rig.py links up). Seeded, so a run can be repeated exactly.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import signal
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rig  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from pipeline.events import log_event  # noqa: E402

# Bitrates the rig publishes (prepare_footage.sh defaults), for link_slow: cap at ~60 % of the stream.
SLOW_KBYTES = {"main": 300, "sub": 40}
WEIGHTS = {"camera_down": 3, "camera_flap": 2, "nvr_restart": 1, "link_freeze": 2, "link_slow": 2, "worker_kill": 2}


class Chaos:
    def __init__(self, a):
        self.a = a
        self.rng = random.Random(a.seed)
        self.stopping = False
        self.grafana = a.grafana

    def dur(self, lo: float, hi: float) -> float:
        return round(self.rng.uniform(lo, hi) * self.a.scale, 1)

    def sleep(self, s: float):
        end = time.time() + s
        while time.time() < end and not self.stopping:
            time.sleep(min(1.0, end - time.time()))

    def annotate(self, start: float, end: float, kind: str, text: str):
        if not self.grafana:
            return
        try:
            body = json.dumps({"time": int(start * 1000), "timeEnd": int(end * 1000),
                               "tags": ["chaos", kind], "text": text}).encode()
            req = urllib.request.Request(self.grafana + "/api/annotations", data=body, method="POST",
                                         headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=3).read()
        except Exception:
            pass   # the dashboard is optional; the events file is the record

    # ---- events: each returns (affected cameras or "all", description)
    def camera_down(self, cam):
        d = self.dur(30, 180)
        rig.stop_cam(cam)
        self.sleep(d)
        rig.start_cam(cam, rig.streams_of(cam))
        return [cam], f"camera {cam} offline {d}s"

    def camera_flap(self, cam):
        for _ in range(3):
            rig.stop_cam(cam)
            self.sleep(self.dur(5, 10))
            rig.start_cam(cam, rig.streams_of(cam))
            self.sleep(self.dur(10, 20))
        return [cam], f"camera {cam} flapped 3 times"

    def nvr_restart(self, _cam):
        d = self.dur(10, 30)
        rig.stop("mediamtx")
        self.sleep(d)
        rig.spawn("mediamtx", ["mediamtx", str(rig.ROOT / "mediamtx.yml")])
        return "all", f"NVR down {d}s"

    def link_freeze(self, cam):
        d = self.dur(20, 60)
        rig.toxic_add(cam, "freeze", "timeout", {"timeout": 0})
        self.sleep(d)
        rig.toxic_remove(cam, "freeze")
        return [cam], f"camera {cam} link frozen {d}s"

    def link_slow(self, cam):
        d = self.dur(60, 60)
        rig.toxic_add(cam, "slow", "bandwidth", {"rate": SLOW_KBYTES[self.a.stream]})
        self.sleep(d)
        rig.toxic_remove(cam, "slow")
        return [cam], f"camera {cam} link capped at {SLOW_KBYTES[self.a.stream]} KB/s for {d}s"

    def worker_kill(self, _cam):
        pids = sorted(Path(self.a.run_dir, "pids").glob("worker*.pid"))
        if not pids:
            return [], "no workers to kill"
        f = self.rng.choice(pids)
        wid = int(f.stem.replace("worker", ""))
        try:
            os.kill(int(f.read_text()), signal.SIGKILL)
        except (ProcessLookupError, ValueError):
            return [], f"worker {wid} already gone"
        return f"worker:{wid}", f"worker {wid} SIGKILLed"

    def run(self):
        kinds = [k for k in self.a.types.split(",") if k in WEIGHTS]
        if not rig.toxi_up():
            kinds = [k for k in kinds if not k.startswith("link_")]   # no proxies: rig-side faults only
        queue = list(kinds) if self.a.once_each else []
        self.rng.shuffle(queue)
        deadline = time.time() + self.a.duration if self.a.duration > 0 else float("inf")
        log_event(self.a.run_dir, "chaos_scheduler_started", every_s=self.a.every, types=kinds, seed=self.a.seed)
        self.sleep(self.a.first_after)
        while not self.stopping and time.time() < deadline:
            if self.a.once_each and not queue:
                break
            kind = queue.pop() if self.a.once_each else self.rng.choices(kinds, [WEIGHTS[k] for k in kinds])[0]
            cam = self.rng.randint(1, self.a.cams)
            start = time.time()
            log_event(self.a.run_dir, "chaos_start", kind=kind, cam=cam)
            try:
                affected, text = getattr(self, kind)(cam)
            except Exception as e:  # noqa: BLE001: a failed fault is logged, never fatal
                affected, text = [], f"failed: {type(e).__name__}: {e}"
            end = time.time()
            log_event(self.a.run_dir, "chaos_end", kind=kind, cam=cam, affected=affected, text=text,
                      start=round(start, 3), duration_s=round(end - start, 1))
            self.annotate(start, end, kind, text)
            print(f"{time.strftime('%T')} {text}", flush=True)
            self.sleep(self.rng.uniform(0.75, 1.25) * self.a.every)
        log_event(self.a.run_dir, "chaos_scheduler_stopped")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--every", type=float, default=480, help="seconds between events (±25%%)")
    ap.add_argument("--first-after", type=float, default=120, help="quiet period before the first event")
    ap.add_argument("--cams", type=int, default=30)
    ap.add_argument("--stream", choices=["main", "sub"], default="sub", help="stream the pipeline reads (for link_slow)")
    ap.add_argument("--types", default=",".join(WEIGHTS))
    ap.add_argument("--scale", type=float, default=1.0, help="multiply fault durations (dev runs: 0.3)")
    ap.add_argument("--duration", type=float, default=0, help="seconds; 0 = until stopped")
    ap.add_argument("--once-each", action="store_true", help="fire each event type once, then stop")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--grafana", default="http://127.0.0.1:3000", help="post annotations here ('' to disable)")
    a = ap.parse_args()
    c = Chaos(a)

    def stop(*_):
        c.stopping = True
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    c.run()


if __name__ == "__main__":
    main()
