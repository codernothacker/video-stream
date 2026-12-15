#!/usr/bin/env python3
"""Generates ops/grafana/dashboards/frame-funnel.json. Edit this file, not the JSON.

  python3 ops/grafana/make_dashboard.py

Layout (24-column grid):
  Fleet         stats: cameras at target, cameras silent, analysed fps, lost upstream, reconnects, restarts, workers, GPU
  Funnel table  one row per camera: decoded -> lost upstream -> dropped stale -> analysed, % of target, last-frame age, lag
  Over time     last-frame age per camera (outages = spikes), analysed fps per camera, where frames are lost,
                NVR side (MediaMTX Mbit/s per channel), worker memory + restarts, detector ms by stage, GPU
Chaos events and worker restarts appear as annotations (chaos posts them to Grafana's API).
"""
import json
from pathlib import Path

DS = {"type": "prometheus", "uid": "prom"}
panels = []
_id = 0


def q(expr, legend="", ref="A", instant=False):
    t = {"datasource": DS, "expr": expr, "legendFormat": legend, "refId": ref}
    if instant:
        t.update({"instant": True, "range": False, "format": "table"})
    return t


def add(kind, title, x, y, w, h, targets, unit=None, desc="", **extra):
    global _id
    _id += 1
    p = {"id": _id, "type": kind, "title": title, "description": desc, "datasource": DS,
         "gridPos": {"x": x, "y": y, "w": w, "h": h}, "targets": targets,
         "fieldConfig": {"defaults": {}, "overrides": []}, "options": {}}
    if unit:
        p["fieldConfig"]["defaults"]["unit"] = unit
    for k, v in extra.items():
        if k == "defaults":
            p["fieldConfig"]["defaults"].update(v)
        elif k == "overrides":
            p["fieldConfig"]["overrides"] = v
        else:
            p[k] = v
    panels.append(p)
    return p


def row(title, y):
    global _id
    _id += 1
    panels.append({"id": _id, "type": "row", "title": title, "collapsed": False,
                   "gridPos": {"x": 0, "y": y, "w": 24, "h": 1}, "panels": []})


def thresholds(*steps):
    return {"mode": "absolute", "steps": [{"color": c, "value": v} for v, c in steps]}


STAT_OPTS = {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
             "colorMode": "background", "graphMode": "area", "textMode": "value"}
ANALYSED = 'sum by (cam) (rate(vs_frames_analysed_total[1m]))'

# ---------------------------------------------------------------- fleet
row("Fleet", 0)
stats = [
    ("Cameras at target", f'count(({ANALYSED}) >= 0.9 * $target) or vector(0)', None,
     thresholds((None, "red"), (1, "green")), "Cameras analysing at least 90% of the target fps over the last minute"),
    ("Cameras silent > 10 s", 'count(max by (cam) (vs_last_frame_age_seconds) > 10) or vector(0)', None,
     thresholds((None, "green"), (1, "red")), "No frame from the camera for more than 10 seconds"),
    ("Analysed fps (all)", f'sum({ANALYSED})', "short", thresholds((None, "blue")), "Frames through detection + tracking per second"),
    ("Lost upstream /s", 'sum(rate(vs_frames_lost_upstream_total[1m])) or vector(0)', "short",
     thresholds((None, "green"), (0.5, "orange"), (5, "red")), "Frames the NVR or network never delivered"),
    ("Reconnects (1 h)", 'sum(increase(vs_reconnects_total[1h])) or vector(0)', "short",
     thresholds((None, "green"), (1, "orange")), "RTSP reconnects in the last hour"),
    ("Worker restarts (1 h)", 'sum(increase(vs_worker_restarts_total[1h])) or vector(0)', "short",
     thresholds((None, "green"), (1, "orange"), (5, "red")), "Supervisor restarts in the last hour (dead, hung or memory)"),
    ("Workers up", 'sum(vs_worker_up)', "short", thresholds((None, "blue")), "Worker processes running"),
    ("GPU busy", 'vs_gpu_busy_pct', "percent", thresholds((None, "blue"), (90, "orange")), "From nvidia-smi or ioreg"),
]
for i, (title, expr, unit, th, desc) in enumerate(stats):
    add("stat", title, i * 3, 1, 3, 4, [q(expr)], unit, desc, options=STAT_OPTS, defaults={"thresholds": th})

