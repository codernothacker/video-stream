# Soak: L4-4h

**FAIL**: 4.01 h, 30 cameras, config `g25` (main stream, target 25 fps), 27 chaos faults, started 2026-12-14 23:10:26.

| criterion | result | detail |
|---|---|---|
| Supervisor never restarted | ✅ pass | 1 start(s), died: False |
| Every fault recovered: pipeline back ≤ 30 s (p95) after the camera was | ✅ pass | 26/26 recovered, p95 25 s (1 cut off by the end of the run, not judged) |
| ≥ 99% camera-minutes at ≥ 90% of target outside faults | ✅ pass | 100.00% of 6768 camera-minutes |
| Memory growth < 50 MB/h (processes alive ≥ 1 h) | ❌ FAIL | worst +120.6 MB/h |
| Every 15-min bucket has every camera | ✅ pass | 15/15 buckets complete |

![per-camera fps](heatmap.png)

![memory](memory.png)

Worker restarts by reason: {'exited': 2}

## Faults and recovery

| time | fault | cameras | camera back at NVR (after fault end) | pipeline analysing (after camera back) | end to end | frames lost |
|---|---|---:|---:|---:|---:|---:|
| 23:15:34 | camera 5 flapped 3 times | 1 | 0 s | 5 s | 5 s | 1357 |
| 23:23:31 | camera 14 offline 40.5s | 1 | 2 s | 11 s | 13 s | 1121 |
| 23:30:33 | NVR down 21.3s | 30 | 4 s | 21 s | 25 s | 21706 |
| 23:40:42 | camera 19 link frozen 57.9s | 1 | 0 s | 14 s | 14 s | 1558 |
| 23:49:58 | camera 8 flapped 3 times | 1 | 0 s | 0 s | 0 s | 713 |
| 00:00:15 | camera 19 offline 115.7s | 1 | 1 s | 12 s | 13 s | 3074 |
| 00:08:56 | camera 23 offline 39.4s | 1 | 1 s | 13 s | 14 s | 1190 |
| 00:15:50 | camera 22 offline 109.8s | 1 | 2 s | 13 s | 15 s | 3029 |
| 00:26:47 | NVR down 19.1s | 30 | 3 s | 19 s | 20 s | 20717 |
| 00:34:18 | camera 23 link capped at 300 KB/s for 60.0s | 1 | 0 s | 2 s | 2 s | 785 |
| 00:41:38 | camera 16 flapped 3 times | 1 | 0 s | 5 s | 5 s | 967 |
| 00:51:53 | camera 16 offline 93.3s | 1 | 2 s | 12 s | 14 s | 2577 |
| 01:03:17 | camera 18 offline 116.0s | 1 | 1 s | 7 s | 7 s | 2962 |
| 01:14:43 | camera 23 flapped 3 times | 1 | 0 s | 2 s | 2 s | 1018 |
| 01:24:31 | camera 24 offline 135.2s | 1 | 2 s | 7 s | 9 s | 3466 |
| 01:35:22 | worker 3 SIGKILLed | 5 | 0 s | 27 s | 27 s | 2808 |
| 01:42:30 | camera 22 flapped 3 times | 1 | 0 s | 7 s | 7 s | 1167 |
| 01:50:48 | camera 13 link capped at 300 KB/s for 60.0s | 1 | 0 s | 3 s | 3 s | 934 |
| 02:01:18 | camera 15 offline 90.2s | 1 | 0 s | 8 s | 9 s | 2374 |
| 02:09:55 | camera 14 offline 159.6s | 1 | 1 s | 6 s | 7 s | 4015 |
| 02:19:42 | camera 12 flapped 3 times | 1 | 0 s | 3 s | 3 s | 1039 |
| 02:26:47 | camera 6 link capped at 300 KB/s for 60.0s | 1 | 0 s | 5 s | 5 s | 870 |
| 02:33:48 | NVR down 22.2s | 30 | 2 s | 21 s | 23 s | 24894 |
| 02:41:27 | camera 28 offline 107.3s | 1 | 2 s | 8 s | 9 s | 2694 |
| 02:51:42 | camera 2 link capped at 300 KB/s for 60.0s | 1 | 0 s | 5 s | 5 s | 840 |
| 03:02:12 | worker 4 SIGKILLed | 5 | 0 s | 27 s | 27 s | 2819 |
| 03:09:46 | camera 4 flapped 3 times | 1 | 0 s | run ended first | — | — |

## Memory growth (linear fit, MB per hour)

| process | pid | extra env | lived (h) | MB/h | first RSS MB | last RSS MB |
|---|---:|---|---:|---:|---:|---:|
| supervisor | 2224 | — | 3.75 | -0.0 | 10 | 34 |
| worker0 | 2233 | — | 3.74 | +76.6 | 6025 | 6394 |
| worker1 | 2234 | — | 3.74 | +74.5 | 6022 | 6392 |
| worker2 | 2235 | — | 3.74 | +82.6 | 6022 | 6403 |
| worker3 | 2236 | — | 2.15 | +109.3 | 6021 | 6283 |
| worker3 | 16933 | — | 1.33 | +120.6 | 3797 | 6169 |
| worker4 | 2237 | — | 3.60 | +100.8 | 6026 | 6427 |
| worker4 | 24887 | — | 0.13 | +5899.9 | 3511 | 6026 |
| worker5 | 2238 | — | 3.74 | +78.4 | 6020 | 6397 |

GPU memory: start 9 MB, end 12300 MB.
Swap used: min 0 MB, max 0 MB (memory pressure on the host skews results).

Camera back = when the NVR had the camera's stream again (2 s resolution), i.e. the rig's part. Pipeline analysing = from then until the camera is analysed at ≥ 50% of target (5 s resolution): the part the pipeline owns, and the one the criterion judges. Recovery measured to ≥ 50% of target. Frames lost = target × (fault + recovery time) − frames actually analysed. First 180 s excluded.
