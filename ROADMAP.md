# Roadmap: 4 → 30 live CCTV streams on one GPU box

A step-by-step plan to build a portfolio project that does what the FloorSense JD describes:
**RTSP in → GPU decode → detect → track → floor plan in metres → one visitor across cameras → report every 15 min**,
scaled to 30 cameras, running 72 h without a restart, with your own replay rig, load tests and dashboards.

The application asks for *"a system you built that handled live video … and what broke first."*
So the project is built around **reproducing their exact problem** (pipeline falls behind at ~8 streams while the GPU is idle),
**measuring it**, **fixing it**, and **writing up what broke, in order**.

---

## How to use this

- Each phase has **Learn** (read and watch), **Build** (a milestone) and **Done when** (proof you can show).
- Instrument from day one. Every milestone ends with a number, a chart or a screenshot. That evidence is your application.
- Rough pace: ~10–12 weeks part-time for everything. **Fast track (~4 weeks): M1, M2, M4, M5, M6 plus a 24 h soak.** That already tells the "what broke first" story. Apply then, and keep building.

### Hardware you need
- Your Mac is fine for writing code. You need an **NVIDIA GPU** for NVDEC and TensorRT. Rent one by the hour: an **L4** is the closest thing to an on-site edge box, and a **T4** is the cheapest that's still useful.
- Before you rent, check the GPU's NVDEC engine count and codec support in the [Video Encode/Decode GPU Support Matrix](https://developer.nvidia.com/video-encode-and-decode-gpu-support-matrix-new).
- In Docker, set `NVIDIA_DRIVER_CAPABILITIES=compute,utility,video`. Without `video`, hardware decode silently isn't available. Check it on day one with `ffmpeg -hwaccel cuda …` and `nvidia-smi dmon` (watch the `dec` column).

