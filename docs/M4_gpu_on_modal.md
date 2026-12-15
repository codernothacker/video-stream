# M4: Make the GPU do the work (NVIDIA L4 on Modal)

> Phase 4 of [ROADMAP.md](../ROADMAP.md). Builds on M1 (rig) and M2 (pipeline + load test).
> Result: **12 → 30 cameras analysed at the full 25 fps on one L4**. Every step: what, why, how, what we saw.
> Total cost of every GPU run behind this guide: **$1.93** of Modal credit (from `modal billing report`).

---

## 0. Why this milestone, and why Modal

The job is "4 → 30 streams on one on-site GPU box". The Mac runs (M2) found the design problems, but the target hardware is an NVIDIA GPU with **NVDEC** (hardware decode) and **TensorRT**. Without real NVIDIA hardware you can't say what breaks on it.

**Why Modal:** it bills per second, there's nothing to set up or forget to switch off, and an **L4** (24 GB, NVDEC, roughly $0.80 an hour) is close to what you'd put in a building's server room. The company's H100s are for training, not on-site boxes.

---

## Step 1: Pin the right workspace
**Do:** `modal profile list`, then put `MODAL_PROFILE=<personal-profile>` in front of every command.
**Why:** if you have a work workspace too, a plain `modal run` uses whichever profile is active. An environment variable per command can't silently land in the wrong account or bill.

## Step 2: Probe before you build (`gpu/probe.py`, ~$0.01)
**Do:** `MODAL_PROFILE=... modal run gpu/probe.py`
**Why:** NVIDIA's container runtime only mounts the decoder library (`libnvcuvid`) when the container has the `video` driver capability. If NVDEC isn't there, the whole decode plan changes, so check in one minute before building on it.
**Saw:** `NVIDIA_DRIVER_CAPABILITIES=all`, `libnvcuvid.so` present, ffmpeg `-hwaccel cuda` working, PyAV listing `cuda`. Also: **the container defaults to 1 CPU**, so the real run asks for 16, because the rig shares the container.

## Step 3: Put the footage in a Volume and build cameras on a CPU container
**Do:**
```bash
modal volume create video-stream-data
modal volume put video-stream-data rig/footage/raw/<clip>.mp4 /raw/<clip>.mp4      # ~230 MB of source clips
modal run gpu/suite.py::prepare                                                    # 30 cameras, CPU-only container
```
**Why:** upload the small source clips, not 1 GB of prepared cameras, and do the encoding on a cheap CPU container instead of the GPU one. The Volume keeps them for every later run.
**Gotcha:** `modal volume get` of a folder needs an existing local directory and a trailing `/`; otherwise it writes a single file.

## Step 4: One container runs the rig *and* the pipeline (`gpu/suite.py`)
**Why:** the pipeline must read RTSP from somewhere close, like the NVR on a building's LAN. Putting MediaMTX + 30 publishers + the pipeline in one container keeps everything on localhost, matching the Mac setup, and the container exits when it's done.
**Details that matter:**
- Results and raw run folders are **committed to the Volume after every test**, so a crash or timeout keeps what finished.
- Long runs use `modal run --detach`, so the cloud job survives the local client stopping.
- One function per GPU type (`suite_l4`, `suite_t4`, `suite_h100`), because this Modal client version has no `with_options`.

## Step 5: Re-run the Mac tests on the L4, and read them carefully
| Test | What it showed on the L4 | Why it matters |
|---|---|---|
| A naive | 12 cameras, then **CPU-bound** (15.9 of 16 cores) | The first bottleneck depends on the hardware; on the Mac it was the GPU |
| B / C / E / F (one process) | fell behind with the **GPU 7–23% busy**, all capped at ~140–170 frames/s | The company's exact symptom; the limit is the process, not the GPU |
| E (NVDEC in one process) | *worse* than CPU decode at 24 cameras | GPU decode that copies every frame back to the CPU just moves the work |

**A bug in my own harness, caught here:** E at 30 cameras "passed" at 18 fps against a 5 fps target. Start-up was so slow that the steady window was a fraction of a second. Now each step needs ≥ 15 s of steady state. *Lesson:* if a number is too good to be true, look at the window it was measured over.

## Step 6: Shard: several batched workers instead of one
**What:** `--mode sharded --workers K` starts K batched processes, each with a group of cameras.
**Why:** it tests the hypothesis from Step 5 directly. If one Python process is the ceiling, K processes should raise it, while still sending batches to the GPU (unlike naive mode's batch of 1).
**Saw:** 4 workers → **30 cameras at 5 fps** on 1080p (GPU 64–71%). 6 workers at every frame → 24 cameras (30 reached 19 fps).

## Step 7: TensorRT, and the out-of-memory surprise
**Do:** in the container, `YOLO("yolo11n.pt").export(format="engine", half=True, dynamic=True, batch=8, imgsz=640)` (about 4.5 min including installing TensorRT). Then `--weights yolo11n.engine`.
**Why:** after sharding, the network (8 ms per image) was the largest single cost. TensorRT FP16 cut it to 1.6–3.2 ms.
**What broke:** the first engine was built for batches up to **32**, which reserved **1.5 GB of GPU memory per worker**. Six workers exhausted the L4, two died with `CUDA out of memory`, and their cameras were never analysed. The launcher didn't notice. The load test did ("never analysed a frame"), and the saved worker logs gave the reason.
**Fix:** size the engine to the batch each worker actually sees (≤ 8). **Result: 30 cameras at 24.8–24.9 fps, 0 lag, 0 lost, GPU 73%, 7.9 CPU cores.**

## Step 8: Record and check the cost
**Do:** `MODAL_PROFILE=... modal billing report --for today`, and `modal app list` to confirm nothing is still running.
**Why:** the JD asks you to "work out the bill". Know what your experiments cost too: **$1.93 for everything here.**

---

## Exercises (interview material)
1. Explain why one Python process falls behind while the GPU is 90% idle, using the per-image pre/net/post numbers.
2. Why did NVDEC make things worse in one process but help once sharded? What would zero-copy (DeepStream) change?
3. G uses 6 CUDA contexts. Estimate the GPU memory per worker from the OOM log, and the most workers an L4 can hold.
4. Re-run G on a T4 (`--gpu T4`, cheaper, older). How many cameras does it reach? That's your cost-per-camera answer.

## Done when
- [x] NVDEC verified on the target GPU
- [x] Mac tests reproduced on the L4, with the single-process ceiling shown
- [x] Sharding + NVDEC + TensorRT: 30 cameras at 25 fps
- [x] WHAT_BROKE.md Part 3b updated, cost recorded
- [ ] DeepStream version (one process, zero-copy) compared with G
