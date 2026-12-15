"""RTSP reading, with the M1 lessons built in.

M1 experiment 1: a dead camera looks like a normal end of file  -> EOF on a live source is a failure; reconnect.
M1 experiment 3: a frozen link hangs a reader forever            -> socket/read timeouts on every connection.
M1 experiment 4: a slow reader makes the NVR discard frames      -> count gaps in timestamps ("lost upstream").
M1 experiment 5: after an NVR reboot every camera reconnects at once -> exponential backoff with random jitter.

Two ways to read:
  frames()         a generator; the caller decodes and processes in one thread (the naive pipeline).
  ThreadedReader   decodes in its own thread and keeps only the newest sampled frame (the batched pipeline).
"""
from __future__ import annotations

import random
import threading
import time
from dataclasses import dataclass

import av
import numpy as np

# 5 s socket timeout in microseconds (ffmpeg's RTSP option), plus PyAV's own open/read timeouts in seconds.
RTSP_OPTIONS = {"rtsp_transport": "tcp", "timeout": "5000000"}
OPEN_TIMEOUT = (5.0, 5.0)


@dataclass
class Frame:
    cam: int
    img: np.ndarray      # BGR, at the size the detector will see
    pts_s: float         # media time in seconds
    wall: float          # when it finished decoding (time.time())


@dataclass
class CamStats:
    """Cumulative per-camera counters. Each one answers 'where did the frames go?'."""
    decoded: int = 0          # frames we decoded
    lost_upstream: int = 0    # frames missing from the timestamps: never delivered (NVR discard / network)
    sampled: int = 0          # decoded frames chosen for detection (all of them when detect_fps == 0)
    dropped_stale: int = 0    # sampled frames overwritten by a newer one before the detector took them
    inferred: int = 0         # frames that went through detection + tracking
    reconnects: int = 0
    lag_s: float = 0.0        # how far behind live the decoder is (wall-clock vs media-clock since connect)
    decode_s: float = 0.0     # seconds this thread waited on the decoder. With frame threading the real work
                              # runs on ffmpeg's own threads, so look at CPU cores used for the true cost.
    convert_s: float = 0.0    # total seconds converting YUV -> BGR (and resizing) for the detector
    infer_s: float = 0.0      # total seconds spent in detection + tracking (share of a batch, in batched mode)
    connected: bool = False
    last_error: str = ""
    last_frame_wall: float = 0.0   # time.time() of the last decoded frame: "last-frame age" = now - this

    def snapshot(self) -> dict:
        return dict(self.__dict__)


