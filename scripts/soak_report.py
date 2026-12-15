#!/usr/bin/env python3
"""Judge a soak run against criteria fixed before it started, and draw what happened.

  python scripts/soak_report.py runs/soak-<label>      -> results/soak-<label>/SOAK.md + heatmap.png + memory.png

Pass criteria (from the M6/M9 plan):
  1. the supervisor itself never restarted (the "no full restart" claim)
  2. every fault recovered, p95 recovery <= 30 s after the fault ended
  3. outside fault windows, >= 99 % of camera-minutes at >= 90 % of the target fps
  4. memory growth < 50 MB/h for every worker that lived >= 1 h (and the supervisor)
  5. every 15-minute report bucket has a row for every camera
Inputs (all written by the run): soak_meta.json, events.jsonl, stats_w*.jsonl, soak_samples.jsonl, counts.db.
"""
from __future__ import annotations

import json
import sqlite3
import sys
import time
from collections import defaultdict
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
WARMUP_S = 180          # model loading + first connections
RECOVERY_LIMIT_S = 30
GOOD_FRACTION = 0.90    # of target fps
AVAIL_TARGET = 99.0     # % of camera-minutes
LEAK_LIMIT = 50.0       # MB per hour


def jl(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()] if path.exists() else []


def fmt_t(t: float) -> str:
    return time.strftime("%H:%M:%S", time.localtime(t))


def memory_breakdown(run_dir: Path, events: list[dict]) -> list[str]:
    """From the workers' own mem_w*.jsonl (pipeline/sysmon.process_memory, once a minute): how each worker's
    memory changed between warm-up and its last sample, split by where it sits. That says what kind of
    growth it is: malloc in use = something holds allocations (a leak); malloc free = the allocator keeps
    freed memory (fragmentation); other = not malloc at all (driver mappings); py_blocks = Python objects."""
    rows = [r for f in sorted(run_dir.glob("mem_w*.jsonl")) for r in jl(f)]
    if not rows:
        return []
    by_pid = defaultdict(list)
    for r in rows:
        by_pid[r["pid"]].append(r)
    keys = [("rss_mb", "RSS"), ("malloc_in_use_mb", "malloc in use"), ("malloc_free_mb", "malloc free, held"),
            ("malloc_mmap_mb", "of which mmap"), ("other_mb", "not malloc"), ("py_blocks", "Python blocks")]
    have = [(k, n) for k, n in keys if any(k in r for r in rows)]
    out = ["", "## Where worker memory went (change from warm-up to last sample)", "",
           "| worker | pid | env | minutes | " + " | ".join(n for _, n in have) + " |",
           "|---|---:|---|---:|" + "---:|" * len(have)]
    for pid, rs in sorted(by_pid.items(), key=lambda kv: (kv[1][0].get("worker", ""), kv[1][0]["t"])):
        rs.sort(key=lambda r: r["t"])
        warm = [r for r in rs if r["t"] >= rs[0]["t"] + WARMUP_S] or rs
        a, z = warm[0], warm[-1]
        env = " ".join(f"{k}={v}" for k, v in sorted(a.get("env", {}).items())) or "—"
        cells = []
        for k, _ in have:
            if k in a and k in z:
                d = z[k] - a[k]
                cells.append(f"{d:+,.0f}" if k == "py_blocks" else f"{d:+.0f} MB")
            else:
                cells.append("—")
        out.append(f"| {a.get('worker', '?')} | {pid} | {env} | {(z['t'] - a['t']) / 60:.0f} | " + " | ".join(cells) + " |")
    out.append("\nmalloc in use growing = something keeps allocations (leak; Python blocks says whether it's Python "
               "objects). malloc free growing = the allocator keeps freed memory (fragmentation). Not malloc "
               "growing = driver or library mappings (CUDA, NVDEC, TensorRT).")
    return out


