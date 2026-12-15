# video-stream: live people counting on many CCTV streams, and what breaks first

A small FloorSense-style system: pull CCTV over RTSP, detect and track people, count line crossings and
zone occupancy, and publish per-minute counts that roll up into 15-minute reports. It is built to be
**measured**: a replay rig plays 30 cameras, a load test raises the camera count until the pipeline stops
keeping up, and every camera reports where its frames went.

```
 rig/ (M1)                                  pipeline/ (M2)                                         results/
 30 looping cameras ──RTSP──► MediaMTX ──RTSP──► reader (PyAV, timeouts, reconnect, frame accounting)
 main 1080p + sub 360p        "the NVR"            │
 kill / flap / freeze /       :8554, API, metrics  ▼
 throttle on demand                              detector (YOLO11n, Apple GPU / CUDA) ── batched across cameras
                                                   │
                                                   ▼
                                                 tracker (ByteTrack, real timestamps) → line + zone counts
                                                   │
                                                   ▼
                                                 SQLite per-minute rows ──► 15-minute report
 loadtest.py: N = 1, 2, 4 … cameras → keeps up? (analysed fps, lag growth, frames lost upstream, CPU, RAM)
```

## Headline result: 30 cameras at 25 fps on one NVIDIA L4

| | naive first version | final version |
|---|---|---|
| design | process per camera, every frame | 6 batched worker processes + NVDEC + TensorRT FP16 |
| cameras analysed at the full 25 fps | **12** | **30** (slowest camera 24.8 fps, 0 lag, 0 frames lost) |
| on the way | one-process designs fell behind with the **GPU 7–23% busy** | GPU 73% busy, 7.9 CPU cores |

![L4 load-test summary](results/gpu-L4/summary.png)

