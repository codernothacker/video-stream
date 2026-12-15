"""Live Prometheus metrics: every camera's frame funnel, as it happens.

Served on http://127.0.0.1:<port>/metrics by every pipeline process. A custom collector reads the
counters the pipeline already keeps (CamStats, CameraAnalytics, PersonDetector) at scrape time, so the
video loop itself doesn't change or slow down.

The funnel, per camera (labels: cam, worker):
  vs_frames_decoded_total        frames we decoded
  vs_frames_lost_upstream_total  frames the NVR/network never delivered (gaps in timestamps)
  vs_frames_sampled_total        frames picked for analysis (all of them when analysing every frame)
  vs_frames_dropped_stale_total  picked, but overwritten by a newer frame before the detector got to it
  vs_frames_analysed_total       frames that went through detection + tracking
plus vs_reconnects_total, vs_connected, vs_lag_seconds, vs_last_frame_age_seconds,
vs_line_crossings_total{direction}, vs_people_in_zone, and per worker vs_detector_ms_per_image{stage},
vs_detector_batch_mean and vs_worker_heartbeat_timestamp.
"""
from __future__ import annotations

import math
import time

from prometheus_client import start_http_server
from prometheus_client.core import REGISTRY, CounterMetricFamily, GaugeMetricFamily

FUNNEL = [
    ("decoded", "decoded", "Frames decoded"),
    ("lost_upstream", "lost_upstream", "Frames the NVR or network never delivered (timestamp gaps)"),
    ("sampled", "sampled", "Frames picked for analysis"),
    ("dropped_stale", "dropped_stale", "Picked frames overwritten by a newer one before the detector took them"),
    ("inferred", "analysed", "Frames that went through detection and tracking"),
]


class PipelineCollector:
    def __init__(self, worker: str, stats: dict, analytics: dict | None = None, detector=None):
        self.worker, self.stats, self.analytics, self.detector = worker, stats, analytics or {}, detector
        self.heartbeat = time.time()

    def collect(self):
        now = time.time()
        lab = ["cam", "worker"]
        snaps = {cam: s.snapshot() for cam, s in self.stats.items()}
        for field, name, help_ in FUNNEL:
            m = CounterMetricFamily(f"vs_frames_{name}", help_, labels=lab)
            for cam, s in snaps.items():
                m.add_metric([str(cam), self.worker], s[field])
            yield m
        m = CounterMetricFamily("vs_reconnects", "RTSP reconnect attempts", labels=lab)
        for cam, s in snaps.items():
            m.add_metric([str(cam), self.worker], s["reconnects"])
        yield m
        for name, help_, fn in [
            ("vs_connected", "1 if the camera's RTSP session is up", lambda s: 1.0 if s["connected"] else 0.0),
            ("vs_lag_seconds", "How far behind live the decoder is", lambda s: s["lag_s"]),
            ("vs_last_frame_age_seconds", "Seconds since this camera last delivered a frame",
             lambda s: now - s["last_frame_wall"] if s["last_frame_wall"] else math.nan),
        ]:
            g = GaugeMetricFamily(name, help_, labels=lab)
            for cam, s in snaps.items():
                g.add_metric([str(cam), self.worker], fn(s))
            yield g
        if self.analytics:
            c = CounterMetricFamily("vs_line_crossings", "People crossing the counting line",
                                    labels=["cam", "worker", "direction"])
            g = GaugeMetricFamily("vs_people_in_zone", "People in the zone in the last analysed frame", labels=lab)
            for cam, a in self.analytics.items():
                c.add_metric([str(cam), self.worker, "in"], a.total_in)
                c.add_metric([str(cam), self.worker, "out"], a.total_out)
                g.add_metric([str(cam), self.worker], a.occupancy)
            yield c
            yield g
        if self.detector is not None:
            t = self.detector.timing()
            g = GaugeMetricFamily("vs_detector_ms_per_image", "Detector time per image since start, by stage",
                                  labels=["worker", "stage"])
            for stage in ("preprocess", "inference", "postprocess"):
                g.add_metric([self.worker, stage], t.get(f"{stage}_ms_per_image", 0.0))
            yield g
            g = GaugeMetricFamily("vs_detector_batch_mean", "Mean images per detector call", labels=["worker"])
            g.add_metric([self.worker], t.get("mean_batch", 0.0))
            yield g
        g = GaugeMetricFamily("vs_worker_heartbeat_timestamp", "Last time the inference loop went round",
                              labels=["worker"])
        g.add_metric([self.worker], self.heartbeat)
        yield g


def serve(port: int | None, collector: PipelineCollector) -> PipelineCollector:
    if port:
        REGISTRY.register(collector)
        start_http_server(port, addr="127.0.0.1")
    return collector
