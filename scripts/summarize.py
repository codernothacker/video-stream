#!/usr/bin/env python3
"""Summary table + chart for every load test in a results folder.

  .venv/bin/python scripts/summarize.py results            # Mac runs
  .venv/bin/python scripts/summarize.py results/gpu-L4     # Modal L4 runs
Writes <dir>/SUMMARY.md and <dir>/summary.png.
"""
import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402


def describe(meta: dict) -> str:
    parts = [{"naive": "process per camera", "batched": "one process, batched",
              "sharded": f"{meta.get('workers')} batched worker processes"}[meta["mode"]]]
    parts.append("every frame" if not meta.get("detect_fps") else f"{meta['detect_fps']:g} fps")
    parts.append(f"{meta['stream']} stream")
    if meta.get("resize"):
        parts.append(f"resized {meta['resize']}")
    parts.append(f"{meta['hwaccel']} decode" if meta.get("hwaccel") else "CPU decode")
    if (meta.get("weights") or "").endswith(".engine"):
        parts.append("TensorRT FP16")
    return ", ".join(parts)


def main(folder: str):
    d = Path(folder)
    runs = sorted(d.glob("*.json"), key=lambda p: p.name)
    runs = [json.loads(p.read_text()) | {"_key": p.stem} for p in runs if p.stem[0].isalpha() and p.stem[1] == "-"]
    if not runs:
        sys.exit(f"no load-test JSON in {d}")
    machine = runs[0].get("machine", "")
    fig, ax = plt.subplots(1, 2, figsize=(13, 6.2))
    note = sys.argv[2] if len(sys.argv) > 2 else ""
    lines = ["# Load-test summary", "", f"Machine: {machine}. {note} 10 s warm-up excluded from every step.", "",
             "![summary](summary.png)", "",
             "| test | design | target fps/cam | most cameras that keep up | first failing step |",
             "|---|---|---:|---:|---|"]
    for r in runs:
        st, meta = r["steps"], r["meta"]
        tag = r["_key"].split("-")[0]
        name = f"{tag}  {describe(meta)}"
        n = [s["n"] for s in st]
        ax[0].plot(n, [100 * s["fps_min"] / s["target_fps"] for s in st], "o-", label=name)
        ax[1].plot(n, [s["total_analysed_fps"] for s in st], "o-", label=name)
        ok = [s["n"] for s in st if s["keeps_up"]]
        bad = next((s for s in st if not s["keeps_up"]), None)
        fb = (f"{bad['n']} cams: {bad['fps_min']:.1f} fps/cam, lost {bad['lost_pct_max']:.0f}%, "
              f"CPU {bad['cpu_cores']:.1f} cores, GPU {bad['gpu_pct'] or 0:.0f}%" if bad else f"none up to {max(n)}")
        lines.append(f"| {tag} | {describe(meta)} | {st[0]['target_fps']:g} | **{max(ok) if ok else 0}** | {fb} |")
    ax[0].axhline(90, color="grey", ls=":", lw=1)
    ax[0].set(xlabel="cameras", ylabel="slowest camera, % of target rate", title="Does every camera keep up?", ylim=(0, 110))
    ax[1].set(xlabel="cameras", ylabel="frames analysed per second (all cameras)", title="Total useful work")
    handles, labels = ax[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="lower center", ncol=2, fontsize=7.5, frameon=False)
    fig.suptitle(machine)
    fig.tight_layout(rect=(0, 0.17, 1, 1))
    fig.savefig(d / "summary.png", dpi=110)
    lines += ["", "Per-test tables: " + ", ".join(f"[{r['_key']}]({r['_key']}.md)" for r in runs)]
    (d / "SUMMARY.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines[6:-2]))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "results")
