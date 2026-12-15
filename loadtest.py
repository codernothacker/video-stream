#!/usr/bin/env python3
"""Load test: run the pipeline at N = 1, 2, 4, ... cameras and find where it stops keeping up.

  python loadtest.py --label naive-main --mode naive --steps 1,2,3,4,6 --duration 45
  python loadtest.py --label batched-5fps --mode batched --steps 1,4,8,16,24,30 --detect-fps 5 --resize 640x360

Needs the rig running with enough cameras (cd rig && python3 rig.py server start && python3 rig.py up 30).
Writes results/<label>.json, results/<label>.md and results/<label>.png.

A step "keeps up" when, for every camera, over the steady part of the run (after warm-up):
  analysed fps >= 90 % of the target   (target = --detect-fps, or the stream's own fps when analysing every frame)
  lag grows by < 0.05 s per second      (falling further behind live = queueing somewhere)
  frames lost upstream < 1 %            (the NVR or network dropped frames we never saw)
"""
from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import sys
import time
import urllib.request
from collections import defaultdict
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parent
STREAM_FPS = {"main": 25, "sub": 15}
WARMUP_S = 10.0
MIN_WINDOW_S = 15.0


def rig_ready_paths() -> int:
    try:
        with urllib.request.urlopen("http://127.0.0.1:9997/v3/paths/list?itemsPerPage=1000", timeout=2) as r:
            return sum(1 for p in json.load(r)["items"] if p.get("ready"))
    except Exception:
        return -1


def tree_cpu_seconds(proc: psutil.Process, seen: dict[int, float]) -> float:
    """CPU seconds used by the process tree so far. Keeps each PID's last value, so a child that
    exits doesn't make the total go backwards."""
    for p in [proc] + proc.children(recursive=True):
        try:
            t = p.cpu_times()
            seen[p.pid] = max(seen.get(p.pid, 0.0), t.user + t.system)
        except psutil.Error:
            pass
    return sum(seen.values())


def gpu_util_pct() -> float | None:
    """GPU busy %, sampled now. NVIDIA: nvidia-smi. Apple silicon: IOAccelerator 'Device Utilization %'
    from ioreg (no sudo needed). None if neither is available."""
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=3)
        if out.returncode == 0 and out.stdout.strip():
            return float(out.stdout.split()[0])
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass
    try:
        out = subprocess.run(["ioreg", "-r", "-d", "1", "-w", "0", "-c", "IOAccelerator"],
                             capture_output=True, text=True, timeout=3).stdout
        key = '"Device Utilization %"='
        if key in out:
            return float(out.split(key, 1)[1].split(",")[0].split("}")[0])
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass
    return None


def tree_rss_mb(proc: psutil.Process) -> float:
    total = 0
    for p in [proc] + proc.children(recursive=True):
        try:
            total += p.memory_info().rss
        except psutil.Error:
            pass
    return total / 1e6


def analyse(run_dir: Path, target_fps: float) -> dict:
    rows = defaultdict(list)
    for f in run_dir.glob("stats*.jsonl"):
        for line in f.read_text().splitlines():
            r = json.loads(line)
            rows[r["cam"]].append(r)
    per_cam = {}
    for cam, snaps in sorted(rows.items()):
        snaps.sort(key=lambda r: r["t"])
        started = [s for s in snaps if s["inferred"] > 0]
        if not started:
            per_cam[cam] = {"ok": False, "why": "never analysed a frame", "fps": 0.0}
            continue
        t0 = started[0]["t"] + WARMUP_S
        win = [s for s in snaps if s["t"] >= t0]
        if len(win) < 2:
            per_cam[cam] = {"ok": False, "why": "run too short after warm-up", "fps": 0.0}
            continue
        a, b = win[0], win[-1]
        dt = b["t"] - a["t"]
        if dt < MIN_WINDOW_S:
            # A slow start (e.g. 30 hardware decoders initialising) can leave only a sliver of steady state.
            # Dividing by a 0.05 s window once produced "18 fps" against a 5 fps target; never judge on that.
            per_cam[cam] = {"ok": False, "fps": 0.0,
                            "why": f"only {dt:.1f}s of steady state (started {started[0]['t'] - snaps[0]['t']:.0f}s late)"}
            continue

        def d(k):
            return b[k] - a[k]

        decoded, inferred = d("decoded"), d("inferred")
        c = {
            "fps": inferred / dt,                                   # frames analysed per second
            "decoded_fps": decoded / dt,
            "lost_pct": 100 * d("lost_upstream") / max(1, decoded + d("lost_upstream")),
            "stale_pct": 100 * d("dropped_stale") / max(1, d("sampled")),
            "lag_end_s": b["lag_s"],
            "lag_growth": (b["lag_s"] - a["lag_s"]) / dt,           # seconds of extra lag per second
            "infer_ms": 1000 * d("infer_s") / max(1, inferred),
            "decode_ms": 1000 * d("decode_s") / max(1, decoded),
            "convert_ms": 1000 * d("convert_s") / max(1, d("sampled")),
            "reconnects": b["reconnects"],
        }
        why = []
        if c["fps"] < 0.9 * target_fps:
            why.append(f"analysed {c['fps']:.1f} of {target_fps:g} fps")
        if c["lag_growth"] > 0.05:
            why.append(f"lag growing {c['lag_growth']:.2f} s/s")
        if c["lost_pct"] > 1:
            why.append(f"{c['lost_pct']:.0f}% frames lost upstream")
        c["ok"], c["why"] = not why, "; ".join(why)
        per_cam[cam] = c
    return per_cam


