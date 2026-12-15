# M2: The pipeline, and finding what breaks first

> Phase 2 of [ROADMAP.md](../ROADMAP.md). It builds on the M1 replay rig ([M1 guide](M1_replay_rig.md)).
> Every step says **what**, **why**, **how** and **what you should see**. The numbers are from real runs on an Apple M4 laptop (`results/`).
> The code is in the repo; this guide explains it rather than pasting it.

---

## 0. What you're building, and why

```
rig (30 cameras) ──RTSP──► reader ──► detector ──► tracker ──► line + zone counts ──► SQLite ──► 15-min report
                            │           │            │
                            └──── per-camera counters: decoded, lost upstream, sampled, dropped stale, analysed, lag
loadtest.py: run at 1, 2, 4 … 30 cameras → "keeps up?" + where the time went
```

**What:** a working people-counting pipeline, and a load test that raises the camera count until it stops keeping up.

**Why build a *naive* version first:** the company's pipeline "falls behind at eight streams while the GPU sits mostly idle". You can't claim to fix that until you can **reproduce it and measure it**. The naive version is your baseline. Every later change is compared against it, one change at a time, so you know what each change bought. That ordered list *is* the "what broke first" answer the application asks for.

---

## Part A: Learn (only what M2 needs)

| Read | Why it matters here |
|---|---|
| [ByteTrack paper](https://arxiv.org/abs/2110.06864), sections 1–3 | Explains why the detector should pass **low-confidence** boxes to the tracker. The library defaults had this effectively switched off (WHAT_BROKE #7). |
| [Supervision: line crossing](https://supervision.roboflow.com/latest/notebooks/count-objects-crossing-the-line/) | `LineZone` and `PolygonZone`, the counting primitives used here. |
| [Ultralytics predict docs](https://docs.ultralytics.com/modes/predict/) | Batch inference, `conf`, `classes`, `imgsz`, and the per-stage `speed` timings the load test reports. |
| [PyAV docs](https://pyav.org/docs/stable/) | Demux → decode → frame; `thread_type`; hardware decode (`HWAccel`). |
| Python's GIL (any good explainer) | Why 30 reader threads in one process can starve the detector thread (WHAT_BROKE #14–15). |

---

## Part B: Build, step by step

### Step 1: Set up the environment
**Do:**
```bash
python3 -m venv .venv
.venv/bin/pip install ultralytics supervision trackers av psutil
```
**Why these:** `ultralytics` (YOLO + PyTorch, which uses the Apple GPU through MPS or NVIDIA through CUDA), `trackers` (ByteTrack moved here from `supervision` 0.33), `supervision` (line and zone counting), `av` (PyAV: ffmpeg from Python, with control over timeouts and hardware decode), `psutil` (CPU and RAM for the load test).
**Watch for:** the warning that OpenCV and PyAV each bundle ffmpeg libraries. It's harmless here but worth knowing if you ever see odd crashes.

### Step 2: Real footage with people
**Do:** download a few clips into `rig/footage/raw/` (we used Supervision's sample videos: `grocery-store`, `people-walking`, `subway`) and rebuild the cameras: `cd rig && ./prepare_footage.sh 30 footage/raw/*.mp4`.
**Why:** the test pattern from M1 has no people, so the detector would have nothing to do and the load test would lie.
**Check:** look at a frame with detections drawn on it before trusting any count. That's how we found the grocery clip is a moving handheld camera (WHAT_BROKE #10).

### Step 3: The reader (`pipeline/reader.py`): M1's lessons as code
| Behaviour | Why (M1 experiment) |
|---|---|
| 5 s socket timeout + PyAV open/read timeouts | A frozen link hangs a reader forever (exp. 3) |
| End-of-file raises and reconnects | A dead camera looks like "video finished" (exp. 1) |
| Exponential backoff with random jitter, capped at 10 s | NVR reboot → 30 cameras reconnect at once (exp. 5); a 30 s cap left cameras blind too long |
| Skip packets until the first keyframe | Joining mid-GOP gives garbage frames; the hardware decoder rejects them |
| `lost_upstream` from gaps in timestamps | The NVR discards frames for slow readers, silently (exp. 4) |
| `lag_s` = wall-clock time minus media time since connect | If it keeps growing, something is queueing |
| Optional sampling (`--detect-fps`) and resize-in-conversion (`--resize`) | Only convert the frames you'll analyse, at the size the detector wants |
| `ThreadedReader`: a one-slot mailbox (newest frame wins, overwritten frames counted) | Stays live under load: drop stale frames instead of queueing them |

**Check:** kill and restore a camera mid-run (`rig.py kill 1`, `rig.py restore 1`). The stats should show EOF, then 404s while backing off, then reconnection, with analysis resuming at the target rate.

### Step 4: Detector and tracker
- `pipeline/detector.py`: YOLO11n, person class only, **one call takes a batch**. *Why a batch API even for one frame:* the naive and batched modes share the same code, so the comparison is fair. It also records ultralytics' own **preprocess / inference / postprocess** times, which turned out to be the key evidence.
- `pipeline/analytics.py`: ByteTrack gets each frame's **real timestamp**. *Why:* frames get dropped or sampled, and the tracker's motion prediction must know how much time actually passed. The thresholds (`conf 0.1`, start tracks ≥ 0.5, 2–3 frames to confirm a line crossing) each come from a measured failure (WHAT_BROKE #7–8).
- Counting uses the **feet point** (bottom-centre of the box), because that's where the person is on the floor. M3 maps it to metres.

### Step 5: Store and report
`pipeline/store.py` writes one row per camera per minute; `pipeline/report.py` groups them into 15-minute buckets. *Why per minute:* the report bucket is just a query setting, so you can change it without touching the pipeline. *Gotcha found:* several processes opening the same SQLite file at once crashed on the switch to WAL mode (WHAT_BROKE #12).

### Step 6: Two pipeline designs (`pipeline/run.py`)
- `--mode naive`: one OS process per camera, each with its own model, decode → detect → track for every frame in sequence. *Why build it:* it's how most first versions look, and it reproduces the company's problem.
- `--mode batched`: one process, a reader thread per camera, one model, one batched call over every camera that has a new frame.

### Step 7: The load test (`loadtest.py`)
**What "keeps up" means:** for every camera, in the steady part of the run, the analysed rate is ≥ 90% of target, lag isn't growing, and < 1% of frames are lost upstream.
**Why those three:** each catches a different failure. Analysing too few frames shows up in the fps; queueing shows up as lag growth; the NVR discarding frames shows up as lost upstream. Any one alone would have hidden the others.
**Also recorded per step:** CPU cores and RAM for the whole process tree, GPU busy % (with an idle baseline taken just before), and per-image pre/net/post timings.

**Run it** (rig up with 30 cameras first):
```bash
.venv/bin/python loadtest.py --label A-naive-main-every-frame --mode naive --steps 1,2,4,5,6,8 --duration 40
.venv/bin/python loadtest.py --label B-batched-main-every-frame --mode batched --steps 1,2,4,8 --duration 40 --stop-after-fail 3
.venv/bin/python loadtest.py --label C-batched-main-5fps-resized --mode batched --steps 8,16,24,30 --detect-fps 5 --resize 640x360
.venv/bin/python loadtest.py --label E-batched-main-5fps-resized-hwdecode --mode batched --steps 8,16,24,30 --detect-fps 5 --resize 640x360 --hwaccel videotoolbox
.venv/bin/python loadtest.py --label D-batched-sub-5fps --mode batched --stream sub --steps 8,16,24,30 --detect-fps 5
```
**Run long tests detached** (`(nohup scripts/loadtests.sh > runs/loadtests.log 2>&1 &)`) so a closed terminal or a tool timeout can't kill a test halfway and leave stray processes.

### Step 8: Read the results, then change *one* thing
See [results/SUMMARY.md](../results/SUMMARY.md) and [WHAT_BROKE.md](../WHAT_BROKE.md). The sequence and why each step came next:
1. **A (naive) → 5 cameras.** Adding cameras *reduced* total throughput while the CPU and GPU had headroom. *So:* stop the processes fighting each other; use one model and batch.
2. **B (batched) → 2× A's throughput at 8 cameras, 0 frames lost**, but the detector loop is now the limit, and postprocessing costs more than the network. *So:* do less work per camera. Counting people doesn't need 25 fps.
3. **C (5 fps + resize) → 16 cameras**, then software decode of 30 × 1080p (0.32 cores each) inside one process starves the detector. *So:* get decode off the CPU.
4. **E (hardware decode) → half the CPU, 2× C's throughput at 30**, still 16. The likely remaining limit is 30 Python reader threads against the detector thread. *So:* either decode in separate processes or decode less.
5. **D (sub stream) → 30 cameras** on a laptop. *Open question:* is 360p accurate enough? That needs ground truth (M3 / M7 datasets).

---

## Exercises (do these yourself; they're interview material)

1. **Prove or disprove the GIL hypothesis (#15).** Run E at 30 cameras and `py-spy dump --pid <pid>` a few times. Is the detector thread waiting? Then move the readers into separate processes and rerun E.
2. **Accuracy vs cost.** On WILDTRACK or MOT17 ground truth, compare counts at main-640, main-1280 and sub-640. Which one would you deploy, and at what fps?
3. **Same code on an NVIDIA box:** `--hwaccel cuda`, then export YOLO to TensorRT FP16 and rerun A–E. Where does it break now?
4. **Write your three-line answer** (live / waits / never leaves) using *your* numbers: 30 cameras × 5 fps of analysis, sub vs main bandwidth (13.9 vs 118.9 Mbit/s measured on the rig), and what the report actually needs to send.

## Done when
- [ ] `pipeline.run` counts people from the rig, and `pipeline.report` prints 15-minute buckets
- [ ] Killing and restoring a camera mid-run recovers by itself (stats show it)
- [ ] Load tests A–E run, with tables and `results/summary.png`
- [ ] `WHAT_BROKE.md` lists each break with evidence, cause, fix and result, including bugs in your own tools