### Footage and datasets (replayed as "cameras")
| Dataset | Why |
|---|---|
| [WILDTRACK](https://www.epfl.ch/labs/cvlab/data/data-wildtrack/) ([paper](https://arxiv.org/abs/1707.09299)) | 7 overlapping cameras, accurate joint calibration. Ideal for cross-camera overlap and the floor plane. |
| [MMPTrack](https://arxiv.org/abs/2111.15157) | Retail, lobby, office, cafe and industry scenes, 4–6 overlapping cameras each. Closest to a real building. |
| [AI City Challenge](https://www.aicitychallenge.org/) Track 1 ([2023](https://arxiv.org/abs/2304.07500), [2024](https://arxiv.org/abs/2404.09432)) | Large synthetic indoor multi-camera people tracking with camera matrices. Closest to their trial ("simulated building with eight live cameras"). |
| [MOTChallenge](https://motchallenge.net/) MOT17/MOT20 | Single-camera tracking accuracy. |

---

## Phase 1: Video and streaming fundamentals → **M1: replay rig**

> 📗 **Detailed step-by-step guide, with the reason for every step: [docs/M1_replay_rig.md](docs/M1_replay_rig.md)**

**Learn**
- 📘 [Digital video introduction](https://github.com/leandromoreira/digital_video_introduction): codecs, frames and compression. Start here.
- 📘 [AWS: Back to basics, GOPs explained](https://aws.amazon.com/blogs/media/part-1-back-to-basics-gops-explained/): keyframes and GOP length. This matters for reconnects and seeking.
- 📘 [FFmpeg libav tutorial](https://github.com/leandromoreira/ffmpeg-libav-tutorial): containers, demuxing and decoding, with real code.
- 📘 [Wowza: RTSP explained](https://www.wowza.com/blog/rtsp-the-real-time-streaming-protocol-explained) and [The many ways to stream video using RTP and RTSP](https://www.cardinalpeak.com/blog/the-many-ways-to-stream-video-using-rtp-and-rtsp): RTSP control vs RTP media, and UDP vs TCP-interleaved.
- 📘 [Hikvision RTSP URL guide](https://us-legacy.hikvision.com/sites/default/files/tb/tb_rtsp_and_http_urls_120915us.pdf): `/Streaming/Channels/101` is the main stream and `102` is the sub stream. Real NVRs give you both.
- 🛠 [MediaMTX](https://github.com/bluenviron/mediamtx): the RTSP server for your rig. Also see [Intel's simulated-RTSP guide](https://docs.openedgeplatform.intel.com/2026.2/edge-ai-suites/live-video-captioning/get-started/simulated-rtsp-stream-guide.html).

**Build: M1, replay rig** (the JD literally asks for "replay rigs")
- [ ] Re-encode dataset clips once so they look like cameras: H.264, fixed GOP, a 1080p "main" plus a low-res "sub" version, 2–4 Mbit/s.
- [ ] Publish each clip in a loop: `ffmpeg -re -stream_loop -1 -i camNN.mp4 -c copy -f rtsp rtsp://localhost:8554/camNN`
- [ ] Script `rig up N` / `rig down` / `rig kill camNN` / `rig restore camNN` for 1–32 cameras.
- [ ] Add network chaos with [tc-netem](https://man7.org/linux/man-pages/man8/tc-netem.8.html): loss, delay, bandwidth caps and link-down. See the [Baeldung guide](https://www.baeldung.com/linux/network-failures-simulation).

**Done when:** `rig up 30` gives 30 streams; `ffprobe` passes on each; you know the per-stream and total bitrate; you can kill or restore any camera.

---

## Phase 2: Single-camera analytics → **M2: the naive baseline that breaks**

> 📗 **Built and measured. Guide: [docs/M2_pipeline_and_load_test.md](docs/M2_pipeline_and_load_test.md). Results: [WHAT_BROKE.md](WHAT_BROKE.md), [results/SUMMARY.md](results/SUMMARY.md)**

**Learn**
- 📘 [Supervision: count objects crossing a line](https://supervision.roboflow.com/latest/notebooks/count-objects-crossing-the-line/) and [count in zone](https://supervision.roboflow.com/0.28.0/how_to/count_in_zone/) ([repo](https://github.com/roboflow/supervision))
- 📘 [Roboflow: retail people analytics with ByteTrack](https://blog.roboflow.com/retail-people-analytics-with-bytetrack/) and [dwell time and zone analytics](https://blog.roboflow.com/dwell-time-and-zone-analytics/): footfall, queues and dwell. This is FloorSense's product.
- 🎥 [Traffic Analysis with YOLOv8 and ByteTrack (Roboflow)](https://www.classcentral.com/classroom/youtube-traffic-analysis-with-yolov8-and-bytetrack-vehicle-detection-and-tracking-207025): zones, tracking and flow, end to end.
- 📄 [ByteTrack paper](https://arxiv.org/abs/2110.06864) ([code](https://github.com/ifzhang/ByteTrack)). Read sections 1–3 to understand why low-score boxes matter under occlusion.

**Build: M2, naive pipeline** (on purpose: this reproduces their problem)
- [ ] One process per camera: OpenCV/FFmpeg **CPU decode** → YOLO person detector (PyTorch) → ByteTrack → line counter and zone occupancy.
- [ ] Log per camera: frames received, frames processed, end-to-end lag, CPU %, GPU % and GPU memory.
- [ ] Scale 1 → 4 → 8 → 12 streams. Find the point where lag starts growing without bound.

**Done when:** you have a chart of *processed fps per stream vs number of streams*, with GPU utilisation drawn on top, plus a first entry in `WHAT_BROKE.md`: what broke, at how many streams, and the evidence.

---

## Phase 3: Floor plan in metres → **M3: pixels to floor**

**Learn**
- 📘 [OpenCV: basic concepts of the homography, with code](https://docs.opencv.org/4.x/d9/dab/tutorial_homography.html)
- 📘 [Roboflow: estimate speed with computer vision](https://blog.roboflow.com/estimate-speed-computer-vision/): the `ViewTransformer` pattern, pixel → real-world plane.
- 🎥 [First Principles of Computer Vision (Shree Nayar, Columbia)](https://fpcv.cs.columbia.edu/): the camera model and [calibration](https://cave.cs.columbia.edu/Statics/monographs/Camera%20Calibration%20FPCV-4-1.pdf) lectures.
- 📄 [WILDTRACK paper](https://arxiv.org/abs/1707.09299): how a real multi-camera calibration is done and checked.

**Build: M3**
- [ ] For each camera, pick 4+ floor points ↔ floor-plan coordinates in metres → homography.
- [ ] Project the **feet point** (bottom-centre of each box), not the box centre, onto the plan.
- [ ] Draw per-camera tracks and an occupancy heatmap on one floor-plan image.
- [ ] Measure error against known distances. On WILDTRACK, compare with ground-truth positions.

**Done when:** you can report reprojection error per camera (in cm) and show the heatmap on the floor plan.

📗 Done together with M7: [docs/M3_M7_cross_camera.md](docs/M3_M7_cross_camera.md) (Step 1).

---

## Phase 4: Make the GPU do the work → **M4: profile, then fix**

> 📗 **Done on a Modal L4: 30 cameras at 25 fps. Guide: [docs/M4_gpu_on_modal.md](docs/M4_gpu_on_modal.md). Results: [results/gpu-L4/SUMMARY.md](results/gpu-L4/SUMMARY.md)**

**Learn**
- 🎥 [Intro to NVIDIA Nsight Systems](https://www.youtube.com/watch?v=dUDGO66IadU) and [Performance Analysis with the Nsight Systems Timeline](https://www.youtube.com/watch?v=TGChXcFm-Yo)
- 📘 [Nsight Systems User Guide](https://docs.nvidia.com/nsight-systems/UserGuide): use `nsys profile --trace=cuda,nvtx,osrt` with NVTX ranges around decode, preprocess, infer and track.
- 📘 [NVIDIA Video Codec SDK](https://developer.nvidia.com/video-codec-sdk) and [PyNvVideoCodec](https://developer.nvidia.com/pynvvideocodec) ([programming guide](https://docs.nvidia.com/video-technologies/pynvvideocodec/pynvc-api-prog-guide/latest/using_pynvvideocodec_apis.html)): NVDEC from Python.
- 📘 [Ultralytics: TensorRT export](https://docs.ultralytics.com/integrations/tensorrt) and [INT8 entropy calibration](https://www.ultralytics.com/blog/yolo-tensorrt-int8-entropy-calibration). Start with FP16 and only go to INT8 if FP16 misses the budget.
- 📘 [Triton: dynamic batching and concurrent model execution](https://docs.nvidia.com/deeplearning/triton-inference-server/user-guide/docs/tutorials/Conceptual_Guide/Part_2-improving_resource_utilization/README.html)
- 📘 [How Fyma scaled with DeepStream](https://developer.nvidia.com/blog/unlocking-a-simple-extensible-and-performant-video-pipeline-at-fyma-with-nvidia-deepstream): a real case of a per-stream model copy limiting cameras per GPU.

**Build: M4**
- [ ] Profile M2 with `nsys`. Explain *why* the GPU is idle. Usual suspects: CPU decode, GIL contention, batch=1 per camera, numpy preprocessing, host↔device copies, synchronous inference.
- [ ] Fix one thing at a time and re-measure after each: NVDEC decode → keep frames on the GPU → **batch frames from all cameras into one TensorRT engine call** → FP16 → detect at a lower fps (5–10 fps is usually enough for counting) → use the sub stream for detection.

**Done when:** you have before/after Nsight screenshots, a table of *max sustainable streams* after each fix, and `nvidia-smi dmon` showing the `dec` and `sm` columns actually busy.

---

## Phase 5: Production pipeline on DeepStream/GStreamer → **M5: scale to 30**

**Learn**
- 📘 [GStreamer tutorials](https://gstreamer.freedesktop.org/documentation/tutorials/index.html): [concepts](https://gstreamer.freedesktop.org/documentation/tutorials/basic/concepts.html), [hello world](https://gstreamer.freedesktop.org/documentation/tutorials/basic/hello-world.html) and [appsink/appsrc](https://gstreamer.freedesktop.org/documentation/tutorials/basic/short-cutting-the-pipeline.html)
- 🎥 [GStreamer: 5 key pipeline concepts](https://www.youtube.com/watch?v=bFS8SCZbX14) and the [GStreamer 101 playlist](https://www.youtube.com/playlist?list=PLoZuSIyZ0v0Wj6TNoohgC57rQqERmQnJT)
- 🎓 NVIDIA DLI, free and self-paced: **"Building Video AI Applications at the Edge on Jetson Nano"** (8 h, DeepStream + TensorRT + Python). Find it in the [DLI self-paced catalog](https://www.nvidia.com/en-us/training/online/); also see [NVIDIA's announcement of the free IVA course](https://developer.nvidia.com/blog/free-self-paced-online-course-for-intelligent-video-analytics-now-available/).
- 📘 [DeepStream Python sample apps](https://docs.nvidia.com/metropolis/deepstream/dev-guide/text/DS_Python_Sample_Apps.html) ([repo](https://github.com/NVIDIA-AI-IOT/deepstream_python_apps)): start with `deepstream-test3` (multi-source) and `deepstream-rtsp-in-rtsp-out`.
  - ⚠️ In DeepStream 9.x the Python bindings page is marked **(Deprecated)**. NVIDIA's documented Python path is [Service Maker for Python](https://docs.nvidia.com/metropolis/deepstream/9.1/text/DS_service_maker_python.html). Check which one your DeepStream version expects before you invest.
- 🎥 [Processing multiple RTSP streams with a DeepStream pipeline](https://www.youtube.com/watch?v=04q2Az4zP7A) and [Ultralytics YOLO + DeepStream multi-stream](https://www.youtube.com/watch?v=wWmXKIteRLA)
- 🎥 [DeepStream technical deep dive: multi-object tracker](https://www.youtube.com/watch?v=4nV-GtqggEw), plus the [Gst-nvtracker docs](https://docs.nvidia.com/metropolis/deepstream/9.1/text/DS_plugin_gst-nvtracker.html) (NvDCF, NvDeepSORT with ReID)
- 📘 [Gst-nvdsanalytics](https://docs.nvidia.com/metropolis/deepstream/9.1/text/DS_plugin_gst-nvdsanalytics.html): line crossing, ROI, overcrowding and direction, built in.
- 📘 [Managing video streams at runtime](https://developer.nvidia.com/blog/managing-video-streams-in-runtime-with-the-deepstream-sdk/) and [nvmultiurisrcbin](https://docs.nvidia.com/deepstream/text/DS_plugin_gst-nvmultiurisrcbin): add and remove cameras without restarting.
- 📘 [DeepStream performance guide](https://docs.nvidia.com/metropolis/deepstream/dev-guide/text/DS_Performance.html) and [NVIDIA: multi-camera large-scale IVA with DeepStream](https://developer.nvidia.com/blog/multi-camera-large-scale-iva-deepstream-sdk)
- 💬 [Forum: one shared pipeline vs one pipeline per camera](https://forums.developer.nvidia.com/t/large-number-of-rtsp-streams-nvstreammux-or-separate-pipeline-per-camera/229269)
- 🧭 Reference architectures worth reading: [Savant](https://github.com/insight-platform/Savant) (a Python framework on DeepStream) and [Frigate NVR](https://docs.frigate.video/configuration/hardware_acceleration_video) with [go2rtc](https://github.com/AlexxIT/go2rtc) (one RTSP connection per camera, restreamed; record on the main stream, detect on the sub stream).

**Build: M5**
- [ ] `nvurisrcbin`/`nvmultiurisrcbin` × N → `nvstreammux` (batch = N) → `nvinfer` (your TensorRT YOLO) → `nvtracker` → `nvdsanalytics` → a probe that emits per-object metadata (floor x/y in metres, track id, camera, timestamp) to a local queue or DB.
- [ ] Load-test harness: step 4 → 8 → 16 → 24 → 30 → 40 streams, hold each step for 10 min, record everything.

**Done when:** you have a **capacity curve** (streams vs per-stream fps, lag, GPU SM %, NVDEC %, GPU memory, CPU %) and 30 streams sustained for 1 h with no growing queues.

---

## Phase 6: Observability → **M6: a dashboard that shows where frames go missing**

> 📗 **Built (with M9): per-camera frame funnel in Grafana. Guide: [docs/M6_M9_reliability.md](docs/M6_M9_reliability.md). Screenshot: [results/dashboard/](results/dashboard/frame-funnel-mac-1h.png)**

Start this alongside M2. It's listed here so it gets its own milestone.

**Learn**
- 📘 [Prometheus client_python](https://github.com/prometheus/client_python): Counters, Gauges, Histograms and labels per camera.
- 📘 [DCGM exporter](https://github.com/NVIDIA/dcgm-exporter) and [Grafana DCGM dashboard 12239](https://grafana.com/grafana/dashboards/12239): GPU telemetry.

**Build: M6, the "frame funnel" per camera**
- [ ] Counters at every stage: RTP packets / frames received → decoded → batched → inferred → tracked → published, plus **drop counters with a reason label** (decode error, mux timeout, queue full, late frame).
- [ ] Histograms: capture→publish latency per camera. Gauges: queue depths, reconnect count, last-frame age.
- [ ] One Grafana board: a funnel per camera, GPU from DCGM, and host CPU, RAM and network.

**Done when:** you break a camera on purpose with netem and can point to the exact stage on the dashboard where its frames disappear.

---

## Phase 7: One visitor, many cameras → **M7: cross-camera de-duplication**

**Learn**
- 📘 [NVIDIA Metropolis multi-camera tracking workflow](https://developer.nvidia.com/blog/optimize-processes-for-large-spaces-with-the-multi-camera-tracking-workflow) and [Simplifying camera calibration for multi-camera tracking](https://developer.nvidia.com/blog/simplifying-camera-calibration-to-enhance-ai-powered-multi-camera-tracking)
- 📘 [DeepStream Multi-View 3D Tracking (MV3DT)](https://docs.nvidia.com/metropolis/deepstream/9.1/text/DS_MV3DT.html): calibrated cameras negotiate global IDs over MQTT. Read it for the design even if you don't use it.
- 📄 [AI City 2023 Track 1 winner: multi-camera people tracking with realistic and synthetic knowledge](https://openaccess.thecvf.com/content/CVPR2023W/AICity/papers/Nguyen_Multi-Camera_People_Tracking_With_Mixture_of_Realistic_and_Synthetic_Knowledge_CVPRW_2023_paper.pdf)
- 📄 [STAC: spatio-temporal associations for cross-camera analytics under bandwidth limits](https://arxiv.org/abs/2401.15288): OSNet + spatio-temporal matching. Very close to this job.
- 📄 [GMT: global association for multi-target multi-camera tracking](https://arxiv.org/abs/2407.01007): why two-step pipelines fail on fragments and false positives.
- 📄 [Microsoft Research: scaling video analytics to large camera deployments](https://www.microsoft.com/en-us/research/?p=561378): use cross-camera correlation to cut compute.
- 📄 Survey for the big picture: [Multi-camera connected vision systems (2025)](https://arxiv.org/abs/2510.09731)
- 🛠 [torchreid / OSNet](https://github.com/KaiyangZhou/deep-person-reid) ([paper](https://arxiv.org/abs/1910.10093)) and [BoxMOT](https://github.com/mikel-brostrom/boxmot) (BoT-SORT, StrongSORT, ReID models, TensorRT export)

**Build: M7**
- [ ] **Overlapping views:** in floor coordinates, same place + same time ⇒ same person. Use distance gating + Hungarian assignment between cameras that share floor area.
- [ ] **Gaps between cameras:** a camera-topology graph (which exit leads to which entrance, with a transit-time window) + ReID embeddings computed on **a few good crops per track, not every frame** → match on exit and entry.
- [ ] Decide what's real-time and what's batched: local tracking runs live; ReID matching runs in micro-batches; the global ID is final only after the gap window closes.

**Done when:** you have a table on WILDTRACK, MMPTrack or AI City data: *sum of per-camera counts* vs *your de-duplicated count* vs *ground truth*, plus IDF1/HOTA if you can compute it.

📗 Guide and results: [docs/M3_M7_cross_camera.md](docs/M3_M7_cross_camera.md), [results/m7-wildtrack/](results/m7-wildtrack/RESULTS.md).

---

## Phase 8: Reports every 15 minutes → **M8**

**Learn**
- 📘 [TimescaleDB continuous aggregates](https://www.tigerdata.com/docs/use-timescale/latest/continuous-aggregates/create-a-continuous-aggregate): `time_bucket('15 minutes', ts)`. Watch for refresh-policy and offset gaps.

**Build: M8**
- [ ] An events table: `ts, camera, local_track_id, global_id, x_m, y_m, zone`.
- [ ] A 15-min rollup: footfall per entrance, unique visitors, occupancy per zone, queue length and wait time, dwell.
- [ ] Handle late data: cross-camera matches can finalise after the bucket closes, so add a watermark and re-publish corrected buckets.

**Done when:** a JSON or HTML report appears every 15 min, and its numbers match ground truth within a stated error.

---

## Phase 9: 72 hours without a restart → **M9: chaos + soak**

> 📗 **Built: supervisor, seeded chaos, soak report. Ran 12 h on the Mac (79 faults) and 4 h on an L4 at full load (27 faults): everything passed except memory (open; [WHAT_BROKE Part 5](WHAT_BROKE.md)). Guide: [docs/M6_M9_reliability.md](docs/M6_M9_reliability.md)**

**Learn**
- 💬 Known failure modes, so you design around them: [nvurisrcbin stuck in an infinite reconnect loop (DS 7.1)](https://forums.developer.nvidia.com/t/deepstream-7-1-nvurisrcbin-fails-to-recover-from-rtsp-disconnection-and-enters-infinite-reconnection-loop/379718) and [reconnect takes longer than the configured interval](https://forums.developer.nvidia.com/t/actual-rtsp-reconnect-duration-is-longer-than-rtsp-reconnect-interval/299977). Don't trust built-in reconnect alone; add your own watchdog.
- 📘 [Debugging memory with memray](https://pydantic.dev/articles/debugging-memory-with-memray-and-ai) ([memray](https://github.com/bloomberg/memray), [py-spy](https://github.com/benfred/py-spy)) for leaks that only show after hours.

**Build: M9**
- [ ] Per-camera watchdog: if the last-frame timestamp stops advancing, restart **that source only**, never the whole pipeline.
- [ ] Scheduled chaos during the soak: a camera vanishes for 30 s and for 10 min; 1–5 % packet loss; the "NVR reboots" so every camera drops at once; the uplink gets throttled; the disk fills up.
- [ ] A 72 h run with 30 streams. Track RSS, GPU memory, file descriptors, reconnect counts and recovery time.

**Done when:** a 72 h Grafana screenshot shows flat memory and GPU memory, every outage recovered within N seconds, and zero full-pipeline restarts.

---

## Phase 10: The network and the bill → **M10: cost sheet + privacy**

> 📗 **Built: guide [docs/M10_network_and_cost.md](docs/M10_network_and_cost.md), sheet [results/cost/COST.md](results/cost/COST.md) (`scripts/cost_model.py`)**

**Learn**
- 📄 [Edge video analytics survey](https://arxiv.org/abs/2211.15751) and [Croesus: edge-cloud multi-stage video analytics](https://arxiv.org/abs/2201.00063)
- 📘 [Edge vs cloud video analytics](https://www.forasoft.com/learn/video-surveillance/articles-vms/edge-vs-cloud-video-analytics): the three deployment tiers.
- 📘 Cloud pricing pages for storage and egress, such as [AWS S3 pricing](https://aws.amazon.com/s3/pricing/). Use real numbers, not guesses.
- 📘 Privacy: [IAPP: operational impacts of India's DPDPA](https://iapp.org/resources/article/operational-impacts-of-indias-dpdpa-part1) and [Linklaters: data protection in India](https://www.linklaters.com/Insights/Data-Protected/Data-Protected---India). They also operate in Thailand (PDPA) and the UAE, so note the differences.

**Start from the JD's numbers**
- 650 GB/day ≈ **60 Mbit/s average** (60 Mbit/s × 86,400 s ÷ 8 ≈ 648 GB). Peak is 120 Mbit/s, which is **more than the 100 Mbit/s uplink**. Raw video can't all go to the cloud.
- Decode budget: 30 cameras × your analysis fps. Main stream vs sub stream changes this by a large factor, so measure both on your GPU.

**Build: M10**
- [ ] A spreadsheet: bitrate per camera (main and sub), decode load, GPU headroom, storage per day, uplink use, on-site box cost vs cloud GPU cost per month.
- [ ] Decide the three tiers: what runs **live** (decode, detect, track, counts), what **waits** (ReID matching, 15-min rollups, re-processing for audits, model updates), and what **never leaves the building** (raw video, crops, ReID embeddings). Only metadata goes up, plus blurred clips on an alert.
- [ ] A privacy design: no face recognition, short-lived per-site embeddings, retention limits, and face blur on anything that leaves the site.

**Done when:** you can answer their three-line question with numbers behind each line.

---

## Phase 11: Package and apply

- [ ] A public repo: README, architecture diagram, `rig/`, `pipeline/`, `dashboards/`, `loadtest/`, `WHAT_BROKE.md`.
- [ ] **`WHAT_BROKE.md`**: an ordered list of bottlenecks (e.g. CPU decode → per-camera batch=1 → host copies → tracker CPU → reconnect storms → memory growth at hour N). Give evidence and the fix for each. This is the core of the application.
- [ ] A 3–5 min demo video: rig up 30, the dashboard, chaos, recovery, the floor-plan heatmap, the 15-min report.
- [ ] An "AI-native" note: how you used coding agents to build the rig, load tests and dashboards, and **how you verified their output**. Read [Claude Code best practices](https://www.anthropic.com/engineering/claude-code-best-practices) and the [current docs](https://code.claude.com/docs/en/best-practices).
- [ ] Trial prep: their trial is 8 live cameras on a simulated building. Rehearse by replaying AI City synthetic footage through your rig as 8 RTSP cameras and running your whole toolkit against it.

---

## Milestone checklist

| # | Milestone | Proof |
|---|---|---|
| M1 | Replay rig (30 RTSP cams + chaos) | `rig up 30`, ffprobe all, netem chaos |
| M2 | Naive pipeline that breaks | fps-vs-streams chart, first WHAT_BROKE entry |
| M3 | Floor plan in metres | heatmap + reprojection error (cm) |
| M4 | Profile → GPU decode + batched TensorRT | before/after Nsight, max-streams table |
| M5 | DeepStream pipeline at 30 streams | capacity curve, 1 h stable |
| M6 | Frame-funnel dashboard | induced drop visible at the exact stage |
| M7 | Cross-camera de-dup | naive vs de-dup vs ground-truth counts |
| M8 | 15-min reports | report matches ground truth ± error |
| M9 | 72 h soak with chaos | flat memory, recovery times, 0 full restarts |
| M10 | Network + cost + privacy | cost sheet + three-line answer |