# ---------------------------------------------------------------- funnel table
row("Frame funnel, per camera (last minute)", 5)
cols = [
    ("A", 'sum by (cam) (rate(vs_frames_decoded_total[1m]))', "decoded/s"),
    ("B", 'sum by (cam) (rate(vs_frames_lost_upstream_total[1m]))', "lost upstream/s"),
    ("C", 'sum by (cam) (rate(vs_frames_dropped_stale_total[1m]))', "dropped stale/s"),
    ("D", ANALYSED, "analysed/s"),
    ("E", f'100 * ({ANALYSED}) / $target', "% of target"),
    ("F", 'max by (cam) (vs_last_frame_age_seconds)', "last frame (s ago)"),
    ("G", 'max by (cam) (vs_lag_seconds)', "lag (s)"),
    ("H", 'sum by (cam) (increase(vs_reconnects_total[1h]))', "reconnects 1 h"),
]
rename = {f"Value #{r}": name for r, _, name in cols}
overrides = [
    {"matcher": {"id": "byName", "options": "% of target"},
     "properties": [{"id": "custom.cellOptions", "value": {"type": "color-background"}},
                    {"id": "thresholds", "value": thresholds((None, "red"), (90, "green"))}, {"id": "unit", "value": "percent"}]},
    {"matcher": {"id": "byName", "options": "last frame (s ago)"},
     "properties": [{"id": "custom.cellOptions", "value": {"type": "color-background"}},
                    {"id": "thresholds", "value": thresholds((None, "green"), (2, "orange"), (10, "red"))}]},
    {"matcher": {"id": "byName", "options": "lost upstream/s"},
     "properties": [{"id": "custom.cellOptions", "value": {"type": "color-text"}},
                    {"id": "thresholds", "value": thresholds((None, "green"), (0.1, "red"))}]},
    {"matcher": {"id": "byName", "options": "cam"}, "properties": [{"id": "custom.width", "value": 70},
                                                                  {"id": "decimals", "value": 0}]},
]
add("table", "Where each camera's frames go", 0, 6, 24, 11, [q(e, ref=r, instant=True) for r, e, _ in cols],
    desc="decoded = frames we got; lost upstream = never delivered (NVR/network); dropped stale = overwritten while the "
         "detector was busy; analysed = detected + tracked. Red '% of target' = that camera is falling behind.",
    transformations=[{"id": "merge", "options": {}},
                     {"id": "organize", "options": {"excludeByName": {"Time": True}, "renameByName": rename}},
                     {"id": "convertFieldType", "options": {"conversions": [{"targetField": "cam", "destinationType": "number"}]}},
                     {"id": "sortBy", "options": {"sort": [{"field": "cam"}]}}],   # numeric sort: 1, 2, ... not 1, 10, 11
    defaults={"decimals": 1, "custom": {"align": "center"}}, overrides=overrides,
    options={"showHeader": True, "cellHeight": "sm"})

# ---------------------------------------------------------------- over time
row("Over time", 17)
add("timeseries", "Last-frame age per camera (spikes = outages)", 0, 18, 12, 8,
    [q('max by (cam) (vs_last_frame_age_seconds)', "cam {{cam}}")], "s",
    defaults={"custom": {"lineWidth": 1, "fillOpacity": 0}, "thresholds": thresholds((None, "green"), (10, "red"))},
    options={"legend": {"showLegend": False}, "tooltip": {"mode": "multi", "sort": "desc"}})
add("timeseries", "Analysed fps per camera", 12, 18, 12, 8,
    [q('sum by (cam) (rate(vs_frames_analysed_total[30s]))', "cam {{cam}}")], "short",
    defaults={"custom": {"lineWidth": 1}}, options={"legend": {"showLegend": False}, "tooltip": {"mode": "multi", "sort": "asc"}})
add("timeseries", "Where frames are lost (all cameras, per second)", 0, 26, 12, 8,
    [q('sum(rate(vs_frames_lost_upstream_total[30s]))', "lost upstream (NVR / network)", "A"),
     q('sum(rate(vs_frames_dropped_stale_total[30s]))', "dropped stale (detector busy)", "B"),
     q('sum(rate(vs_frames_sampled_total[30s])) - sum(rate(vs_frames_analysed_total[30s]))', "picked but not analysed", "C")],
    "short", defaults={"custom": {"lineWidth": 2, "fillOpacity": 15}})
