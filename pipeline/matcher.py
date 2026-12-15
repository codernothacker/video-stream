"""Live cross-camera matching: workers publish floor points, one matcher process gives out global IDs.

  worker  --UDP 127.0.0.1:9150-->  matcher  --> counts.db table `visitors` (unique people per minute)
                                            --> Prometheus (vs_unique_visitors_last_minute, vs_crosscam_merges_total, ...)

Why UDP on localhost: a worker must never block or crash because the matcher is slow or restarting. A datagram
that nobody reads is simply dropped; the camera keeps being counted on its own (per-camera counts still go to the
`counts` table). A person costs a few bytes twice a second, so 30 cameras are far below any socket limit.

What is real time and what waits (the M7 "decide what's batched" question):
  * floor points arrive continuously and are binned into 0.5 s steps; a step is matched once it is `lateness`
    seconds old (workers run at slightly different lags);
  * overlap joins happen within ~1.5 s (3 votes);
  * gap joins wait for the transit window, so a minute's unique-visitor count is only written once the minute
    is older than lateness + end_after + max_transit. That delay is the watermark the 15-minute report needs.

Run by the supervisor when --floor-calib is given (it restarts it like any worker); by hand:
  python -m pipeline.matcher --run-dir runs/x --floor-calib data/wildtrack/site.json
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import socket
import threading
import time
from collections import defaultdict
from pathlib import Path

import numpy as np

from . import store
from .common import install_stop
from .crosscam import CrossCamMatcher, FloorTracker
from .floor import FloorMap, feet

PORT = 9150
STEP_S = 0.5


# ------------------------------------------------------------------ worker side
class FloorPublisher:
    """Inside a worker: turn each camera's tracks into floor points and send them to the matcher.

    Local track IDs restart from 1 when a worker restarts, so they are sent as "<worker>.<pid>.<id>".
    Points are limited to one per track per 0.5 s matcher step (aligned to the matcher's bins, so a 5 fps camera
    fills every step; "every 0.5 s since the last send" left gaps at 0.6 s).
    With `reid`, the worker also keeps the 3 best crops of each track (resized, so memory stays small) and sends
    one appearance embedding when the track ends: once per person per camera, never per frame.
    """

    def __init__(self, fm: FloorMap, worker: str, port: int = PORT, reid=None, end_after_s: float = 2.0):
        self.fm, self.addr = fm, ("127.0.0.1", port)
        self.tag = f"{worker}.{os.getpid()}"
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setblocking(False)
        self.last_sent: dict[tuple, int] = {}
        self.last_seen: dict[tuple, float] = {}
        self.reid, self.end_after_s = reid, end_after_s
        self.crops: dict[tuple, list] = defaultdict(list)      # (cam, tid) -> [(score, crop 256x128)]
        self.sent = self.dropped = 0

    def _send(self, msg: dict):
        try:
            self.sock.sendto(json.dumps(msg, separators=(",", ":")).encode(), self.addr)
            self.sent += 1
        except (BlockingIOError, OSError):
            self.dropped += 1          # matcher not there or busy: never hold up the camera

    def publish(self, cam: int, tracks, img: np.ndarray, wall: float):
        h, w = img.shape[:2]
        pts = []
        if tracks.tracker_id is not None and len(tracks):
            xy = self.fm.to_floor(cam, feet(tracks.xyxy), (w, h))
            ok_area = self.fm.in_area(xy)
            for box, tid, p, ok, conf in zip(tracks.xyxy, tracks.tracker_id, xy, ok_area,
                                             tracks.confidence if tracks.confidence is not None else [1.0] * len(tracks)):
                key = (cam, int(tid))
                self.last_seen[key] = wall
                if self.reid is not None:
                    self._keep_crop(key, img, box, float(conf), w, h)
                if not ok or box[3] >= h - 3:          # off the counted floor, or feet out of frame
                    continue
                step = int(wall // STEP_S)            # one point per track per matcher step (aligned to its bins)
                if self.last_sent.get(key) != step:
                    self.last_sent[key] = step
                    pts.append([f"{self.tag}.{int(tid)}", round(float(p[0]), 2), round(float(p[1]), 2)])
        if pts:
            self._send({"c": cam, "t": round(wall, 3), "p": pts})
        self._end_tracks(wall)

    def _keep_crop(self, key, img, box, conf, w, h):
        import cv2
        x1, y1, x2, y2 = [int(v) for v in box]
        if x1 < 5 or y1 < 5 or x2 > w - 5 or y2 > h - 3 or y2 - y1 < 40:
            return
        score = (y2 - y1) * conf
        best = self.crops[key]
        if len(best) == 3 and score <= best[-1][0]:
            return
        best.append((score, cv2.resize(img[y1:y2, x1:x2], (128, 256))))
        best.sort(key=lambda s: -s[0])
        del best[3:]

    def _end_tracks(self, wall: float):
        ended = [k for k, t in self.last_seen.items() if wall - t > self.end_after_s]
        if not ended:
            return
        if self.reid is not None:
            with_crops = [k for k in ended if self.crops.get(k)]
            crops = [c for k in with_crops for _, c in self.crops[k]]
            if crops:
                embs = self.reid.embed(crops)
                i = 0
                for k in with_crops:
                    n = len(self.crops[k])
                    e = embs[i:i + n].mean(axis=0)
                    i += n
                    self._send({"c": k[0], "l": f"{self.tag}.{k[1]}",
                                "e": base64.b64encode(e.astype(np.float16).tobytes()).decode()})
        for k in ended:
            self.last_seen.pop(k, None)
            self.last_sent.pop(k, None)
            self.crops.pop(k, None)


# ------------------------------------------------------------------ matcher process
class LiveMatcher:
    def __init__(self, m: CrossCamMatcher, run_dir: Path, lateness_s: float = 1.0):
        # m is a FloorTracker in production (fuse, then track); any CrossCamMatcher has the same interface
        self.m, self.run_dir, self.lateness_s = m, run_dir, lateness_s
        self.bins: dict[int, dict] = defaultdict(dict)          # step index -> {(cam, lid): (x, y)}
        self.last_step_t = None
        self.points = self.late_points = self.msgs = 0
        self.minute_rows: list[dict] = []
        self.local_points: dict[int, dict] = defaultdict(lambda: defaultdict(int))
        self.next_minute = None
        self.con = store.connect(run_dir / "counts.db")

    def handle(self, msg: dict):
        self.msgs += 1
        cam = int(msg["c"])
        if "e" in msg:
            e = np.frombuffer(base64.b64decode(msg["e"]), dtype=np.float16).astype(np.float32)
            self.m.set_embedding(cam, msg["l"], e)   # the matcher holds it until it knows that track
            return
        idx = int(msg["t"] // STEP_S)
        if self.last_step_t is not None and idx * STEP_S <= self.last_step_t:
            self.late_points += len(msg["p"])                   # that step was already matched
            return
        minute = int(msg["t"] // 60) * 60
        for lid, x, y in msg["p"]:
            self.bins[idx][(cam, lid)] = (x, y)
            self.local_points[minute][(cam, lid)] += 1     # for the "no de-dup" comparison
            self.points += 1

    def tick(self, now: float):
        for idx in sorted(i for i in self.bins if (i + 1) * STEP_S + self.lateness_s < now):
            obs = [(c, l, x, y) for (c, l), (x, y) in self.bins.pop(idx).items()]
            t = idx * STEP_S
            self.m.step(t, obs)
            self.last_step_t = t
        if self.last_step_t is None:
            return
        # a step with no data still moves time forward (tracks end, gap windows close)
        if not self.bins and now - self.last_step_t > STEP_S + self.lateness_s:
            self.m.step(self.last_step_t + STEP_S, [])
            self.last_step_t += STEP_S
        self._close_minutes()

    def watermark(self) -> float:
        m = self.m
        return self.last_step_t - (m.end_after_s + (m.max_transit_s if m.topology else 0.0))

    def _close_minutes(self):
        if self.next_minute is None:
            self.next_minute = int(self.last_step_t // 60) * 60
        while self.next_minute + 60 <= self.watermark():
            a, b = self.next_minute, self.next_minute + 60
            uniq = sum(1 for members in self.m.groups().values()
                       if sum(1 for k in members for t, _, _ in self.m.tracks[k].pts if a <= t < b) >= 2)
            local = self.local_points.pop(a, {})
            row = dict(ts=a, unique_visitors=uniq, camera_tracks=sum(1 for n in local.values() if n >= 2),
                       merges_overlap=self.m.merges["overlap"], merges_gap=self.m.merges["gap"])
            store.write_visitors(self.con, row)
            self.minute_rows.append(row)
            self.next_minute = b
            self.m.prune(before_t=a - 120)       # finished more than 2 minutes before the minute we just closed


class MatcherCollector:
    def __init__(self, lm: LiveMatcher):
        self.lm = lm

    def collect(self):
        from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily
        lm, m = self.lm, self.lm.m
        c = CounterMetricFamily("vs_crosscam_merges", "Local tracks joined into one person", labels=["kind"])
        for kind, n in m.merges.items():
            c.add_metric([kind], n)
        yield c
        yield CounterMetricFamily("vs_matcher_points", "Floor points received", value=lm.points)
        yield CounterMetricFamily("vs_matcher_late_points", "Floor points that arrived after their step was matched",
                                  value=lm.late_points)
        g = GaugeMetricFamily("vs_matcher_lag_seconds", "Wall clock minus the last matched step")
        if lm.last_step_t is not None:
            g.add_metric([], time.time() - lm.last_step_t)
        yield g
        g = GaugeMetricFamily("vs_matcher_active_tracks", "Local tracks the matcher holds")
        g.add_metric([], len(m.tracks))
        yield g
        if lm.minute_rows:
            r = lm.minute_rows[-1]
            for name, key, help_ in [("vs_unique_visitors_last_minute", "unique_visitors", "People in the last closed minute, each counted once"),
                                     ("vs_camera_tracks_last_minute", "camera_tracks", "Same minute, summed over cameras (no de-dup)")]:
                g = GaugeMetricFamily(name, help_)
                g.add_metric([], r[key])
                yield g


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--floor-calib", required=True, help="site floor map JSON (pipeline/floor.py)")
    ap.add_argument("--topology", help="JSON {cam: [cams a person can walk to next, out of view]}; enables gap matching")
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--metrics-port", type=int)
    ap.add_argument("--heartbeat", help="file to touch every second (the supervisor watches it)")
    ap.add_argument("--duration", type=float, default=0)
    a = ap.parse_args()

    run_dir = Path(a.run_dir)
    fm = FloorMap.load(Path(a.floor_calib))
    topo = {int(k): set(v) for k, v in json.loads(Path(a.topology).read_text()).items()} if a.topology else None
    m = FloorTracker(overlaps=fm.overlaps(), topology=topo)
    lm = LiveMatcher(m, run_dir)
    if a.metrics_port:
        from prometheus_client import start_http_server
        from prometheus_client.core import REGISTRY
        REGISTRY.register(MatcherCollector(lm))
        start_http_server(a.metrics_port, addr="127.0.0.1")
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 << 20)
    sock.bind(("127.0.0.1", a.port))
    sock.settimeout(0.1)
    stop = threading.Event()
    install_stop(stop)
    hb = Path(a.heartbeat) if a.heartbeat else None
    deadline = time.time() + a.duration if a.duration > 0 else float("inf")
    last_tick = last_hb = 0.0
    print(f"matcher on udp 127.0.0.1:{a.port}; {len(fm.H)} cameras; overlaps {dict((c, sorted(v)) for c, v in m.overlaps.items())}", flush=True)
    while not stop.is_set() and time.time() < deadline:
        try:
            data, _ = sock.recvfrom(65536)
            lm.handle(json.loads(data))
        except socket.timeout:
            pass
        except (ValueError, KeyError) as e:
            print("bad message:", e, flush=True)
        now = time.time()
        if now - last_tick >= 0.25:
            lm.tick(now)
            last_tick = now
        if hb and now - last_hb >= 1.0:
            hb.write_text(f"{now:.3f}")
            last_hb = now
    print(json.dumps({"points": lm.points, "late_points": lm.late_points, "merges": m.merges,
                      "minutes": lm.minute_rows[-3:]}), flush=True)


if __name__ == "__main__":
    main()
