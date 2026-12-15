# What broke, in order

**Headline:** on one NVIDIA L4, the same code goes from **12 cameras** (naive) to **30 cameras analysed at the full 25 fps**
(every frame, no lag, nothing lost), using 6 batched worker processes + NVDEC + TensorRT FP16. The single-process
versions fell behind with the **GPU 7–23% busy**: the company's exact symptom. Part 3b has the steps.
Part 5 keeps it running: a supervisor, a frame-funnel dashboard and scheduled chaos, then soaks of **12 h (Mac, 79 faults)**
and **4 h (L4, full load, 27 faults)**. Both passed every criterion except memory, which is still open (findings 34–36).
Part 6 counts each person once across cameras (WILDTRACK): the per-camera sum of 1,067 becomes 347 for 298 real people
with the real pipeline, and 272 with accurate boxes (IDF1 0.94), after a first design that trusted per-camera IDs failed.

**Setup (Parts 1–3):** one Apple M4 laptop (10 CPU cores, 16 GB RAM, Apple GPU via PyTorch MPS) playing both roles:
- a **replay rig** of 30 IP cameras (1080p main stream at 4 Mbit/s plus a 360p sub stream, behind MediaMTX as the "NVR");
- the **pipeline**: PyAV decode → YOLO11n (640) → ByteTrack → line and zone counts → SQLite → 15-minute report.

Every number below comes from a run in `results/` or `runs/`. Each entry gives the symptom, the evidence, the cause, the fix, and what the fix bought.

---

## Part 1: getting video in (replay-rig experiments, M1)

1. **A dead camera looks like a finished video.** The reader got `End of file` straight away and exited with **code 0**, so a `while read()` loop simply ends.
   *Fix:* on a live source, EOF counts as a failure, and the reader reconnects (`pipeline/reader.py`).
   *Verified:* camera killed for 12 s → reader logged EOF, then 404s while backing off, then resumed at 5 fps on its own.
2. **A frozen link hangs a reader forever.** With ffmpeg's defaults, a reader on a link where data had stopped (but the connection stayed open) hung for **45 s+ with no error**.
   *Fix:* a 5 s socket timeout plus read timeouts on every connection.
3. **A slow reader makes the NVR throw frames away, silently.** With a capped link, the client got **14 of 25 fps** and MediaMTX logged `reader is too slow, discarding 253 frames`. Nothing told the reader.
   *Fix:* count gaps in the frame timestamps per camera as `lost_upstream`. Every load-test step reports it.
4. **An NVR reboot drops every reader at once** (all 60 streams came back about 5 s after the NVR did).
   *Fix:* reconnect with exponential backoff plus random jitter, so 30 cameras don't hammer the NVR in lockstep.
5. **The first backoff cap (30 s) left a recovered camera blind.** After a 12 s outage, analysis was down for **~20 s**; long outages would add up to ~45 s.
   *Fix:* cap the backoff at 10 s. That's still only ~3 requests/s for 30 cameras.
6. **Frames before the first keyframe are garbage.** A reader always joins mid-GOP (0.4–0.9 s of undecodable video, measured). The CPU decoder turned those packets into grey smears that reached the detector. The **hardware decoder refused them outright** (`avcodec_send_packet()` error).
   *Fix:* skip packets until the first keyframe on every (re)connect.

## Part 2: counting correctly

7. **The tracker library's defaults rejected most people.** The `trackers` ByteTrack starts tracks only at confidence ≥ 0.7, but the median detection confidence in this footage was **0.61** (only 22% ≥ 0.7). The aisle camera showed **1 track for a whole minute**.
   *Fix:* the detector keeps boxes ≥ 0.1, tracks start at ≥ 0.5, and weak boxes only extend existing tracks. That's ByteTrack's own two-stage idea, which the defaults had effectively switched off.
8. **One person jittering on the counting line was counted 15 times in a minute.**
   *Fix:* a crossing counts only after the feet stay on the new side for 2–3 frames.
9. **Known accuracy limit, not fixed yet.** At model input 640, YOLO11n found **17 people in an overhead crowd frame where 1280 found 34**. Small people far from the camera are missed, and IDs fragment (45 track IDs in 10 s on that camera). 1280 costs about 4× the compute. This is a trade-off to make with TensorRT on the GPU box, not by guessing.
10. **Moving-camera footage makes line counts meaningless.** The grocery clip is handheld, so its line counts are noise. It's kept only as decode and detect load.

## Part 3: scaling, one change at a time

