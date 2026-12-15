#!/usr/bin/env python3
"""Network and cost model for one building: 30 cameras, one GPU box, a 100 Mbit/s uplink.

  python scripts/cost_model.py                 -> results/cost/COST.md + results/cost/monthly_cost.png
  python scripts/cost_model.py --inr 85 --kwh-inr 11 --box-usd 6000   (change any assumption)

Every input below is tagged:
  measured    from this project's own runs (rig probes, soak runs, Modal billing)
  sourced     a published price/spec (URL next to it); check before quoting money to a customer
  assumption  a reasonable guess, shown so it can be challenged; the sheet prints the sensitivity
"""
from __future__ import annotations

import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

INPUTS = {
    # --- the building (JD + rig)
    "cams": (30, "JD", "cameras at the first site"),
    "uplink_mbps": (100, "JD", "building uplink"),
    "jd_video_mbps": ((60, 120), "JD", "what the 30 cameras send, Mbit/s"),
    "jd_video_gb_day": (650, "JD", "video per day"),
    "main_mbps_cam": (4.0, "measured", "rig main stream, 1080p: 30 cams probed at 118.9-120.7 Mbit/s"),
    "sub_mbps_cam": (0.5, "measured", "rig sub stream, 360p: 30 cams probed at 13.9-15.3 Mbit/s"),
    # --- what the pipeline emits
    "row_bytes": (102, "measured", "one camera's per-minute counts row as compact JSON (soak runs)"),
    "report_bytes": (120, "measured", "one camera's 15-minute report entry as compact JSON"),
    "alerts_day": (100, "assumption", "safety/queue alerts per day across the site"),
    "alert_clip_s": (10, "assumption", "seconds of blurred 720p clip attached to an alert"),
    "alert_clip_mbps": (1.5, "assumption", "bitrate of that clip"),
    "metric_series": (420, "counted", "live metric series: ~12 per camera + per-worker/supervisor (pipeline/metrics.py)"),
    "metric_bytes_sample": (20, "assumption", "bytes per sample if metrics were shipped off-site (remote write, generous)"),
    "metric_interval_s": (15, "assumption", "how often shipped metrics are sampled"),
    # --- compute (measured on the L4, WHAT_BROKE Part 3b, test G)
    "l4_cams_25fps": (30, "measured", "cameras analysed at the full 25 fps on one L4 (GPU 73%, 7.9 CPU cores)"),
    "l4_gpu_busy_pct": (73, "measured", "GPU busy at 30 cams x 25 fps"),
    "cloud_usd_h": (1.5, "measured", "Modal L4 + 16 CPU + 32 GB container, from today's billing report"),
    "cloud_gpu_only_usd_h": (0.80, "sourced", "L4 on-demand, https://modal.com/pricing"),
    # --- on-site box
    "l4_card_usd": (2500, "sourced", "L4 card, ~$2,000-3,400 in 2026: https://jarvislabs.ai/blog/l4-gpu-price , "
                                       "https://gpupoet.com/gpu/learn/price/december-2026/nvidia-l4"),
    "host_usd": (2500, "assumption", "server around it: 16-core CPU, 64 GB RAM, SSD, chassis, PSU"),
    "l4_tdp_w": (72, "sourced", "https://www.nvidia.com/en-us/data-center/l4/"),
    "box_w": (300, "assumption", "whole box at load (L4 72 W + host)"),
    "kwh_inr": (9.0, "assumption", "commercial electricity, Bangalore; BESCOM 2026 slab not verified (range 7-11)"),
    "inr_per_usd": (88.0, "assumption", "exchange rate"),
    "amortise_months": (36, "assumption", "hardware life"),
    # --- cloud storage / transfer (only for the 'send video to the cloud' options)
    "s3_usd_gb_month": (0.025, "sourced", "S3 Standard, Mumbai, first 50 TB (third-party table; check aws.amazon.com/s3/pricing)"),
    "archive_days": (30, "assumption", "days of video kept if it were archived in the cloud"),
}


def v(k):
    return INPUTS[k][0]


def money(usd, inr_rate):
    return f"${usd:,.0f} (₹{usd * inr_rate:,.0f})"


