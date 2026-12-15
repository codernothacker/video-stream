"""Check the live matcher process against the offline result, using WILDTRACK tracks sent over UDP.

  .venv/bin/python -m eval.live_feed_test [--speed 4] [--cams 30]

Starts `python -m pipeline.matcher` exactly as the supervisor would, then plays the per-camera tracks (ground-truth
boxes + our tracker) as worker messages, `--speed` times faster than real time. Afterwards the per-minute unique
visitors the matcher wrote to counts.db are compared with the same minutes counted offline by the same FloorTracker.

--cams 30 also measures the matcher under a 30-camera load: WILDTRACK's 7 cameras are copied into 4 disjoint
"buildings" side by side (28 cameras, shifted 100 m apart on the floor), and its CPU time is read from /proc-style
process accounting at the end.
"""
from __future__ import annotations

import argparse
import json
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from collections import defaultdict
from pathlib import Path

import numpy as np
import psutil

from eval import wildtrack as wt
from eval.crosscam_eval import gt_detections, local_tracks
from pipeline.crosscam import FloorTracker
from pipeline.floor import FloorMap


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--speed", type=float, default=1.0, help="1 = real time (the matcher's lateness rules are in wall time)")
    ap.add_argument("--copies", type=int, default=1, help="copies of the 7 cameras (4 = 28 cameras)")
    ap.add_argument("--port", type=int, default=9151)
    a = ap.parse_args()

    frames = wt.load_gt()
    fm = wt.load_floor_map()
    tracks = local_tracks(frames, gt_detections(frames), fm, track=True)
    run_dir = Path(tempfile.mkdtemp(prefix="m7-live-"))

    # a site file with `copies` buildings, 100 m apart, so the copies can never match each other
    H, sizes = {}, {}
    for k in range(a.copies):
        shift = np.array([[1, 0, 0], [0, 1, 100.0 * k], [0, 0, 1]])
        for c in wt.CAMS:
            H[c + 10 * k] = (shift @ fm.H[c]).tolist()
            sizes[c + 10 * k] = wt.IMG_WH
    x0, x1, y0, y1 = fm.area
    site = FloorMap({int(c): np.array(h) for c, h in H.items()}, area=(x0, x1, y0, y1 + 100 * (a.copies - 1)),
                    image_size=sizes)
    site.save(run_dir / "site.json")

    proc = subprocess.Popen([sys.executable, "-m", "pipeline.matcher", "--run-dir", str(run_dir), "--floor-calib",
                             str(run_dir / "site.json"), "--port", str(a.port)],
                            stdout=open(run_dir / "matcher.log", "w"), stderr=subprocess.STDOUT)
    time.sleep(3)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    by_fid = defaultdict(lambda: defaultdict(list))
    for cam, rows in tracks.items():
        for fid, lid, b, c, p in rows:
            if p is not None:
                by_fid[fid][cam].append((lid, float(p[0]), float(p[1])))
    # replay: dataset time t is sent as wall time base + t, like a worker stamping frames as it decodes them
    base = time.time() + 1
    t_start = base
    sent = 0
    for f in frames:
        while time.time() - t_start < f.t / a.speed:
            time.sleep(0.001)
        for k in range(a.copies):
            for cam, pts in by_fid[f.fid].items():
                msg = {"c": cam + 10 * k, "t": base + f.t,
                       "p": [[f"w0.1.{lid}", x, y + 100 * k] for lid, x, y in pts]}
                sock.sendto(json.dumps(msg, separators=(",", ":")).encode(), ("127.0.0.1", a.port))
                sent += 1
    # keep the matcher running until the last minute is past its watermark, then stop it
    time.sleep(max(5.0, 60 - (base + frames[-1].t) % 60 + 4))
    cpu = psutil.Process(proc.pid).cpu_times()
    proc.terminate()
    proc.wait(10)
    live = {ts: (u, ct) for ts, u, ct, *_ in sqlite3.connect(run_dir / "counts.db").execute("SELECT * FROM visitors")}

    # offline, same algorithm, same minute windows (copy 0 only)
    m = FloorTracker(overlaps=fm.overlaps())
    for f in frames:
        m.step(base + f.t, [(cam, f"w0.1.{lid}", x, y) for cam, pts in by_fid[f.fid].items() for lid, x, y in pts])
    m.finish()
    wall = time.time() - t_start
    print(f"sent {sent} datagrams for {len(frames)} steps x {7 * a.copies} cameras in {wall:.0f}s; "
          f"matcher CPU {cpu.user + cpu.system:.1f}s ({100 * (cpu.user + cpu.system) / wall:.0f}% of one core)")
    print("minute  live_unique  offline_unique (per copy)  live_camera_tracks")
    for off in sorted(live):
        a0, b0 = off, off + 60
        n = sum(1 for g, ms in m.groups().items()
                if sum(1 for k in ms for t, _, _ in m.tracks[k].pts if a0 <= t < b0) >= 2)
        print(f"{time.strftime('%H:%M', time.localtime(off)):>6s}  {live[off][0]:11d}  {n * a.copies:14d}  {live[off][1]:12d}")
    print("log:", run_dir / "matcher.log")
    print((run_dir / "matcher.log").read_text()[-600:])


if __name__ == "__main__":
    main()