def main(run_dir: Path):
    meta = json.loads((run_dir / "soak_meta.json").read_text())
    target, n_cams, t0 = meta["target_fps"], meta["cams"], meta["started"]
    events = jl(run_dir / "events.jsonl")
    samples = jl(run_dir / "soak_samples.jsonl")
    t_end = max([s["t"] for s in samples] + [e["t"] for e in events if e["type"] == "soak_finished"] + [t0 + 60])

    # ---- per-camera analysed frames over time, robust to worker restarts (counters restart at 0)
    snaps = defaultdict(list)
    for f in sorted(run_dir.glob("stats_w*.jsonl")):
        for r in jl(f):
            snaps[r["cam"]].append(r)
    series = {}            # cam -> list of (t, analysed_in_interval, interval_s)
    for cam, rows in snaps.items():
        rows.sort(key=lambda r: r["t"])
        last_by_pid, out, last_t = {}, [], None
        for r in rows:
            prev = last_by_pid.get(r["pid"])
            delta = r["inferred"] - prev if prev is not None else r["inferred"]
            last_by_pid[r["pid"]] = r["inferred"]
            dt = r["t"] - last_t if last_t else 5.0
            out.append((r["t"], max(0, delta), max(dt, 0.5)))
            last_t = r["t"]
        series[cam] = out
    cams = list(range(1, n_cams + 1))
    n_min = int((t_end - t0) // 60) + 1
    per_min = np.zeros((n_cams, n_min))
    for cam, rows in series.items():
        if not 1 <= cam <= n_cams:
            continue
        for t, d, dt in rows:          # spread each interval's frames over the time it covers, across minute edges
            a = t - dt
            while a < t:
                m = int((a - t0) // 60)
                edge = min(t, t0 + (m + 1) * 60)
                if 0 <= m < n_min:
                    per_min[cam - 1, m] += d * (edge - a) / dt
                a = edge
    fps_min = per_min / 60.0

    # ---- fault windows from chaos events, and which cameras each touched
    worker_cams = {}
    faults = []
    for e in events:
        if e["type"] == "worker_started":
            worker_cams[e["worker"]] = e["cams"]
        if e["type"] == "chaos_end":
            aff = e.get("affected")
            if aff == "all":
                aff_cams = cams
            elif isinstance(aff, str) and aff.startswith("worker:"):
                aff_cams = worker_cams.get(int(aff.split(":")[1]), [])
            else:
                aff_cams = aff or []
            faults.append({"kind": e["kind"], "text": e.get("text", ""), "start": e["start"],
                           "end": e["start"] + e["duration_s"], "cams": aff_cams})

    nvr = defaultdict(list)    # cam -> [(t, up?)] from soak.py's NVR watcher
    for e in events:
        if e["type"] in ("nvr_path_up", "nvr_path_down"):
            nvr[e["cam"]].append((e["t"], e["type"] == "nvr_path_up"))

    def camera_back(cam: int, start: float, end: float) -> float:
        """When the camera's stream was really available at the NVR again. If it never left the NVR (link faults,
        worker kills), that's simply the end of the fault."""
        downs = [t for t, u in nvr[cam] if not u and start - 2 <= t <= end + 10]
        if not downs:
            return end
        ups = [t for t, u in nvr[cam] if u and t > downs[0]]
        return max(end, ups[0]) if ups else end + 600

    def recovery(cam: int, start: float, end: float):
        """First 5-s interval after the camera is back where it analyses >= half the target rate again.
        Returns (camera back after fault end, pipeline recovery after camera back, frames lost)."""
        back = camera_back(cam, start, end)
        for t, d, dt in series.get(cam, []):
            if t > back and d / dt >= 0.5 * target:
                lost = target * (t - start) - sum(dd for tt, dd, _ in series[cam] if start <= tt <= t)
                return max(0.0, back - end), max(0.0, t - back), max(0.0, lost)
            if t > back + 600:
                break
        return max(0.0, back - end), None, None

    rec_all = []
    for f in faults:
        recs = [recovery(c, f["start"], f["end"]) for c in f["cams"]]
        done = [r for r in recs if r[1] is not None]
        f["recovered"] = len(done) == len(recs)
        # a fault whose camera came back less than RECOVERY_LIMIT_S before the run stopped had no chance to
        # recover on the record: report it as cut off, and leave it out of the recovery criterion
        f["cut_off"] = not f["recovered"] and f["cams"] and all(
            f["end"] + r[0] + RECOVERY_LIMIT_S > t_end for r in recs if r[1] is None)
        f["camera_back_s"] = max((r[0] for r in recs), default=None) if f["cams"] else None
        f["recovery_s"] = max((r[1] for r in done), default=None) if f["cams"] else None   # pipeline's part
        f["end_to_end_s"] = max((r[0] + r[1] for r in done), default=None) if f["cams"] else None
        f["frames_lost"] = round(sum(r[2] for r in done)) if done else None
        f["fault_until"] = {c: f["end"] + r[0] + (r[1] if r[1] is not None else 600) for c, r in zip(f["cams"], recs)}
        if f["cams"] and not f["cut_off"]:
            rec_all.append(f["recovery_s"] if f["recovered"] else float("inf"))

    # ---- availability outside fault windows (+60 s settle after recovery), after warm-up
    good = total = 0
    for ci, cam in enumerate(cams):
        for m in range(n_min):
            ms, me = t0 + m * 60, t0 + (m + 1) * 60
            if ms < t0 + WARMUP_S or me > t_end:
                continue
            if any(cam in f["cams"] and ms < f["fault_until"][cam] + 60 and me > f["start"] - 10 for f in faults):
                continue
            total += 1
            good += fps_min[ci, m] >= GOOD_FRACTION * target
    avail = 100.0 * good / total if total else float("nan")

    # ---- memory growth per process incarnation
    rss = defaultdict(list)       # (name, pid) -> [(t, mb)]
    gpu_mem = [(s["t"], s["gpu_mem_mb"]) for s in samples if s.get("gpu_mem_mb") is not None]
    for s in samples:
        for name, p in s["procs"].items():
            rss[(name, p["pid"])].append((s["t"], p["rss_mb"]))
    slopes = []
    for (name, pid), pts in rss.items():
        # skip the first 15 min (model/engine loading, first connections) whenever there is enough left to fit
        pts = [(t, v) for t, v in pts if t >= pts[0][0] + 900] if pts[-1][0] - pts[0][0] > 1800 else pts
        life_h = (pts[-1][0] - pts[0][0]) / 3600 if len(pts) > 1 else 0
        if len(pts) >= 10:
            k = np.polyfit([t for t, _ in pts], [v for _, v in pts], 1)[0] * 3600
            slopes.append((name, pid, life_h, k, pts[-1][1]))

    # ---- 15-minute buckets complete?
    buckets_ok = buckets = 0
    db = run_dir / "counts.db"
    if db.exists():
        con = sqlite3.connect(db)
        rows = con.execute("SELECT (ts/900)*900 AS b, COUNT(DISTINCT cam) FROM counts GROUP BY b").fetchall()
        for b, n in rows:
            if b >= t0 + WARMUP_S - 900 and b + 900 <= t_end and b >= t0:
                buckets += 1
                buckets_ok += n >= n_cams

    # ---- verdicts
    sup_starts = sum(e["type"] == "supervisor_started" for e in events)
    sup_died = any(e["type"] == "supervisor_died" for e in events) or any(not s["supervisor_alive"] for s in samples)
    p95 = float(np.percentile(rec_all, 95)) if rec_all else None
    long_lived = [s for s in slopes if s[2] >= 1.0 or s[0] == "supervisor"]
    worst_leak = max((s[3] for s in long_lived), default=None)
    hours = (t_end - t0) / 3600
    def b(x):          # numpy comparisons return numpy.bool_, which is never `is False`: that hid a failure once
        return None if x is None else bool(x)

    crit = [
        ("Supervisor never restarted", sup_starts == 1 and not sup_died, f"{sup_starts} start(s), died: {sup_died}"),
        (f"Every fault recovered: pipeline back ≤ {RECOVERY_LIMIT_S} s (p95) after the camera was",
         (p95 is not None and p95 <= RECOVERY_LIMIT_S) if rec_all else None,
         f"{sum(f['recovered'] for f in faults if f['cams'])}/{len(rec_all)} recovered, p95 "
         + (f"{p95:.0f} s" if p95 is not None and p95 != float('inf') else "∞")
         + (f" ({n_cut} cut off by the end of the run, not judged)" if (n_cut := sum(bool(f["cut_off"]) for f in faults)) else "")),
        (f"≥ {AVAIL_TARGET:g}% camera-minutes at ≥ {GOOD_FRACTION:.0%} of target outside faults",
         avail >= AVAIL_TARGET if total else None, f"{avail:.2f}% of {total} camera-minutes"),
        (f"Memory growth < {LEAK_LIMIT:g} MB/h (processes alive ≥ 1 h)",
         (worst_leak < LEAK_LIMIT) if worst_leak is not None and hours >= 1 else None,
         f"worst {worst_leak:+.1f} MB/h" if worst_leak is not None else "run too short to judge"),
        ("Every 15-min bucket has every camera", (buckets_ok == buckets) if buckets else None,
         f"{buckets_ok}/{buckets} buckets complete"),
    ]

    # ---- charts
    out = ROOT / "results" / f"soak-{meta['label']}"     # by label, so re-running on a downloaded copy works
    out.mkdir(parents=True, exist_ok=True)
    fig, ax = plt.subplots(figsize=(14, 6.5))
    im = ax.imshow(np.clip(fps_min / target, 0, 1.1), aspect="auto", cmap="RdYlGn", vmin=0, vmax=1.0,
                   interpolation="nearest", extent=(0, n_min, n_cams + 0.5, 0.5))
    for f in faults:
        x0, x1 = (f["start"] - t0) / 60, (f["end"] - t0) / 60
        if len(f["cams"]) == n_cams:
            ax.axvspan(x0, max(x1, x0 + 0.3), color="black", alpha=0.25)
        for c in f["cams"] if len(f["cams"]) < n_cams else []:
            ax.plot([x0, max(x1, x0 + 0.3)], [c, c], color="blue", lw=3)
    ax.set(xlabel=f"minutes since start ({fmt_t(t0)})", ylabel="camera",
           title=f"Analysed fps / target ({target} fps) per camera per minute. Blue = fault on that camera, "
                 f"grey = fault on all cameras")
    fig.colorbar(im, ax=ax, label="fraction of target", shrink=0.8)
    fig.tight_layout()
    fig.savefig(out / "heatmap.png", dpi=110)
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(14, 4.5))
    by_name = defaultdict(list)
    for (name, _), pts in rss.items():
        by_name[name] += pts
    for name, pts in sorted(by_name.items()):
        pts.sort()
        ax.plot([(t - t0) / 3600 for t, _ in pts], [v for _, v in pts], ".", ms=2, label=name)
    if gpu_mem:
        ax2 = ax.twinx()
        ax2.plot([(t - t0) / 3600 for t, _ in gpu_mem], [v for _, v in gpu_mem], color="black", lw=1, label="GPU memory")
        ax2.set_ylabel("GPU memory MB")
    ax.set(xlabel="hours", ylabel="RSS MB", title="Memory per process (a drop = that worker was restarted)")
    ax.legend(fontsize=7, ncol=4, loc="upper left")
    fig.tight_layout()
    fig.savefig(out / "memory.png", dpi=110)
    plt.close(fig)

    # ---- report
    restarts = defaultdict(int)
    for e in events:
        if e["type"] == "worker_died":
            restarts[e["reason"]] += 1
    crit = [(name, b(ok), detail) for name, ok, detail in crit]
    verdict = all(ok is not False for _, ok, _ in crit)
    lines = [f"# Soak: {meta['label']}", "",
             f"**{'PASS' if verdict else 'FAIL'}**: {hours:.2f} h, {n_cams} cameras, config `{meta['config']}` "
             f"({meta['stream']} stream, target {target} fps), {len([f for f in faults if f['cams']])} chaos faults, "
             f"started {time.strftime('%F %T', time.localtime(t0))}.", "",
             "| criterion | result | detail |", "|---|---|---|"]
    for name, ok, detail in crit:
        lines.append(f"| {name} | {'✅ pass' if ok else ('❌ FAIL' if ok is False else '— n/a')} | {detail} |")
    lines += ["", "![per-camera fps](heatmap.png)", "", "![memory](memory.png)", "",
              f"Worker restarts by reason: {dict(restarts) or 'none'}", "",
              "## Faults and recovery", "",
              "| time | fault | cameras | camera back at NVR (after fault end) | pipeline analysing (after camera back) "
              "| end to end | frames lost |", "|---|---|---:|---:|---:|---:|---:|"]
    for f in faults:
        if not f["cams"]:
            rec = back = e2e = "—"
        else:
            back = f"{f['camera_back_s']:.0f} s"
            rec = (f"{f['recovery_s']:.0f} s" if f["recovered"]
                   else "run ended first" if f["cut_off"] else "**not recovered**")
            e2e = f"{f['end_to_end_s']:.0f} s" if f["recovered"] else "—"
        lines.append(f"| {fmt_t(f['start'])} | {f['text']} | {len(f['cams'])} | {back} | {rec} | {e2e} | "
                     f"{f['frames_lost'] if f['frames_lost'] is not None else '—'} |")
    env_of = {e["pid"]: " ".join(f"{k}={v}" for k, v in sorted(e.get("env", {}).items()))
              for e in events if e["type"] == "worker_started"}
    lines += ["", "## Memory growth (linear fit, MB per hour)", "",
              "| process | pid | extra env | lived (h) | MB/h | first RSS MB | last RSS MB |",
              "|---|---:|---|---:|---:|---:|---:|"]
    first_rss = {key: pts[0][1] for key, pts in rss.items()}
    for name, pid, life, k, last in sorted(slopes):
        lines.append(f"| {name} | {pid} | {env_of.get(pid) or '—'} | {life:.2f} | {k:+.1f} | "
                     f"{first_rss.get((name, pid), 0):.0f} | {last:.0f} |")
    arms = defaultdict(list)          # A/B runs (--worker-env): average slope per setting, workers only
    for name, pid, life, k, last in slopes:
        if name.startswith("worker"):
            arms[env_of.get(pid) or "default"].append(k)
    if len(arms) > 1:
        lines += ["", "A/B by worker environment (mean MB/h over workers): "
                  + "; ".join(f"`{arm}` {np.mean(v):+.1f} (n={len(v)})" for arm, v in sorted(arms.items()))]
    lines += memory_breakdown(run_dir, events)
    if gpu_mem:
        lines.append(f"\nGPU memory: start {gpu_mem[0][1]:.0f} MB, end {gpu_mem[-1][1]:.0f} MB.")
    swap = [s["swap_used_mb"] for s in samples]
    if swap:
        lines.append(f"Swap used: min {min(swap)} MB, max {max(swap)} MB (memory pressure on the host skews results).")
    lines += ["", "Camera back = when the NVR had the camera's stream again (2 s resolution), i.e. the rig's part. "
              "Pipeline analysing = from then until the camera is analysed at ≥ 50% of target (5 s resolution): the "
              "part the pipeline owns, and the one the criterion judges. "
              f"Recovery measured to ≥ 50% of target. "
              f"Frames lost = target × (fault + recovery time) − frames actually analysed. First {WARMUP_S} s excluded."]
    (out / "SOAK.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines[:4 + len(crit) + 4]))
    print(f"\nwrote {out}/SOAK.md, heatmap.png, memory.png")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