def run_step(a, n: int) -> dict:
    run_dir = ROOT / "runs" / a.label / f"n{n:02d}"
    if run_dir.exists():
        for f in run_dir.iterdir():
            f.unlink()
    run_dir.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, "-m", "pipeline.run", "--mode", a.mode, "--cams", str(n), "--stream", a.stream,
           "--detect-fps", str(a.detect_fps), "--duration", str(a.duration), "--run-dir", str(run_dir),
           "--imgsz", str(a.imgsz)]
    if a.resize:
        cmd += ["--resize", a.resize]
    if a.hwaccel:
        cmd += ["--hwaccel", a.hwaccel]
    if a.weights:
        cmd += ["--weights", a.weights]
    if a.mode == "sharded":
        cmd += ["--workers", str(a.workers)]
    base = [g for g in (gpu_util_pct() for _ in range(3) if not time.sleep(1)) if g is not None]
    gpu_base = statistics.mean(base) if base else None   # GPU busy % before the pipeline starts (display, other apps)
    sys_cpu0 = psutil.cpu_times()
    t0 = time.time()
    proc = subprocess.Popen(cmd, cwd=ROOT, stdout=open(run_dir / "run.log", "w"), stderr=subprocess.STDOUT)
    ps = psutil.Process(proc.pid)
    rss_max, samples, seen = 0.0, [], {}
    while proc.poll() is None:
        time.sleep(2)
        try:
            cpu = tree_cpu_seconds(ps, seen)
            rss_max = max(rss_max, tree_rss_mb(ps))
            samples.append((time.time(), cpu, gpu_util_pct()))
        except psutil.Error:
            pass
    wall = time.time() - t0
    sys_cpu1 = psutil.cpu_times()
    # CPU cores used by the pipeline over the second half of the run (after models have loaded)
    half = [s for s in samples if s[0] >= t0 + wall / 2]
    cores = (half[-1][1] - half[0][1]) / (half[-1][0] - half[0][0]) if len(half) >= 2 else float("nan")
    gpus = [s[2] for s in half if s[2] is not None]
    gpu_pct = statistics.mean(gpus) if gpus else None
    busy = lambda c: c.user + c.system + getattr(c, "nice", 0)  # noqa: E731
    sys_util = 100 * (busy(sys_cpu1) - busy(sys_cpu0)) / max(1e-9, sum(sys_cpu1) - sum(sys_cpu0))
    target = a.detect_fps or STREAM_FPS[a.stream]
    per_cam = analyse(run_dir, target)
    for cam in range(1, n + 1):
        if cam not in per_cam:
            per_cam[cam] = {"ok": False, "fps": 0.0, "why": f"no stats at all (crashed? see {run_dir.name}/cam{cam:02d}.log)"}
    per_cam = dict(sorted(per_cam.items()))
    ok = [c for c in per_cam.values() if c.get("ok")]
    fps = [c["fps"] for c in per_cam.values()]
    timings = [json.loads(f.read_text()) for f in list(run_dir.glob("batches*.json")) + list(run_dir.glob("detector_cam*.json"))]
    batches = {}
    if timings:
        imgs = sum(t["images"] for t in timings) or 1
        batches = {"mean_batch": sum(t["images"] for t in timings) / max(1, sum(t["calls"] for t in timings))}
        for k in ("preprocess", "inference", "postprocess"):
            batches[k] = sum(t[f"{k}_ms_per_image"] * t["images"] for t in timings) / imgs
    vals = lambda k: [c[k] for c in per_cam.values() if k in c]  # noqa: E731
    step = {
        "n": n, "keeps_up": len(ok) == n, "cams_ok": len(ok),
        "target_fps": target,
        "fps_min": min(fps) if fps else 0, "fps_mean": statistics.mean(fps) if fps else 0,
        "total_analysed_fps": sum(fps),
        "lag_growth_max": max(vals("lag_growth") or [0]), "lag_end_max": max(vals("lag_end_s") or [0]),
        "lost_pct_max": max(vals("lost_pct") or [0]), "stale_pct_mean": statistics.mean(vals("stale_pct") or [0]),
        "infer_ms_mean": statistics.mean(vals("infer_ms") or [0]),
        "decode_ms_mean": statistics.mean(vals("decode_ms") or [0]),
        "convert_ms_mean": statistics.mean(vals("convert_ms") or [0]),
        "cpu_cores": cores, "system_cpu_pct": sys_util, "rss_mb_max": rss_max, "gpu_pct": gpu_pct, "gpu_base_pct": gpu_base,
        "mean_batch": batches.get("mean_batch"),
        "pre_ms": batches.get("preprocess"), "net_ms": batches.get("inference"), "post_ms": batches.get("postprocess"),
        "first_problem": next((f"cam{c:02d}: {v['why']}" for c, v in per_cam.items() if not v.get("ok")), ""),
        "per_cam": per_cam,
    }
    return step


