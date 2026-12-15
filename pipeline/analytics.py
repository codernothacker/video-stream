"""Per-camera analytics: track people, count line crossings, measure zone occupancy.

Line and zone are given as fractions of the frame (0..1), so the same config works for the
1080p main stream and the 360p sub stream. They become pixels once the frame size is known.
Counting uses each person's feet (bottom-centre of the box): that's where they are on the floor.
"""
from __future__ import annotations

import time

import numpy as np
import supervision as sv
from trackers import ByteTrackTracker

DEFAULT_LINE = [[0.05, 0.60], [0.95, 0.60]]                          # a horizontal "doorway" line
DEFAULT_ZONE = [[0.30, 0.35], [0.70, 0.35], [0.70, 0.95], [0.30, 0.95]]  # a "queue area" box


def make_tracker(fps: float, lost_s: float = 1.0, min_iou: float = 0.1) -> ByteTrackTracker:
    """The one tracker configuration, shared by the live pipeline and the offline evaluations (eval/).

    ByteTrack predicts motion between frames. We pass each frame's real timestamp (see update), so
    dropped or sampled frames don't confuse it; frame_rate is only the starting assumption.
    Thresholds: the detector passes boxes down to 0.1 confidence. ByteTrack matches the confident ones
    (>= 0.5) first, then uses the weak ones only to keep existing tracks alive through occlusion (the core
    idea of the ByteTrack paper). New tracks need >= 0.5: the library default of 0.7 rejected most real people
    in our footage (median detection confidence there was 0.61).
    """
    return ByteTrackTracker(frame_rate=float(fps), track_activation_threshold=0.5, high_conf_det_threshold=0.5,
                            lost_track_buffer=round(lost_s * 30), minimum_iou_threshold=min_iou)


class CameraAnalytics:
    def __init__(self, cam: int, fps: float, line=None, zone=None):
        self.cam, self.fps = cam, fps
        self.line_cfg, self.zone_cfg = line or DEFAULT_LINE, zone or DEFAULT_ZONE
        self.tracker = make_tracker(fps)
        # A crossing counts only after the feet stay on the new side for a few frames; with 1 frame, one person
        # jittering on the line was counted 15 times in a minute.
        self.cross_frames = max(2, round(fps / 8))
        self.line = self.zone = None
        self.minute_start = None
        self._reset_minute()
        # running totals since start, for live metrics (the per-minute fields reset every minute)
        self.total_in = self.total_out = 0
        self.occupancy = 0

    def _setup(self, w: int, h: int):
        (x1, y1), (x2, y2) = [(int(x * w), int(y * h)) for x, y in self.line_cfg]
        self.line = sv.LineZone(start=sv.Point(x1, y1), end=sv.Point(x2, y2),
                                triggering_anchors=[sv.Position.BOTTOM_CENTER],
                                minimum_crossing_threshold=self.cross_frames)
        poly = np.array([(int(x * w), int(y * h)) for x, y in self.zone_cfg])
        self.zone = sv.PolygonZone(polygon=poly, triggering_anchors=(sv.Position.BOTTOM_CENTER,))

    def _reset_minute(self):
        self.m_in = self.m_out = 0
        self.m_occ_sum = self.m_occ_n = self.m_occ_max = 0
        self.m_tracks: set[int] = set()

    def update(self, dets: sv.Detections, frame_wh: tuple[int, int], pts_s: float | None = None) -> sv.Detections:
        if self.line is None:
            self._setup(*frame_wh)
        tracks = self.tracker.update(dets, timestamp=pts_s)
        if tracks.tracker_id is not None and len(tracks):
            tracks = tracks[tracks.tracker_id >= 0]   # -1 = not yet a confirmed track; don't count it
        crossed_in, crossed_out = self.line.trigger(tracks)
        n_in, n_out = int(np.sum(crossed_in)), int(np.sum(crossed_out))
        self.m_in += n_in
        self.m_out += n_out
        self.total_in += n_in
        self.total_out += n_out
        occ = int(np.sum(self.zone.trigger(tracks))) if len(tracks) else 0
        self.occupancy = occ
        self.m_occ_sum += occ
        self.m_occ_n += 1
        self.m_occ_max = max(self.m_occ_max, occ)
        if tracks.tracker_id is not None:
            self.m_tracks.update(int(t) for t in tracks.tracker_id)
        return tracks

    def minute_row(self, now: float | None = None):
        """Return a finished minute's counts once the wall clock passes a minute boundary, else None."""
        now = now or time.time()
        minute = int(now // 60) * 60
        if self.minute_start is None:
            self.minute_start = minute
            return None
        if minute == self.minute_start:
            return None
        row = self._row()
        self.minute_start = minute
        self._reset_minute()
        return row

    def _row(self) -> dict:
        return dict(ts=self.minute_start, cam=self.cam, line_in=self.m_in, line_out=self.m_out,
                    occ_avg=round(self.m_occ_sum / self.m_occ_n, 2) if self.m_occ_n else 0.0,
                    occ_max=self.m_occ_max, tracks=len(self.m_tracks), frames=self.m_occ_n)

    def flush_row(self):
        """The current, unfinished minute, on shutdown. The store adds it to whatever is already there,
        so a worker restarted mid-minute doesn't lose (or overwrite) that minute's counts."""
        if self.minute_start is None or not self.m_occ_n:
            return None
        row = self._row()
        self._reset_minute()
        return row
