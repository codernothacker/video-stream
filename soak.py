#!/usr/bin/env python3
"""Soak test: run the whole system for hours with chaos, then judge it against criteria fixed in advance.

  python soak.py --label dev --hours 0.33 --config sub5 --chaos-every 60 --chaos-scale 0.3 --chaos-once-each
  python soak.py --label mac-12h --hours 12 --config sub5             # overnight on the Mac
  (on Modal: gpu/soak.py runs  soak.py --config g25)

What it does
  1. rig: NVR up, 30 cameras publishing, 30 per-camera Toxiproxy links (for link faults)
  2. pipeline: --mode supervised, all cameras read through the links, live metrics on :9100+ / :9099
  3. chaos: rig/chaos.py fires one fault every --chaos-every seconds
  4. every 30 s: RSS / fds / threads / CPU of every process, GPU busy + memory, swap -> soak_samples.jsonl
  5. at the end (or Ctrl-C): stop chaos and pipeline cleanly, then scripts/soak_report.py -> results/soak-<label>/
On macOS it re-runs itself under `caffeinate` so the machine doesn't sleep mid-soak.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from pipeline.events import log_event  # noqa: E402
from pipeline.sysmon import gpu_mem_used_mb, gpu_util_pct  # noqa: E402

CONFIGS = {
    # name: (pipeline args, stream, target fps)
    "sub5": (["--stream", "sub", "--detect-fps", "5", "--workers", "2"], "sub", 5),
    # Mac soak: 30 x 4 fps = 120 frames/s, ~80% of what the M4 sustains (30 x 5 fps dipped to 85% at times).
    # A soak tests stability, so it runs with headroom, like a real deployment would.
    "sub4": (["--stream", "sub", "--detect-fps", "4", "--workers", "2"], "sub", 4),
    # The Mac overnight soak. This MacBook Air M4 has no fan: over an hour of GPU load its throughput fell from
    # ~147 to ~88 frames/s, so 30 x 2 fps (60 frames/s) leaves headroom. The overnight run checks long-run
    # stability (leaks, reconnects, supervisor, chaos recovery); full load is the L4 soak's job (g25).
    "sub2": (["--stream", "sub", "--detect-fps", "2", "--workers", "2"], "sub", 2),
    "main5": (["--stream", "main", "--detect-fps", "5", "--resize", "640x360", "--workers", "4"], "main", 5),
    # --mem-growth-limit-mb: the L4 soak saw workers grow 75-120 MB/h (cause still open). Until that's fixed a
    # worker that has grown 1.5 GB past its warmed-up size is restarted gracefully: its 5 cameras miss ~30 s,
    # instead of the box running out of memory on day 3. At ~100 MB/h that's one recycle per worker per ~15 h.
    # Not on the Mac configs: under swap pressure macOS RSS swings by ±1 GB on its own (soak-mac-12h).
    "g25": (["--stream", "main", "--resize", "640x360", "--hwaccel", "cuda", "--workers", "6",
             "--weights", "yolo11n.engine", "--mem-growth-limit-mb", "1500"], "main", 25),
}


def sh(cmd: list[str], cwd=ROOT / "rig") -> str:
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True).stdout.strip()


def sample(run_dir: Path, sup: subprocess.Popen) -> dict:
    procs = {"supervisor": sup.pid}
    for f in (run_dir / "pids").glob("worker*.pid"):
        try:
            procs[f.stem] = int(f.read_text())
        except ValueError:
            pass
    out = {"t": round(time.time(), 1), "supervisor_alive": sup.poll() is None, "procs": {}}
    for name, pid in procs.items():
        try:
            p = psutil.Process(pid)
            with p.oneshot():
                out["procs"][name] = {"pid": pid, "rss_mb": round(p.memory_info().rss / 1e6, 1),
                                      "fds": p.num_fds() if hasattr(p, "num_fds") else None,
                                      "threads": p.num_threads(),
                                      "cpu_s": round(sum(p.cpu_times()[:2]), 1)}
        except psutil.Error:
            pass
    rig_cpu = 0.0
    for p in psutil.process_iter(["name", "cpu_times"]):
        if p.info["name"] in ("ffmpeg", "mediamtx", "toxiproxy-server") and p.info["cpu_times"]:
            rig_cpu += p.info["cpu_times"].user + p.info["cpu_times"].system
    out.update(rig_cpu_s=round(rig_cpu, 1), gpu_pct=gpu_util_pct(), gpu_mem_mb=gpu_mem_used_mb(),
               swap_used_mb=round(psutil.swap_memory().used / 1e6), mem_avail_mb=round(psutil.virtual_memory().available / 1e6))
    return out


def watch_nvr(run_dir: Path, cams: int, stream: str, stop: dict):
    """Every 2 s ask the NVR (MediaMTX API) which camera streams are live, and log each change. The report
    then measures pipeline recovery from when the camera was really back, not from when the fault 'ended'
    (on the L4, one camera's publisher took ~45 s to return after an NVR restart)."""
    import urllib.request
    st = 1 if stream == "main" else 2
    want = {f"Streaming/Channels/{c * 100 + st}": c for c in range(1, cams + 1)}
    up = {c: True for c in want.values()}
    while not stop["now"]:
        try:
            with urllib.request.urlopen("http://127.0.0.1:9997/v3/paths/list?itemsPerPage=1000", timeout=2) as r:
                live = {p["name"] for p in json.load(r)["items"] if p.get("ready")}
        except Exception:
            live = set()                        # NVR itself unreachable: every camera is gone
        for name, cam in want.items():
            now_up = name in live
            if now_up != up[cam]:
                log_event(run_dir, "nvr_path_up" if now_up else "nvr_path_down", cam=cam)
                up[cam] = now_up
        time.sleep(2)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--label", required=True)
    ap.add_argument("--hours", type=float, required=True)
    ap.add_argument("--config", choices=list(CONFIGS), default="sub5")
    ap.add_argument("--cams", type=int, default=30)
    ap.add_argument("--chaos-every", type=float, default=480)
    ap.add_argument("--chaos-scale", type=float, default=1.0)
    ap.add_argument("--chaos-once-each", action="store_true")
    ap.add_argument("--chaos-types", default="", help="only these chaos events, e.g. nvr_restart (default: all)")
    ap.add_argument("--no-chaos", action="store_true")
    ap.add_argument("--extra", default="", help="extra pipeline args, e.g. '--mem-limit-mb 3000'")
    a = ap.parse_args()

    if sys.platform == "darwin" and not os.environ.get("SOAK_CAFFEINATED"):
        os.environ["SOAK_CAFFEINATED"] = "1"   # keep the Mac awake for the whole run
        os.execvp("caffeinate", ["caffeinate", "-dimsu", sys.executable, *sys.argv])

    run_dir = ROOT / "runs" / f"soak-{a.label}"
    run_dir.mkdir(parents=True, exist_ok=True)
    args, stream, target = CONFIGS[a.config]
    meta = {"label": a.label, "hours": a.hours, "config": a.config, "cams": a.cams, "stream": stream,
            "target_fps": target, "chaos_every_s": None if a.no_chaos else a.chaos_every, "started": time.time(),
            "chaos_types": a.chaos_types or "all",
            "pipeline_args": args + a.extra.split()}
    (run_dir / "soak_meta.json").write_text(json.dumps(meta, indent=1))
    log_event(run_dir, "soak_started", **{k: v for k, v in meta.items() if k != "started"})

    # 1. rig
    print(sh([sys.executable, "rig.py", "server", "start"]))
    print(sh([sys.executable, "rig.py", "up", str(a.cams), "--settle", "5"]).splitlines()[-1])
    print(sh([sys.executable, "rig.py", "links", "up", str(a.cams)]))

    # 2. pipeline, supervised, through the links
    sup = subprocess.Popen([sys.executable, "-m", "pipeline.run", "--mode", "supervised", "--cams", str(a.cams),
                            *args, *a.extra.split(), "--via-proxy", "--metrics-port", "9100", "--duration", "0",
                            "--run-dir", str(run_dir)],
                           cwd=ROOT, stdout=open(run_dir / "supervisor.log", "a"), stderr=subprocess.STDOUT)

    # 3. chaos
    chaos = None
    if not a.no_chaos:
        cmd = [sys.executable, str(ROOT / "rig" / "chaos.py"), "--run-dir", str(run_dir), "--every", str(a.chaos_every),
               "--scale", str(a.chaos_scale), "--cams", str(a.cams), "--stream", stream,
               "--duration", str(a.hours * 3600), "--first-after", str(min(300, a.chaos_every))]
        if a.chaos_once_each:
            cmd.append("--once-each")
        if a.chaos_types:
            cmd += ["--types", a.chaos_types]
        chaos = subprocess.Popen(cmd, cwd=ROOT, stdout=open(run_dir / "chaos.log", "a"), stderr=subprocess.STDOUT)

    stopping = {"now": False}

    def stop(*_):
        stopping["now"] = True
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    import threading
    threading.Thread(target=watch_nvr, args=(run_dir, a.cams, stream, stopping), daemon=True).start()

    # 4. sample until done
    end = time.time() + a.hours * 3600
    samples = open(run_dir / "soak_samples.jsonl", "a")
    print(f"soak '{a.label}' running until {time.strftime('%F %T', time.localtime(end))}; "
          f"dashboard http://127.0.0.1:3000/d/frame-funnel (if ops/observability.sh is running)", flush=True)
    while time.time() < end and not stopping["now"]:
        s = sample(run_dir, sup)
        samples.write(json.dumps(s) + "\n")
        samples.flush()
        if not s["supervisor_alive"]:
            log_event(run_dir, "supervisor_died", code=sup.returncode)   # the one thing that must never happen
            break
        for _ in range(30):
            if stopping["now"] or time.time() >= end:
                break
            time.sleep(1)

    # 5. teardown + report
    if chaos and chaos.poll() is None:
        chaos.terminate()
        chaos.wait(60)
    if sup.poll() is None:
        sup.terminate()
        try:
            sup.wait(60)
        except subprocess.TimeoutExpired:
            sup.kill()
    log_event(run_dir, "soak_finished", early=stopping["now"])
    stopping["now"] = True
    # keep the rig's own logs (camera publishers, NVR) with the run, to tell "camera slow" from "pipeline slow"
    import shutil
    logs = ROOT / "rig" / ".rig" / "logs"
    if logs.exists():
        shutil.copytree(logs, run_dir / "rig_logs", dirs_exist_ok=True)
    subprocess.run([sys.executable, str(ROOT / "scripts" / "soak_report.py"), str(run_dir)], cwd=ROOT)


if __name__ == "__main__":
    main()