class RtspSource:
    """One camera stream. Yields decoded frames forever, reconnecting as needed."""

    def __init__(self, cam: int, url: str, detect_fps: float = 0.0, out_size: tuple[int, int] | None = None,
                 stats: CamStats | None = None, stop: threading.Event | None = None, hwaccel: str | None = None):
        self.cam, self.url = cam, url
        self.hwaccel = hwaccel              # "videotoolbox" (Mac), "cuda" (NVIDIA NVDEC), or None = CPU decode
        self.detect_fps = detect_fps        # 0 = every frame
        self.out_size = out_size            # (w, h) to resize during colour conversion, or None for native size
        self.stats = stats or CamStats()
        self.stop = stop or threading.Event()

    def frames(self):
        backoff = 1.0
        while not self.stop.is_set():
            try:
                kw = {}
                if self.hwaccel:
                    from av.codec.hwaccel import HWAccel
                    kw["hwaccel"] = HWAccel(device_type=self.hwaccel, allow_software_fallback=False)
                with av.open(self.url, options=RTSP_OPTIONS, timeout=OPEN_TIMEOUT, **kw) as container:
                    vs = container.streams.video[0]
                    if not self.hwaccel:
                        vs.thread_type = "AUTO"   # let ffmpeg use several CPU threads to decode this stream
                    seen_keyframe = False
                    rate = vs.average_rate or vs.guessed_rate or 25
                    interval = 1.0 / float(rate)
                    self.stats.connected, self.stats.last_error = True, ""
                    first_pts = first_wall = last_pts = None
                    next_sample = float("-inf")
                    for packet in container.demux(vs):
                        if self.stop.is_set():
                            return
                        # A new connection joins mid-GOP (M1, step 7b). Packets before the first keyframe
                        # can't be decoded properly: the CPU decoder turns them into grey smears that would
                        # reach the detector, and the hardware decoder rejects them outright. Skip them.
                        if not seen_keyframe:
                            if not packet.is_keyframe:
                                continue
                            seen_keyframe = True
                        td = time.time()
                        decoded = packet.decode()
                        self.stats.decode_s += time.time() - td
                        for f in decoded:
                            t0 = time.time()
                            if f.pts is None:
                                continue
                            pts = float(f.pts * f.time_base)
                            if first_pts is None:
                                first_pts, first_wall = pts, t0
                            elif last_pts is not None and pts - last_pts > 1.5 * interval:
                                self.stats.lost_upstream += int(round((pts - last_pts) / interval)) - 1
                            last_pts = pts
                            self.stats.decoded += 1
                            self.stats.last_frame_wall = t0
                            self.stats.lag_s = (t0 - first_wall) - (pts - first_pts)
                            backoff = 1.0
                            # Sampling: only convert the frames the detector will use (conversion is expensive).
                            # The schedule advances by exactly 1/detect_fps, so the *average* rate is what was asked
                            # for even when it doesn't divide the stream rate: "4 fps" from a 15 fps stream used to
                            # mean every 4th frame = 3.75 fps; now gaps alternate 3 and 4 frames = 4.0 fps.
                            # Half-frame tolerance so rounding never skips an extra frame (15 -> 5 once gave 4.7).
                            if self.detect_fps:
                                if pts < next_sample - 0.5 * interval:
                                    continue
                                period = 1.0 / self.detect_fps
                                behind = pts - next_sample >= period      # first frame, or after a gap: re-anchor
                                next_sample = pts + period if behind else next_sample + period
                            if self.out_size:
                                img = f.reformat(width=self.out_size[0], height=self.out_size[1], format="bgr24").to_ndarray()
                            else:
                                img = f.to_ndarray(format="bgr24")
                            self.stats.sampled += 1
                            self.stats.convert_s += time.time() - t0
                            yield Frame(self.cam, img, pts, time.time())
                    # The stream ended. For a camera that is a failure, not "done" (M1 experiment 1).
                    raise EOFError("stream ended (EOF)")
            except Exception as e:  # noqa: BLE001: any failure means reconnect
                if self.stop.is_set():
                    return
                self.stats.connected = False
                self.stats.reconnects += 1
                self.stats.last_error = f"{type(e).__name__}: {e}"[:200]
                # Jitter spreads 30 reconnects apart after an NVR reboot (M1 experiment 5).
                # Cap 10 s: with a 30 s cap a recovered camera stayed blind for up to ~45 s; 30 cameras
                # retrying every ~10 s is only ~3 requests/s to the NVR.
                wait = min(backoff, 10.0) * random.uniform(0.5, 1.5)
                self.stop.wait(wait)
                backoff *= 2


class ThreadedReader:
    """Decodes in a background thread and keeps a one-slot mailbox with the newest sampled frame.

    Why one slot: the detector should always see the most recent picture. An old frame is worth
    less than a new one for counting people, so a backlog is dropped (and counted) instead of queued.
    """

    def __init__(self, source: RtspSource):
        self.source = source
        self._lock = threading.Lock()
        self._latest: Frame | None = None
        self.thread = threading.Thread(target=self._run, name=f"reader-cam{source.cam:02d}", daemon=True)

    def start(self):
        self.thread.start()
        return self

    def _run(self):
        for fr in self.source.frames():
            with self._lock:
                if self._latest is not None:
                    self.source.stats.dropped_stale += 1
                self._latest = fr

    def take(self) -> Frame | None:
        with self._lock:
            fr, self._latest = self._latest, None
            return fr