The GPU runs use [Modal](https://modal.com): `gpu/suite.py` runs the rig and the pipeline in one L4 container
(about $3 of credit for every GPU test here). Full table: [results/gpu-L4/SUMMARY.md](results/gpu-L4/SUMMARY.md).
Every step, including what broke on the way (single-process ceiling, NVDEC copies, CUDA out-of-memory with
TensorRT, a false pass in my own harness), is in **[WHAT_BROKE.md](WHAT_BROKE.md)**.

## Keeping it running: supervisor, dashboard, chaos, soaks

A supervisor restarts workers that exit, hang or bloat (one worker, never the system). Every process exports
per-camera metrics to a Grafana **frame funnel** that shows *where* each camera's frames go: lost upstream, dropped
because the detector was busy, or analysed. A seeded scheduler injects faults: camera down, flapping, NVR reboot,
frozen link, slow link, worker kill. Soaks are judged against criteria written down before they ran.

| | Mac, 12 h, 30 cameras × 2 fps | NVIDIA L4, 4 h, 30 cameras × 25 fps |
|---|---|---|
| faults survived | 79 | 27 |
| supervisor restarted | never | never |
| recovery after a fault (p95, pipeline's part) | 23 s | 25 s |
| camera-minutes at target outside faults | 99.81% | 100% |
| memory growth < 50 MB/h | not measurable on the Mac (swap) | **FAIL: +75–120 MB/h per worker** (open, see below) |

![frame funnel dashboard during the Mac soak](results/dashboard/frame-funnel-mac-1h.png)

*One hour of the overnight soak. Red regions are scheduled faults. At 00:21 the NVR reboots, every camera drops at
once, and the funnel shows the frames were lost upstream, then recovered.*

![L4 soak heatmap](results/soak-L4-4h/heatmap.png)

**Open finding:** on the L4, workers grow ~100 MB/h. A same-container A/B test ruled out the first explanation
(glibc malloc arenas). Every worker now logs where its memory sits (malloc in use vs held-free vs CUDA mappings vs
Python objects), the next A/B rides along on the next L4 run, and the supervisor gracefully recycles a worker that
grows 1.5 GB, so memory can't take the box down on day 3. A true 72 h run (~$125 of L4 time) waits for that fix.
Details: [WHAT_BROKE.md, Part 5](WHAT_BROKE.md) and [docs/M6_M9_reliability.md](docs/M6_M9_reliability.md).

## Counting each person once across cameras (M3 + M7)

A person in a mall corridor is on several cameras at once, so adding up per-camera counts over-counts. On WILDTRACK
(7 overlapping cameras, 298 people in the scored area over 200 s, each person on **4.3 cameras** at a time), every
camera's people are placed on one floor plan in metres (7–12 cm median error with accurate boxes), and a matcher gives
each person one global ID:

| what goes in | sum of per-camera counts | counted once | real people | IDF1 |
|---|---:|---:|---:|---:|
| accurate boxes, our tracker, first design (join whole tracks) | 1,725 | 488 | 298 | 0.60 |
| accurate boxes, our tracker, **fuse then track** | 1,725 | **272** (−9%) | 298 | **0.94** |
| **YOLO11n 640 + our tracker (the real pipeline)**, fuse then track | 1,067 | **347** (+16%) | 298 | 0.65 |

- The first design trusted per-camera track IDs and failed: at WILDTRACK's 2 fps, **51% of tracks switch between people**.
  The one in use clusters all cameras' floor points every 0.5 s and tracks the clusters, with track IDs only as hints.
- With the real detector, the remaining error is far-away feet (5 px can be a metre of floor) and broken tracks at 2 fps,
  measured step by step in the guide. Gaps between cameras are handled by topology + transit time + ReID on 3 crops per
  track; off-the-shelf ReID turned out to be only a tie-breaker on this footage (also measured).
- Live, workers send floor points over local UDP to one supervised matcher process. On real RTSP video of the 7 cameras,
  its per-minute counts are within 5% of the offline run; **28 cameras cost about 12% of one CPU core**.

![sum of per-camera counts vs counted once vs ground truth](results/m7-wildtrack/counts.png)

Details: [docs/M3_M7_cross_camera.md](docs/M3_M7_cross_camera.md), [results/m7-wildtrack/RESULTS.md](results/m7-wildtrack/RESULTS.md), [WHAT_BROKE.md, Part 6](WHAT_BROKE.md).

## Earlier results on an Apple M4 laptop

![load-test summary](results/summary.png)

| test | design | analysis target | most cameras that keep up | what broke next |
|---|---|---:|---:|---|
| A | process per camera, own model, every frame | 25 fps | **5** | 6+ cameras: total throughput *falls* (125 → 72 frames/s) with CPU ⅓ used and GPU ~70%, because batch-of-1 processes contend for the GPU |
| B | one process, one model, batched | 25 fps | 4 (2× A's throughput at 8) | the single detector loop; postprocessing costs more than the network |
| C | B + 5 fps + resize while decoding | 5 fps | **16** | 30 × 1080p software decode (0.32 cores each) in one process starves the detector |
| E | C + hardware decode (VideoToolbox) | 5 fps | 16 (2× C at 30 cams, half the CPU) | likely GIL contention between 30 reader threads and the detector |
| D | C on the 360p sub stream | 5 fps | **30** | not yet: next comes accuracy vs the 1080p stream |

The full story, with evidence and fixes, is in **[WHAT_BROKE.md](WHAT_BROKE.md)**; raw tables are in [results/](results/SUMMARY.md).
Failure handling was verified against the rig: dead camera → EOF treated as failure; frozen link → 5 s timeout; NVR reboot → jittered reconnect; slow link → frames lost upstream are counted.

Built AI-natively: the rig, pipeline and load tests were written with a coding agent (Claude Code). Every number here was measured on real runs, and the bugs found while checking that work (in the pipeline *and* in the measuring tools) are listed in WHAT_BROKE.md, Part 4.

## Run it

```bash
# once
brew install ffmpeg mediamtx toxiproxy                      # Linux: apt install ffmpeg + release binaries
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cd rig && ./prepare_footage.sh 30 footage/raw/*.mp4 && cd ..   # put some clips with people in rig/footage/raw first

# every time
cd rig && python3 rig.py server start && python3 rig.py up 30 && cd ..
.venv/bin/python -m pipeline.run --mode batched --cams 30 --detect-fps 5 --resize 640x360 --duration 120 --run-dir runs/demo
.venv/bin/python -m pipeline.report runs/demo/counts.db          # 15-minute report
.venv/bin/python loadtest.py --label my-test --mode batched --steps 1,4,8,16,30 --detect-fps 5 --resize 640x360

# on an NVIDIA GPU via Modal (see docs/M4_gpu_on_modal.md)
MODAL_PROFILE=<your-profile> modal run gpu/suite.py --gpu L4 --tests G

# dashboard + soak with chaos (see docs/M6_M9_reliability.md)
brew install prometheus grafana && ops/observability.sh start      # http://127.0.0.1:3000/d/frame-funnel
.venv/bin/python soak.py --label mac-12h --hours 12 --config sub2   # report: results/soak-mac-12h/SOAK.md
MODAL_PROFILE=<your-profile> modal deploy gpu/soak.py && \
  MODAL_PROFILE=<your-profile> python3 gpu/launch_soak.py --hours 4 --label L4-4h   # 30 cams x 25 fps on an L4

# cross-camera de-duplication on WILDTRACK (see docs/M3_M7_cross_camera.md; dataset into data/wildtrack/ first)
.venv/bin/python -m eval.crosscam_eval floor && .venv/bin/python -m eval.crosscam_eval detect --imgsz 1280
.venv/bin/python -m eval.crosscam_eval run                          # results/m7-wildtrack/
.venv/bin/python -m eval.live_feed_test --copies 4                  # the live matcher process vs offline, 28 cameras
.venv/bin/python -m pipeline.run --mode supervised --cams 7 --workers 2 --detect-fps 2 --imgsz 1280 \
  --floor-calib data/wildtrack/site.json --duration 0 --run-dir runs/m7-live   # live, after eval/wildtrack_replay.sh publish
```

## What's where

| Path | What |
|---|---|
| `rig/` | M1 replay rig: camera-like footage, MediaMTX config, `rig.py` (up / kill / flap / status / probe) |
| `pipeline/reader.py` | RTSP reading with the M1 lessons built in: timeouts, EOF = failure, jittered backoff, frame accounting |
| `pipeline/detector.py` | YOLO person detector, batch API |
| `pipeline/analytics.py` | ByteTrack (with real timestamps), line crossings, zone occupancy, per-minute rows |
| `pipeline/run.py` | `naive`, `batched` (one process, one model, sampled), `sharded` (K batched workers) and `supervised` modes |
| `pipeline/supervise.py` | Supervisor: restarts exited / hung / bloated workers with backoff; per-worker env for A/B tests |
| `pipeline/metrics.py`, `sysmon.py`, `events.py` | Prometheus metrics per camera; GPU and per-process memory accounting; event log + heartbeat |
| `pipeline/report.py` | 15-minute report from SQLite |
| `pipeline/floor.py` | M3: pixels → floor metres per camera (from a calibration or 4+ clicked points), coverage and overlap graph |
| `pipeline/crosscam.py` | M7: `FloorTracker` (fuse all cameras' floor points, then track; used live) and the first design it replaced; stitching, gaps by topology + ReID |
| `pipeline/matcher.py`, `reid.py`, `osnet.py` | Live matcher process (workers → UDP → global IDs → `visitors` table + metrics); OSNet ReID on 3 crops per track |
| `eval/` | WILDTRACK loader, the M3/M7 evaluation (three input levels, IDF1/MODA), live-matcher check, 7-camera RTSP replay |
| `loadtest.py` | Steps through camera counts and decides "keeps up" or not |
| `soak.py`, `scripts/soak_report.py` | Hours-long run with chaos; report judged against criteria fixed in advance |
| `rig/chaos.py` | Seeded faults: camera down / flap, NVR restart, frozen / slow link (Toxiproxy), worker kill |
| `ops/` | Prometheus + Grafana configs and the generated "frame funnel" dashboard |
| `scripts/cost_model.py` | M10: uplink and monthly bill, on-site box vs cloud ([results/cost/COST.md](results/cost/COST.md)) |
| `results/` | Load-test tables, charts and raw JSON (`results/gpu-L4/` for the NVIDIA runs) |
| `gpu/` | Modal apps: `probe.py` (is NVDEC there?), `suite.py` (rig + load tests on an L4/T4/H100), `soak.py` + `launch_soak.py` (soak on an L4) |
| `scripts/` | `loadtests.sh` (the Mac suite), `summarize.py` (tables + charts) |
| `WHAT_BROKE.md` | What broke, in order, with the evidence |
| `docs/` | Step-by-step guides with the reasoning behind each step |