Target: every camera analysed at the target rate, lag not growing, under 1% of frames lost upstream. Load test: `loadtest.py`; tables and charts in `results/`.

| Test | Design | Max cameras that keep up | What broke next |
|---|---|---|---|
| **A** | process per camera, own model, every frame, 1080p | **5** | see 11 |
| **B** | one process, one model, frames from all cameras batched | 4 at 25 fps (8 cams: 19.6 fps each) | see 13 |
| **C** | B + analyse 5 fps + resize while decoding | **16** | see 14 |
| **E** | C + hardware decode (VideoToolbox; NVDEC on NVIDIA) | **16** (but 2× C's throughput at 30) | see 15 |
| **D** | C + read the 360p sub stream instead of 1080p | **30** | see 16 |

11. **Test A, the naive design, falls over at 6 cameras, and adding cameras *reduces* total throughput.**
    | cams | mean fps per camera (target 25) | lost upstream | detect ms/frame | CPU cores (of 10) | GPU busy |
    |---|---|---|---|---|---|
    | 5 | 25.0 | 0% | 27 | 3.4 | 71% |
    | 6 | 14.6 | 38% | 64 | 3.5 | 69% |
    | 8 | 9.0 | 71% | 104 | 3.3 | 68% |

    Total analysed frames/s: **125 → 88 → 72**. The CPU is two-thirds idle and the GPU never passes ~70%. *Cause:* 6–8 processes each send one frame at a time to the same GPU and each holds its own copy of the model (~500 MB per process). They contend with each other; nothing is saturated. This is the JD's "falls behind while the GPU sits mostly idle", reproduced.
12. **Under load, two camera processes crashed on start-up with `database is locked`.** Switching SQLite to WAL mode needs an exclusive lock and doesn't wait on the busy timeout.
    *Fix:* the launcher creates the database before starting the cameras, with a retry as a safety net.
13. **Test B: one model with batched calls doubles throughput at 8 cameras (157 vs 72 frames/s) and loses nothing upstream.** Each camera's reader keeps only the newest frame, so when the detector is busy, stale frames are dropped and counted rather than queued. The pipeline stays live instead of drifting behind.
    *New limit:* the single detector loop. Per image at batch 8, **postprocessing (NMS etc.) took 4.2 ms while the network took 0.7 ms**.
14. **Test C: analysing 5 fps and resizing while decoding reaches 16 cameras, then collapses** (3.6 fps per camera at 24, 1.0 at 30). CPU climbs to 4.5–5.3 cores. Software decode costs **0.32 cores per 1080p stream** (measured), so 30 streams need ~9.6 of 10 cores, all inside the same Python process as the detector. Per image, postprocessing rose from 1.9 to **19.9 ms** while the network stayed at 2.6–3.9 ms. The detector thread is being starved, not the GPU.
15. **Test E: hardware decode (VideoToolbox, the Mac's equivalent of NVDEC) cut decode to 0.12 cores per stream.** At 30 cameras it **halved total CPU (5.3 → 2.9 cores) and doubled throughput (1.0 → 2.0 fps per camera)**, but the limit stayed at 16. The same 640×360 image cost **4.2 ms of network time at 30 cameras in E but 0.7 ms in D**, where the readers are nearly idle.
    *Most likely cause:* one Python process. 30 reader threads (750 packets/s of Python bookkeeping, plus frame download and colour conversion) compete with the detector thread for the interpreter lock (GIL).
    *Not proven yet.* The experiment: move the readers into separate processes (or sample the detector thread with `py-spy dump`) and rerun E.
16. **Test D: reading the sub stream reaches 30 cameras at 5 fps each** (4.6 fps at 30, just inside the 90% line), using 0.8 CPU cores and 1.7 GB of RAM, with nothing lost upstream.
    *The catch:* 360p makes small, distant people even harder to detect (see 9). Measure accuracy against ground truth before choosing it for a real site.

## Part 3b: the same tests on an NVIDIA L4 (Modal, `gpu/suite.py`)

One cloud container ran both the rig (MediaMTX + 30 cameras) and the pipeline: 16 reserved CPUs, 32 GB of RAM, one L4 (24 GB).
Full table and chart: [results/gpu-L4/SUMMARY.md](results/gpu-L4/SUMMARY.md).

| Test | Design | Max cameras that keep up | At the first failure |
|---|---|---|---|
| A | process per camera, every frame | **12** (Mac: 5) | 16 cams: CPU saturated (15.9 of 16 cores) |
| B | one process, batched, every frame | 4 | 8 cams: 18 fps/cam, **GPU 9% busy** |
| C | one process, 5 fps, CPU decode | 16 | 24 cams: 2.7 fps/cam, **GPU 7% busy** |
| E | one process, 5 fps, NVDEC | 16 | 24 cams: 1.7 fps/cam, GPU 23% (worse than C) |
| F | one process, every frame, NVDEC | 4 | 8 cams: 21.5 fps/cam, GPU 16% |
| D | one process, 5 fps, 360p sub stream | 30 | — |
| **H** | **4 worker processes**, 5 fps, CPU decode | **30** | — (GPU 64%) |
| **I** | **4 worker processes**, 5 fps, NVDEC | **30** | — (GPU 71%) |
| J | 6 worker processes, every frame, NVDEC | 24 | 30 cams: 19 fps/cam, GPU 70%, 8 CPU cores |
| **G** | **J + TensorRT FP16 engine** | **30 at 25 fps** | — (24.8 fps slowest camera, GPU 73%, 7.9 CPU cores) |

17. **On the L4, the naive design runs out of CPU first, not GPU.** It kept up with 12 cameras; at 16 it used 15.9 of 16 cores. On the Mac the limit was GPU contention. Same code, different first bottleneck: measure on the target hardware.
18. **A single Python process falls behind while the NVIDIA GPU sits at 7–23% busy.** Every one-process design topped out at **~140–170 frames/s in total**, whatever the decoder or GPU. This is the company's symptom ("falls behind at eight streams while the GPU sits mostly idle"), and its cause is the process, not the hardware.
19. **NVDEC through PyAV didn't help inside one process.** At 24 cameras it was worse than CPU decode (1.7 vs 2.7 fps per camera), and at 30 it lost 21% of frames upstream. *Likely cause:* every decoded frame is copied from GPU memory back to the CPU and converted there, so GPU decode without zero-copy just moves the work. (On the Mac, hardware-decoded frames also came back already in CPU memory as NV12.)
20. **My harness reported a false pass ("18 fps" against a 5 fps target).** At 30 cameras with NVDEC, start-up took so long that the "steady" window after warm-up was a fraction of a second. *Fix:* steps need at least 15 s of steady state, otherwise they're reported as "started N s late". After the fix, E at 30 cameras showed the truth: 1.5 fps and 21% of frames lost.
21. **Sharding fixed it.** Splitting the cameras across **4 batched worker processes** brought **all 30 cameras to 5 fps on the 1080p stream**, with the GPU now 64–71% busy. That proves the one-process ceiling was the limit.
22. **Every frame (25 fps) with 6 workers + NVDEC reached 24 cameras.** At 30 it reached 19 fps per camera with the GPU at 70%. The network (8.3 ms per image at small batches) was now the largest single cost.
23. **TensorRT FP16 cut the network to 1.6–3.2 ms per image, and then crashed two workers.** The engine was built for batches of up to 32, so each execution context reserved **1.5 GB** of GPU memory. Six processes, each with its own CUDA context plus that 1.5 GB, exhausted the 22 GB L4: `CUDA out of memory` in workers 4 and 5, whose cameras were **never analysed**. The load test caught it ("never analysed a frame"), but **the launcher didn't notice or restart the dead workers**.
    *Fix:* build the engine for the batch it really sees (≤ 8). **Result: 30 cameras at 24.8–24.9 fps, 0 lag, 0 lost**, 7.9 CPU cores, GPU 73%.
24. **The price of sharding is memory.** Every worker holds its own CUDA context and model, and the RAM column overstates it because shared CUDA libraries are counted once per process. The production answer is one process that batches every camera with zero-copy GPU frames (DeepStream: NVDEC → nvstreammux → TensorRT), plus a supervisor that restarts dead workers (M9).

## Part 4: bugs in my own measuring tools (caught before trusting any number)

- **Decode time read ~0 ms per 1080p frame.** Frame-threaded decoding does the work on ffmpeg's threads, so the timer only saw the hand-off. The true cost is reported as CPU cores instead (0.32 cores per 1080p stream in software, measured separately).
- **CPU usage came out negative.** Children that exited dropped out of the process-tree total. Now each PID's peak is kept.
- **A crashed camera process showed up as "falls behind" with no reason.** The harness now names cameras that never reported.
- **An early Test B run was killed (exit 137)** after Test A had pushed the Mac into 8 GB of swap. It was rerun on a quiet machine. Lesson: record memory pressure with every run.
- **The GPU reads 10–34% busy with no pipeline running** (display and other apps). Every step now records an idle baseline next to its GPU figure.
- **Rig bugs (M1):** `flap` crashed on its second cycle (a zombie child counted as alive), and `probe` silently skipped dead cameras.

## Part 5: keeping it running (supervisor, dashboard, chaos, soaks: M6 + M9)

Built after finding 23: a supervisor that restarts exited, hung and bloated workers, live per-camera metrics with a Grafana "frame funnel", seeded chaos (camera down, flap, NVR restart, frozen link, slow link, worker kill), and soak runs judged against criteria written down before they ran. Guide: [docs/M6_M9_reliability.md](docs/M6_M9_reliability.md).

| | Mac, 12 h, 30 cameras × 2 fps | L4, 4 h, 30 cameras × 25 fps |
|---|---|---|
| faults | 79 | 27 |
| supervisor restarted | never ✅ | never ✅ |
| recovery after a fault, p95 | 23 s ✅ (79 of 79) | 25 s ✅ (26 of 26) |
| camera-minutes at target outside faults | 99.81% ✅ | 100% ✅ |
| 15-minute buckets complete | 47 of 47 ✅ | 15 of 15 ✅ |
| memory growth < 50 MB/h | ❌ not measurable (swap) | ❌ **+75 to +120 MB/h per worker** |

25. **The supervisor weighed 3.6 GB on the L4.** It's the one process that must never die, and it was the biggest. `python -m pipeline.run` imported torch at the top of the file, and torch maps the CUDA libraries in on import. Moving the helpers into a separate module wasn't enough, because the entry point still imported torch.
    *Fix:* the heavy imports (torch, ultralytics, PyAV, trackers) moved inside the functions that analyse video. **33 MB.**
26. **The Modal function process held 6.9 GB for the whole soak.** The TensorRT engine was built in-process, and torch plus the builder stayed resident: memory the six workers might need on hour 3.
    *Fix:* build the engine in a subprocess. **52 MB.**
27. **A worker restart would have overwritten that minute's counts** (found while planning, before it cost data). `INSERT OR REPLACE` meant the restarted worker's partial minute replaced the crashed one's.
    *Fix:* an upsert that adds counts and frame-weights the occupancy average, plus a flush of the unfinished minute on SIGTERM. Tested: (3, 1, 2.0 over 100 frames) + (2, 2, 4.0 over 50) = (5, 3, 2.67 over 150).
28. **Chaos crashed on its first event.** `log_event(run_dir, kind, **fields)` collided with the event's own `kind` field.
    *Fix:* the first two parameters are positional-only.
29. **The soak report printed PASS on a failed criterion.** Comparisons on numpy values return `numpy.bool_`, and `numpy.False_ is False` is false, so the failure check never fired.
    *Fix:* every verdict goes through `bool()`.
30. **"4 fps" sampling delivered 3.75 fps.** On a 15 fps sub stream, a "next sample" timer that reset from the last kept frame drifted to every 4th frame.
    *Fix:* the sampler holds the requested **average** rate: it adds the period to the schedule, re-anchors only when it's behind, and has half a frame of tolerance.
31. **The fanless MacBook Air throttles under sustained load.** Over an hour, throughput fell from ~147 to ~88 frames/s.
    *Decision:* the overnight Mac soak runs at 2 fps (60 frames/s, with headroom), to test stability. Full load is the L4's job.
32. **The first L4 smoke soak failed recovery (p95 50 s), and the pipeline wasn't the cause.** 29 of 30 cameras were back in 10–21 s after an NVR restart; one camera's **publisher** (the rig's ffmpeg) took ~45 s to re-register.
    *Fix:* `soak.py` watches the NVR's API every 2 s. Recovery is split into "camera back at the NVR" (the rig) and "pipeline analysing again" (ours, the judged part). The second smoke soak passed with p95 21 s.
33. **`modal run --detach` was cancelled two minutes in** after a DNS failure on the home connection, even though it was detached.
    *Fix:* deploy the app and `spawn()` the soak, so the run doesn't depend on this machine at all. The run folder syncs to the Volume every 10 minutes.
34. **The 4 h L4 soak failed on memory: every worker grew 75–120 MB/h** on top of ~6 GB. Everything else passed: 27 faults including 3 NVR restarts and 2 worker kills, p95 recovery 25 s, 100% of camera-minutes at 25 fps, and the supervisor never restarted. The growth came in steps with flat stretches between them, and the biggest steps followed NVR restarts (all 30 cameras reconnecting at once).
35. **The first explanation for finding 34 was wrong.** The hypothesis was that glibc's per-thread malloc arenas fragment after mass reconnects. A 1 h A/B test on the L4 restarted the NVR every ~5 min, with workers 1, 3 and 5 on `MALLOC_ARENA_MAX=2` and 0, 2 and 4 on the default, in the same container. The result: +120 vs +108 MB/h, so **no effect**. It also showed that growth is **not proportional to restarts**: 11 restarts added ~170 MB per worker, each step smaller than the one before. And each reconnect makes RSS jump 100–300 MB for a minute, most of which comes back.
    *Status: open.* Now in place: (a) every worker logs RSS once a minute, split by glibc `mallinfo2()` into malloc-in-use (a leak), malloc-free-but-held (fragmentation), not-malloc (CUDA/NVDEC/TensorRT) and Python blocks, which the soak report tabulates; (b) the next hypothesis, glibc's dynamic mmap threshold putting 691 KB frame buffers on the heap, rides along on the next L4 run (`launch_soak.py --mem-ab`, `MALLOC_MMAP_THRESHOLD_=131072`); (c) a safety net: a worker that grows 1.5 GB past its warmed-up size is restarted gracefully (about one 30 s gap for 5 cameras every ~15 h), instead of the box running out on day 3.
36. **On the Mac, the memory criterion can't be measured.** With 5–7 GB of swap, the *same* worker's fitted slope ranged from −464 to +101 MB/h between restarts. That FAIL stands in the report, but the L4 is the only reliable memory measurement.
37. **Back-to-back NVR restarts push recovery to the limit.** With the NVR restarted every 5 min, the pipeline's part of recovery took 21–31 s (p95 31 s, over the 30 s limit); in the 4 h soak it was 19–21 s. *Likely cause (untested):* after ~18 s of failed attempts the reader's backoff is near its 10 s cap, and through the proxy each attempt can also wait out the 5 s timeout. A reconnect attempt triggered when the NVR is reachable again would remove most of that.
38. **The report called a fault "not recovered" when it began 40 s before the run ended.**
    *Fix:* a fault whose camera returned less than 30 s before the end is shown as "run ended first" and not judged.
39. **A small unbounded list, found while hunting finding 34:** `run_batched` appended every batch size to a list that was never read (~1–2 MB/h). Removed; too small to explain the growth.

## Part 6: counting each person once across cameras (M3 + M7, on WILDTRACK)

Scored area of WILDTRACK, 200 s:

| | sum of per-camera counts | de-duplicated | ground truth | IDF1 |
|---|---:|---:|---:|---:|
| annotated boxes, our tracker, v1 (join whole tracks) | 1,725 | 488 | 298 | 0.60 |
| annotated boxes, our tracker, **v2 (fuse, then track)** | 1,725 | **272** | 298 | **0.94** |
| YOLO11n 640, our tracker, v2 (the real pipeline) | 1,067 | **347** | 298 | 0.65 |

40. **The rig could not test this at all.** It replays unrelated clips, so nobody ever appears on two cameras.
    *Fix:* WILDTRACK (7 overlapping cameras, person IDs shared across cameras, joint calibration), with annotated boxes as an extra input level so the matcher can be judged apart from the detector and tracker.
41. **OpenCV 5 can't read WILDTRACK's calibration files** (`FileStorage` fails an internal assertion on these OpenCV 3-era XML files).
    *Fix:* plain XML parsing. Then the check: the feet of annotated boxes land 7–12 cm (median) from the annotated floor positions, so calibration and units (the dataset is in cm) are right.
42. **The 6.8 GB download stalled silently for 15 minutes.** curl's `--retry` covers failures, not a connection that stays open and sends nothing.
    *Fix:* `--speed-limit/--speed-time` to abort stalls, then a queue of 16 MB byte-range chunks over 8 connections (a fixed 4-way split was held up by its two slowest connections).
43. **The zip stores offsets past 4 GB wrongly** (made by macOS's archiver without zip64 records), so reading single files out of it by byte range failed until each local header was checked.
    *Why bother:* annotations and calibration (a few MB) came first, so everything except the detector was built and tested before the images arrived.
44. **"Coverage" said cameras 100 m apart overlap.** Floor far beyond the site projects just above every camera's horizon, inside the image.
    *Fix:* a floor cell also needs ≥ 7 px per metre. The first threshold (25 px/m) was too strict: it dropped a real overlap (cameras 2 and 4 share 1,092 person-frames). 7 px/m is where the farthest 1% of annotated people stand.
45. **Joining whole per-camera tracks (v1) counted 532 people for 313.** With annotated IDs it was fine (284, IDF1 0.97); with our ByteTrack it fell apart. Two causes, measured:
    - at 2 fps, a person is broken into pieces of median length 3 frames, too short to collect matching votes. Pooling votes per group and stitching pieces back together helped, but not enough;
    - **51% of tracks switch from one person to another at some point** (20% of all points sit on the wrong person). One switched track welds two people into one group, and the "can't be the same person" rules then keep both people's other views out. A 2 s lost-track buffer cut the pieces but made switches worse (59%).
    *Fix:* v2 treats per-camera IDs as hints. Every 0.5 s it clusters all cameras' floor points into people (one point per camera, everyone within 1 m), then tracks the clusters on the floor. First result (whole area, 1 m gate): 302 for 313, IDF1 0.93, MODA 0.97, 2–7 ms per step for 7 cameras.
46. **A count can be right for the wrong reasons.** Tuning the gap-matching gate, the tightest gate gave exactly the right count (191 for 191) and a *worse* IDF1: wrong joins and missed joins cancelled out.
    *Rule since:* tune and judge on identity (IDF1), and report counts next to it.
47. **Blind spots were being scored as matching errors.** In the gap test one camera sees only 39% of its strip; people standing in the rest were "missed" by the matcher.
    *Fix:* ground truth counts a person only where the strip's camera could see them. Coverage is a separate, real problem (camera placement), not the matcher's.
48. **With YOLO, 28.5% of detections inside the counted area matched no annotated person.** Drawn on a frame, they were people standing just *outside* the annotated grid, seen by a camera with about a metre of floor error at that distance, so they projected inside. Unlabelled on purpose, scored as phantoms.
    *Fix:* score ground truth and predictions alike in the area shrunk by 1 m; the matcher still sees everything.
49. **My guess about the large floor errors was wrong.** I expected occlusion (box ends at the knees). Measured: boxes with > 1 m error end ~5 px from the annotated bottom. The cause is distance: below 10 px per metre (17% of views), a few pixels are metres of floor, p90 error ~3 m. `FloorMap.sigma()` now gives each point its own uncertainty from the camera geometry. Weighting views by it did not beat the plain average on WILDTRACK, so it is off by default and reported as such.
50. **YOLO at 1280 counted worse than at 640 (+59% vs +16%),** although it found more people per camera. The extra people are the small, far ones: exactly the views with the largest floor error, which fail to merge with their nearer views and break floor tracks.
51. **Off-the-shelf ReID barely moved gap matching** (IDF1 0.807 → 0.806 with annotated boxes). Measured why: same-person distances across cameras (median 0.38) overlap different-person ones (median 0.58); the nearest other-camera track is the right person 60% of the time. Place and time already narrow each gap to a few candidates, and ReID only changes ~10 joins. Next: fine-tune on site footage, using overlap tracks as free same-person pairs.
52. **Two leaks in a matcher meant to run for days, caught in review before any long run:** global ID numbers were assigned as "number of tracks + 1", so after forgetting old tracks a new person could reuse an old ID; and appearance embeddings waiting for a track that never reached the floor were kept forever.
    *Fix:* a counter for IDs; held embeddings expire with the rest. Checked: 100 minutes of data through the matcher, Python heap flat at 1.5–1.7 MB.

## What I'd do next

- **Explain and fix the L4 memory growth (finding 35):** the instrumentation and the next A/B are ready to ride along on the next L4 run.
- **DeepStream version of G:** one process, NVDEC frames stay on the GPU (nvstreammux → nvinfer TensorRT → nvtracker), to remove the per-worker CUDA contexts and the GPU→CPU→GPU copies. Then compare it with G on the same L4.
- **Faster mass reconnects (finding 37):** retry as soon as the NVR answers again, instead of waiting out the backoff.
- **Accuracy against ground truth** (main-640 vs main-1280 vs sub-640) before choosing what to deploy.
- **A true 72-hour run** (~$125 of L4 time at full load) once memory is flat.
- **Close the M7 gap at the detector level** (+16% now): run the WILDTRACK replay at 5 fps from the original videos, try a larger detector for far people, and tune the matcher per site from a short labelled sample.
- **M7 on indoor footage:** MMPTrack (retail/lobby/office, by request), and a real building's clicked-point calibration; check the matcher's per-camera residuals to catch a camera that was knocked out of position.