add("timeseries", "NVR side: Mbit/s received per channel (MediaMTX)", 12, 26, 12, 8,
    [q('rate(paths_bytes_received[1m]) * 8 / 1e6', "{{name}}")], "Mbits",
    defaults={"custom": {"lineWidth": 1}}, options={"legend": {"showLegend": False}, "tooltip": {"mode": "multi", "sort": "desc"}})
add("timeseries", "Worker memory (MB) and restarts", 0, 34, 12, 8,
    [q('vs_worker_rss_mb', "{{worker}} RSS", "A"), q('increase(vs_worker_restarts_total[5m]) > 0', "{{worker}} restart ({{reason}})", "B")],
    "decmbytes", overrides=[{"matcher": {"id": "byFrameRefID", "options": "B"},
                             "properties": [{"id": "custom.drawStyle", "value": "bars"}, {"id": "unit", "value": "short"},
                                            {"id": "custom.axisPlacement", "value": "right"}]}])
add("timeseries", "Detector ms per image, by stage", 12, 34, 12, 8,
    [q('avg by (stage) (vs_detector_ms_per_image)', "{{stage}}")], "ms", defaults={"custom": {"lineWidth": 2}})
add("timeseries", "GPU", 0, 42, 24, 7,
    [q('vs_gpu_busy_pct', "GPU busy %", "A"), q('vs_gpu_mem_used_mb', "GPU memory MB", "B")], "percent",
    overrides=[{"matcher": {"id": "byFrameRefID", "options": "B"},
                "properties": [{"id": "unit", "value": "decmbytes"}, {"id": "custom.axisPlacement", "value": "right"}]}])

# ---------------------------------------------------------------- cross-camera (M7), when --floor-calib is on
row("People, counted once across cameras (M7)", 49)
add("timeseries", "Unique visitors per minute vs the per-camera sum", 0, 50, 12, 8,
    [q('vs_unique_visitors_last_minute', "unique visitors (de-duplicated)", "A"),
     q('vs_camera_tracks_last_minute', "sum of per-camera tracks (what each camera alone reports)", "B")], "short",
    desc="Written for each minute once it is final: after the matcher's watermark (lateness + track end + transit "
         "window). The gap between the lines is people seen by more than one camera.",
    defaults={"custom": {"lineWidth": 2, "drawStyle": "line", "lineInterpolation": "stepAfter"}})
add("timeseries", "Matcher: joins per minute and lag", 12, 50, 12, 8,
    [q('sum by (kind) (increase(vs_crosscam_merges_total[1m]))', "joins: {{kind}}", "A"),
     q('vs_matcher_lag_seconds', "lag (s): wall clock - last matched step", "B"),
     q('rate(vs_matcher_late_points_total[1m])', "late points/s (arrived after their step)", "C")], "short",
    overrides=[{"matcher": {"id": "byFrameRefID", "options": "B"},
                "properties": [{"id": "unit", "value": "s"}, {"id": "custom.axisPlacement", "value": "right"}]}])

dashboard = {
    "uid": "frame-funnel", "title": "video-stream: frame funnel", "tags": ["video-stream"],
    "timezone": "browser", "schemaVersion": 39, "version": 1, "refresh": "5s",
    "time": {"from": "now-30m", "to": "now"},
    "templating": {"list": [{
        "name": "target", "label": "target fps per camera", "type": "custom", "query": "2,4,5,15,25",
        "current": {"text": "5", "value": "5"}, "options": [], "hide": 0}]},
    "annotations": {"list": [{"builtIn": 1, "datasource": {"type": "grafana", "uid": "-- Grafana --"},
                              "enable": True, "hide": True, "iconColor": "rgba(0, 211, 255, 1)",
                              "name": "Annotations & Alerts", "type": "dashboard"},
                             {"datasource": {"type": "grafana", "uid": "-- Grafana --"}, "enable": True,
                              "iconColor": "red", "name": "chaos", "target": {"type": "tags", "tags": ["chaos"],
                                                                              "limit": 500, "matchAny": True}}]},
    "panels": panels,
}
out = Path(__file__).resolve().parent / "dashboards" / "frame-funnel.json"
out.write_text(json.dumps(dashboard, indent=1))
print(f"wrote {out} ({len(panels)} panels)")