def fmt3(s) -> str:
    if s.get("pre_ms") is None:
        return "n/a"
    return f"{s['pre_ms']:.1f} / {s['net_ms']:.1f} / {s['post_ms']:.1f}"


def fmt_gpu(v) -> str:
    return "n/a" if v is None else f"{v:.0f}"


def write_outputs(a, steps: list[dict]):
    out = ROOT / "results"
    out.mkdir(exist_ok=True)
    meta = {k: getattr(a, k) for k in ["label", "mode", "workers", "stream", "detect_fps", "resize", "imgsz", "duration", "hwaccel", "weights"]}
    (out / f"{a.label}.json").write_text(json.dumps({"meta": meta, "machine": machine(), "steps": steps}, indent=1))
    lines = [f"# Load test: {a.label}", "",
             f"mode `{a.mode}`, stream `{a.stream}`, analyse {'every frame' if not a.detect_fps else f'{a.detect_fps:g} fps'}"
             f"{', resize ' + a.resize if a.resize else ''}{', hw decode ' + a.hwaccel if a.hwaccel else ', CPU decode'}, model {a.weights or 'yolo11n.pt'} imgsz {a.imgsz}, {a.duration:g} s per step, "
             f"machine: {machine()}", "",
             "| cams | keeps up | analysed fps/cam (min / mean) | lag growth (s/s, max) | lost upstream % (max) "
             "| stale drop % | detect+track ms/frame | of which pre / net / post ms | batch | convert ms/frame | CPU cores | GPU busy % | RAM MB | first problem |",
             "|---:|:---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|"]
    for s in steps:
        lines.append(f"| {s['n']} | {'yes' if s['keeps_up'] else '**no**'} | {s['fps_min']:.1f} / {s['fps_mean']:.1f} "
                     f"| {s['lag_growth_max']:.2f} | {s['lost_pct_max']:.1f} | {s['stale_pct_mean']:.0f} "
                     f"| {s['infer_ms_mean']:.1f} | {fmt3(s)} | {(s['mean_batch'] or 0):.1f} | {s['convert_ms_mean']:.1f} "
                     f"| {s['cpu_cores']:.1f} | {fmt_gpu(s['gpu_pct'])} (idle {fmt_gpu(s['gpu_base_pct'])}) | {s['rss_mb_max']:.0f} | {s['first_problem']} |")
    (out / f"{a.label}.md").write_text("\n".join(lines) + "\n")
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        n = [s["n"] for s in steps]
        fig, ax = plt.subplots(1, 2, figsize=(11, 4))
        ax[0].plot(n, [s["fps_min"] for s in steps], "o-", label="slowest camera")
        ax[0].plot(n, [s["fps_mean"] for s in steps], "s--", label="mean camera")
        ax[0].axhline(steps[0]["target_fps"], color="grey", ls=":", label="target")
        ax[0].set(xlabel="cameras", ylabel="frames analysed per second, per camera", title="Does each camera keep up?")
        ax[0].legend()
        ax[1].plot(n, [s["cpu_cores"] for s in steps], "o-", label="CPU cores used")
        ax[1].plot(n, [s["lag_growth_max"] * 10 for s in steps], "s--", label="lag growth ×10 (s/s)")
        if any(s.get("gpu_pct") is not None for s in steps):
            ax[1].plot(n, [(s.get("gpu_pct") or 0) / 10 for s in steps], "^:", label="GPU busy % ÷10")
        ax[1].set(xlabel="cameras", title="Cost and backlog")
        ax[1].legend()
        fig.suptitle(a.label)
        fig.tight_layout()
        fig.savefig(out / f"{a.label}.png", dpi=110)
    except Exception as e:  # noqa: BLE001
        print("chart skipped:", e)