def build(over: dict) -> str:
    for k, val in over.items():
        if val is not None:
            INPUTS[k] = (val, "override", INPUTS[k][2])
    inr = v("inr_per_usd")
    cams, up = v("cams"), v("uplink_mbps")
    day_s, month_h = 86400, 730

    # ---------- network: what each option puts on the uplink
    jd_lo, jd_hi = v("jd_video_mbps")
    jd_avg = v("jd_video_gb_day") * 8e3 / day_s                    # GB/day -> Mbit/s
    main_total, sub_total = cams * v("main_mbps_cam"), cams * v("sub_mbps_cam")
    rows_day = cams * 1440 * v("row_bytes")
    reports_day = cams * 96 * v("report_bytes")
    alerts_day = v("alerts_day") * v("alert_clip_s") * v("alert_clip_mbps") * 1e6 / 8
    metrics_day = v("metric_series") * (day_s / v("metric_interval_s")) * v("metric_bytes_sample")
    meta_day = rows_day + reports_day + alerts_day + metrics_day
    meta_mbps = meta_day * 8 / day_s / 1e6

    # ---------- money, per month
    box_capex = v("l4_card_usd") + v("host_usd")
    box_amort = box_capex / v("amortise_months")
    power_usd = v("box_w") / 1000 * month_h * v("kwh_inr") / inr
    onsite = box_amort + power_usd
    cloud_gpu = month_h * v("cloud_usd_h")
    archive = v("jd_video_gb_day") * v("archive_days") * v("s3_usd_gb_month")
    cloud_all = cloud_gpu + archive
    payback = box_capex / max(1e-9, cloud_gpu - power_usd)

    L = ["# Network and cost: 30 cameras, one GPU box, a 100 Mbit/s uplink", "",
         "Generated by `scripts/cost_model.py`. Inputs are tagged **measured** (this project's runs), **sourced** (link) "
         "or **assumption**. Change any of them with command-line flags and re-run.", "",
         "## 1. What would go over the uplink", "",
         "| option | Mbit/s on the 100 Mbit/s uplink | share of uplink | per day |", "|---|---:|---:|---:|",
         f"| Stream all video to the cloud (JD's figures) | {jd_lo}–{jd_hi} (avg {jd_avg:.0f}) | "
         f"{100 * jd_lo / up:.0f}–{100 * jd_hi / up:.0f}% | {v('jd_video_gb_day')} GB |",
         f"| …our rig's 1080p main streams | {main_total:.0f} | {100 * main_total / up:.0f}% | {main_total * day_s / 8e3:,.0f} GB |",
         f"| Stream only the 360p sub streams | {sub_total:.0f} | {100 * sub_total / up:.0f}% | {sub_total * day_s / 8e3:,.0f} GB |",
         f"| **Analyse on site, send results only** | **{meta_mbps:.3f}** | **{100 * meta_mbps / up:.2f}%** | "
         f"**{meta_day / 1e6:,.0f} MB** |", "",
         "What \"results only\" is made of, per day:", "",
         f"- per-minute counts, every camera: {rows_day / 1e6:.1f} MB ({v('row_bytes')} B × {cams} cams × 1,440 min)",
         f"- 15-minute reports: {reports_day / 1e6:.2f} MB",
         f"- alerts with a {v('alert_clip_s')} s blurred clip: {alerts_day / 1e6:.0f} MB ({v('alerts_day')} alerts, assumed)",
         f"- health metrics, if shipped at all: {metrics_day / 1e6:.0f} MB ({v('metric_series')} series every {v('metric_interval_s')} s)", "",
         f"**Streaming video up is not an option:** at the JD's peak (120 Mbit/s) it needs more than the whole uplink, and "
         f"even the {jd_avg:.0f} Mbit/s average takes {100 * jd_avg / up:.0f}% of it, all day, for one building. "
         f"Results-only uses about {100 * meta_mbps / up:.2f}%, so the link is free for everything else, and if it drops "
         "nothing on site stops (counts are kept in SQLite and sent when it's back).", "",
         "## 2. Can one box do it? (measured)", "",
         f"- One NVIDIA L4 analysed **{v('l4_cams_25fps')} cameras at the full 25 fps** (every frame, 1080p main stream, NVDEC + "
         f"TensorRT FP16, 6 worker processes) with the GPU **{v('l4_gpu_busy_pct')}% busy** and 7.9 CPU cores used "
         "(`results/gpu-L4/`). Counting doesn't need 25 fps: at 5 fps the same box has several times the headroom.",
         f"- The LAN from the NVR to the box carries {main_total:.0f} Mbit/s (main streams) or {sub_total:.0f} Mbit/s (sub): "
         "easy on gigabit.",
         f"- Power: the L4 is a {v('l4_tdp_w')} W card; the whole box is assumed at {v('box_w')} W.", "",
         "## 3. Money, per month", "",
         "| option | per month | notes |", "|---|---:|---|",
         f"| **On-site L4 box** | **{money(onsite, inr)}** | hardware {money(box_capex, inr)} over {v('amortise_months')} months "
         f"= {money(box_amort, inr)}/month, power {money(power_usd, inr)}/month |",
         f"| Cloud GPU running 24/7 | {money(cloud_gpu, inr)} | {month_h} h × ${v('cloud_usd_h')}/h (measured on Modal); "
         "needs the video uploaded, which the uplink can't carry |",
         f"| Cloud GPU + {v('archive_days')}-day video archive | {money(cloud_all, inr)} | + {v('jd_video_gb_day') * v('archive_days') / 1e3:.1f} TB "
         f"in S3 at ${v('s3_usd_gb_month')}/GB-month |", "",
         f"Per camera: on-site ≈ **{money(onsite / cams, inr)}/month**; cloud GPU ≈ {money(cloud_gpu / cams, inr)}/month. "
         f"The box pays for itself in about **{payback:.1f} months** against the cloud GPU alone.", "",
         "Sensitivity (on-site monthly cost):", "",
         "| change | on-site per month |", "|---|---:|"]
    for label, card, host, kwh in [("as above", v("l4_card_usd"), v("host_usd"), v("kwh_inr")),
                                   ("card at $3,400, host $3,500", 3400, 3500, v("kwh_inr")),
                                   ("electricity ₹11/kWh", v("l4_card_usd"), v("host_usd"), 11.0),
                                   ("electricity ₹7/kWh", v("l4_card_usd"), v("host_usd"), 7.0)]:
        cost = (card + host) / v("amortise_months") + v("box_w") / 1000 * month_h * kwh / inr
        L.append(f"| {label} | {money(cost, inr)} |")
    L += ["", "## 4. What runs live, what waits, what never leaves (the decision this sheet supports)", "",
          "| where | what | why (numbers above) |", "|---|---|---|",
          "| **Live, on site** | decode (NVDEC) → detect (TensorRT) → track → line/zone counts and alerts, all 30 cameras | "
          f"one L4 does 30 × 25 fps at {v('l4_gpu_busy_pct')}% GPU; video never has to move |",
          "| **Waits, on site (batched)** | cross-camera de-duplication after the gap window; 15-min rollups; "
          "a nightly accuracy audit re-running samples at model size 1280 (it found 2× the people in a dense view) on the "
          "idle night-time GPU; model updates | none of it changes a live count in the next minute; night-time GPU is free |",
          f"| **Leaves the building** | per-minute counts, 15-min reports, alerts with blurred clips, health metrics | "
          f"~{meta_day / 1e6:,.0f} MB/day ≈ {100 * meta_mbps / up:.2f}% of the uplink; store-and-forward if the link drops |",
          f"| **Never leaves** | raw video (stays on the NVR, ~{v('jd_video_gb_day')} GB/day), person crops, ReID embeddings | "
          "doesn't fit the uplink, costs more to store than the box, and is personal data (DPDP: minimise) |",
          "", "## Inputs", "", "| input | value | type | what it is |", "|---|---|---|---|"]
    for k, (val, kind, desc) in INPUTS.items():
        L.append(f"| `{k}` | {val} | {kind} | {desc} |")
    L += ["", "Not built yet: the uploader that sends results and buffers them while the link is down "
          "(the counts are already kept on site in SQLite)."]

    out = ROOT / "results" / "cost"
    out.mkdir(parents=True, exist_ok=True)
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        fig, ax = plt.subplots(1, 2, figsize=(12, 4))
        ax[0].barh(["video to cloud (JD peak)", "video to cloud (JD avg)", "sub streams to cloud", "results only (on-site)"],
                   [jd_hi, jd_avg, sub_total, meta_mbps], color=["#c0392b", "#e67e22", "#f1c40f", "#27ae60"])
        ax[0].axvline(up, color="black", ls="--")
        ax[0].text(up, 3.3, " uplink", va="center")
        ax[0].set(xlabel="Mbit/s", title="Uplink needed")
        ax[1].bar(["on-site L4 box", "cloud GPU 24/7", "cloud GPU + archive"], [onsite, cloud_gpu, cloud_all],
                  color=["#27ae60", "#e67e22", "#c0392b"])
        ax[1].set(ylabel="USD per month", title="Monthly cost")
        fig.tight_layout()
        fig.savefig(out / "monthly_cost.png", dpi=110)
        L.insert(4, "![uplink and cost](monthly_cost.png)\n")
    except Exception as e:  # noqa: BLE001
        print("chart skipped:", e)
    (out / "COST.md").write_text("\n".join(L) + "\n")
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--inr", dest="inr_per_usd", type=float)
    ap.add_argument("--kwh-inr", dest="kwh_inr", type=float)
    ap.add_argument("--card-usd", dest="l4_card_usd", type=float)
    ap.add_argument("--host-usd", dest="host_usd", type=float)
    ap.add_argument("--box-w", dest="box_w", type=float)
    ap.add_argument("--alerts-day", dest="alerts_day", type=float)
    ap.add_argument("--cloud-usd-h", dest="cloud_usd_h", type=float)
    a = vars(ap.parse_args())
    text = build(a)
    print(text.split("## 3.")[0][-1400:])
    print("wrote results/cost/COST.md and monthly_cost.png")


if __name__ == "__main__":
    main()