def machine() -> str:
    import platform
    try:
        chip = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True).stdout.strip()
    except Exception:  # noqa: BLE001
        chip = platform.processor()
    try:  # NVIDIA box: name the GPU too
        gpu = subprocess.run(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
                             capture_output=True, text=True, timeout=5).stdout.strip().splitlines()[0]
        chip = f"{gpu} + {chip or platform.machine()}"
    except (FileNotFoundError, IndexError, subprocess.TimeoutExpired):
        pass
    return f"{chip or platform.machine()}, {psutil.cpu_count()} cores, {psutil.virtual_memory().total / 2**30:.0f} GB"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--label", required=True)
    ap.add_argument("--mode", choices=["naive", "batched", "sharded"], required=True)
    ap.add_argument("--workers", type=int, default=4, help="(sharded) worker processes")
    ap.add_argument("--steps", default="1,2,4")
    ap.add_argument("--stream", choices=list(STREAM_FPS), default="main")
    ap.add_argument("--detect-fps", type=float, default=0.0)
    ap.add_argument("--resize")
    ap.add_argument("--hwaccel", choices=["videotoolbox", "cuda"])
    ap.add_argument("--weights", help="model file in models/, e.g. yolo11n.engine (TensorRT); default yolo11n.pt")
    ap.add_argument("--imgsz", type=int, default=640)
    ap.add_argument("--duration", type=float, default=45)
    ap.add_argument("--stop-after-fail", type=int, default=2, help="stop after this many failing steps in a row")
    a = ap.parse_args()
    steps_n = [int(x) for x in a.steps.split(",")]
    have = rig_ready_paths()
    if have < 0:
        sys.exit("rig not reachable: cd rig && python3 rig.py server start && python3 rig.py up 30")
    if have < max(steps_n):
        sys.exit(f"rig has only {have} live paths; need at least {max(steps_n)} cameras up")
    steps, fails = [], 0
    for n in steps_n:
        s = run_step(a, n)
        steps.append(s)
        print(f"[{a.label}] {n:2d} cams: {'KEEPS UP' if s['keeps_up'] else 'FALLS BEHIND'}  "
              f"fps/cam min {s['fps_min']:.1f} mean {s['fps_mean']:.1f} (target {s['target_fps']:g})  "
              f"lag growth {s['lag_growth_max']:.2f} s/s  lost {s['lost_pct_max']:.1f}%  "
              f"detect {s['infer_ms_mean']:.1f} ms (pre/net/post {fmt3(s)}, batch {(s['mean_batch'] or 0):.1f})  CPU {s['cpu_cores']:.1f} cores  GPU {fmt_gpu(s['gpu_pct'])}% (idle {fmt_gpu(s['gpu_base_pct'])}%)  RAM {s['rss_mb_max']:.0f} MB"
              f"{'  <- ' + s['first_problem'] if s['first_problem'] else ''}", flush=True)
        write_outputs(a, steps)
        fails = 0 if s["keeps_up"] else fails + 1
        if fails >= a.stop_after_fail:
            print(f"[{a.label}] stopping: {fails} failing steps in a row")
            break


if __name__ == "__main__":
    main()
