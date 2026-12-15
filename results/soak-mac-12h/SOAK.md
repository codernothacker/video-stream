# Soak: mac-12h

**FAIL**: 12.00 h, 30 cameras, config `sub2` (sub stream, target 2 fps), 79 chaos faults, started 2026-12-14 23:05:04.

| criterion | result | detail |
|---|---|---|
| Supervisor never restarted | ✅ pass | 1 start(s), died: False |
| Every fault recovered: pipeline back ≤ 30 s (p95) after the camera was | ✅ pass | 79/79 recovered, p95 23 s |
| ≥ 99% camera-minutes at ≥ 90% of target outside faults | ✅ pass | 99.81% of 20265 camera-minutes |
| Memory growth < 50 MB/h (processes alive ≥ 1 h) | ❌ FAIL | worst +100.6 MB/h |
| Every 15-min bucket has every camera | ✅ pass | 47/47 buckets complete |

![per-camera fps](heatmap.png)

![memory](memory.png)

Worker restarts by reason: {'exited': 9}

## Faults and recovery

| time | fault | cameras | camera back at NVR (after fault end) | pipeline analysing (after camera back) | end to end | frames lost |
|---|---|---:|---:|---:|---:|---:|
| 23:10:12 | camera 5 flapped 3 times | 1 | 0 s | 3 s | 3 s | 86 |
| 23:18:09 | camera 14 offline 40.5s | 1 | 1 s | 10 s | 11 s | 83 |
| 23:25:11 | NVR down 21.3s | 30 | 3 s | 20 s | 23 s | 1747 |
| 23:35:20 | camera 19 link frozen 57.9s | 1 | 0 s | 9 s | 9 s | 115 |
| 23:44:37 | camera 8 flapped 3 times | 1 | 0 s | 4 s | 4 s | 43 |
| 23:54:54 | camera 19 offline 115.7s | 1 | 0 s | 8 s | 9 s | 239 |
| 00:03:35 | camera 23 offline 39.4s | 1 | 1 s | 13 s | 14 s | 98 |
| 00:10:29 | camera 22 offline 109.8s | 1 | 2 s | 13 s | 15 s | 226 |
| 00:21:25 | NVR down 19.1s | 30 | 4 s | 21 s | 24 s | 1632 |
| 00:28:56 | camera 23 link capped at 40 KB/s for 60.0s | 1 | 0 s | 4 s | 4 s | 34 |
| 00:36:16 | camera 16 flapped 3 times | 1 | 0 s | 1 s | 1 s | 88 |
| 00:46:31 | camera 16 offline 93.3s | 1 | 2 s | 9 s | 11 s | 194 |
| 00:57:56 | camera 18 offline 116.0s | 1 | 1 s | 19 s | 20 s | 249 |
| 01:09:22 | camera 23 flapped 3 times | 1 | 0 s | 5 s | 5 s | 79 |
| 01:19:10 | camera 24 offline 135.2s | 1 | 2 s | 11 s | 13 s | 283 |
| 01:30:01 | worker 1 SIGKILLed | 15 | 0 s | 16 s | 16 s | 281 |
| 01:37:09 | camera 22 flapped 3 times | 1 | 0 s | 4 s | 4 s | 72 |
| 01:45:27 | camera 13 link capped at 40 KB/s for 60.0s | 1 | 0 s | 1 s | 1 s | 27 |
| 01:55:57 | camera 15 offline 90.2s | 1 | 2 s | 10 s | 12 s | 187 |
| 02:04:34 | camera 14 offline 159.6s | 1 | 1 s | 10 s | 11 s | 324 |
| 02:14:20 | camera 12 flapped 3 times | 1 | 0 s | 3 s | 3 s | 76 |
| 02:21:26 | camera 6 link capped at 40 KB/s for 60.0s | 1 | 0 s | 0 s | 0 s | 43 |
| 02:28:27 | NVR down 22.2s | 30 | 2 s | 19 s | 21 s | 1670 |
| 02:36:06 | camera 28 offline 107.3s | 1 | 1 s | 11 s | 12 s | 226 |
| 02:46:21 | camera 2 link capped at 40 KB/s for 60.0s | 1 | 0 s | 1 s | 1 s | 33 |
| 02:56:50 | worker 1 SIGKILLed | 15 | 0 s | 19 s | 19 s | 360 |
| 03:04:26 | camera 16 flapped 3 times | 1 | 0 s | 2 s | 2 s | 71 |
| 03:11:35 | camera 5 offline 110.5s | 1 | 1 s | 17 s | 18 s | 244 |
| 03:23:13 | camera 3 link frozen 55.0s | 1 | 0 s | 11 s | 11 s | 113 |
| 03:32:36 | camera 9 offline 173.3s | 1 | 1 s | 15 s | 15 s | 364 |
| 03:43:54 | NVR down 27.0s | 30 | 2 s | 20 s | 20 s | 1797 |
| 03:54:19 | NVR down 16.2s | 30 | 1 s | 23 s | 25 s | 1275 |
| 04:01:10 | camera 24 link capped at 40 KB/s for 60.0s | 1 | 0 s | 2 s | 2 s | 36 |
| 04:11:29 | camera 1 offline 60.8s | 1 | 2 s | 14 s | 16 s | 136 |
| 04:22:19 | camera 23 flapped 3 times | 1 | 0 s | 2 s | 2 s | 94 |
| 04:30:34 | camera 6 flapped 3 times | 1 | 0 s | 2 s | 2 s | 109 |
| 04:40:50 | camera 7 link capped at 40 KB/s for 60.0s | 1 | 0 s | 3 s | 3 s | 34 |
| 04:51:06 | camera 8 link capped at 40 KB/s for 60.0s | 1 | 0 s | 2 s | 2 s | 34 |
| 05:00:05 | camera 1 link capped at 40 KB/s for 60.0s | 1 | 0 s | 4 s | 4 s | 31 |
| 05:08:58 | camera 20 offline 173.5s | 1 | 0 s | 9 s | 9 s | 348 |
| 05:19:39 | worker 1 SIGKILLed | 15 | 0 s | 15 s | 15 s | 230 |
| 05:25:58 | camera 16 offline 59.5s | 1 | 0 s | 6 s | 6 s | 116 |
| 05:33:47 | camera 29 link frozen 44.4s | 1 | 0 s | 8 s | 8 s | 93 |
| 05:40:32 | worker 0 SIGKILLed | 15 | 0 s | 14 s | 14 s | 211 |
| 05:49:53 | camera 13 offline 147.3s | 1 | 1 s | 16 s | 17 s | 314 |
| 06:01:20 | NVR down 18.7s | 30 | 3 s | 21 s | 24 s | 1448 |
| 06:10:12 | camera 24 offline 89.4s | 1 | 1 s | 10 s | 10 s | 189 |
| 06:19:18 | worker 0 SIGKILLed | 15 | 0 s | 15 s | 15 s | 252 |
| 06:25:58 | camera 5 offline 118.6s | 1 | 1 s | 15 s | 16 s | 255 |
| 06:35:49 | camera 20 link frozen 53.1s | 1 | 0 s | 11 s | 11 s | 115 |
| 06:46:37 | camera 12 link frozen 26.2s | 1 | 0 s | 11 s | 11 s | 62 |
| 06:55:15 | camera 26 offline 175.6s | 1 | 2 s | 6 s | 8 s | 358 |
| 07:06:47 | camera 30 link frozen 25.6s | 1 | 0 s | 12 s | 12 s | 56 |
| 07:17:09 | camera 28 offline 61.7s | 1 | 1 s | 18 s | 19 s | 135 |
| 07:25:12 | camera 8 flapped 3 times | 1 | 0 s | 3 s | 3 s | 67 |
| 07:35:59 | camera 27 link frozen 56.2s | 1 | 0 s | 11 s | 11 s | 119 |
| 07:44:36 | worker 0 SIGKILLed | 15 | 0 s | 16 s | 16 s | 278 |
| 07:52:44 | camera 1 link frozen 54.9s | 1 | 0 s | 9 s | 9 s | 116 |
| 08:02:45 | camera 25 link frozen 52.0s | 1 | 0 s | 20 s | 20 s | 131 |
| 08:10:18 | NVR down 12.4s | 30 | 4 s | 20 s | 22 s | 1059 |
| 08:16:46 | camera 17 link capped at 40 KB/s for 60.0s | 1 | 0 s | 2 s | 2 s | 35 |
| 08:26:54 | camera 18 offline 38.5s | 1 | 0 s | 10 s | 11 s | 82 |
| 08:34:19 | camera 4 offline 106.2s | 1 | 1 s | 8 s | 9 s | 213 |
| 08:44:20 | camera 30 link capped at 40 KB/s for 60.0s | 1 | 0 s | 4 s | 4 s | 39 |
| 08:52:38 | worker 0 SIGKILLed | 15 | 0 s | 74 s | 74 s | 2016 |
| 09:01:24 | NVR down 26.1s | 30 | 2 s | 18 s | 20 s | 1861 |
| 09:09:53 | camera 17 offline 161.5s | 1 | 0 s | 11 s | 12 s | 336 |
| 09:22:20 | camera 18 flapped 3 times | 1 | 0 s | 2 s | 2 s | 79 |
| 09:32:05 | NVR down 23.4s | 30 | 3 s | 22 s | 26 s | 1857 |
| 09:41:37 | worker 1 SIGKILLed | 15 | 0 s | 76 s | 76 s | 2064 |
| 09:48:11 | worker 0 SIGKILLed | 15 | 0 s | 74 s | 74 s | 2009 |
| 09:57:11 | camera 29 offline 103.1s | 1 | 0 s | 10 s | 10 s | 214 |
| 10:08:52 | camera 6 link capped at 40 KB/s for 60.0s | 1 | 0 s | 0 s | 0 s | 32 |
| 10:19:50 | camera 14 flapped 3 times | 1 | 0 s | 1 s | 1 s | 105 |
| 10:26:55 | camera 20 flapped 3 times | 1 | 0 s | 3 s | 3 s | 57 |
| 10:34:32 | camera 29 flapped 3 times | 1 | 0 s | 4 s | 4 s | 67 |
| 10:42:44 | camera 30 offline 107.2s | 1 | 2 s | 8 s | 10 s | 213 |
| 10:52:30 | camera 9 flapped 3 times | 1 | 0 s | 2 s | 2 s | 76 |
| 11:02:49 | camera 28 offline 63.4s | 1 | 2 s | 13 s | 14 s | 140 |

## Memory growth (linear fit, MB per hour)

| process | pid | extra env | lived (h) | MB/h | first RSS MB | last RSS MB |
|---|---:|---|---:|---:|---:|---:|
| supervisor | 40849 | — | 11.74 | +0.1 | 1 | 19 |
| worker0 | 952 | — | 1.16 | -116.3 | 749 | 620 |
| worker0 | 9809 | — | 0.88 | +30.5 | 91 | 659 |
| worker0 | 16578 | — | 0.66 | -78.7 | 289 | 813 |
| worker0 | 23900 | — | 1.02 | -76.0 | 288 | 568 |
| worker0 | 40855 | — | 6.33 | +39.8 | 397 | 957 |
| worker0 | 95418 | — | 0.39 | -464.1 | 1417 | 873 |
| worker1 | 23227 | — | 1.13 | -90.9 | 289 | 516 |
| worker1 | 40856 | — | 2.15 | +75.9 | 468 | 625 |
| worker1 | 59341 | — | 1.18 | -92.6 | 850 | 766 |
| worker1 | 70457 | — | 2.12 | +100.6 | 1156 | 859 |
| worker1 | 93101 | — | 4.11 | +31.7 | 929 | 768 |

GPU memory: start 313 MB, end 2457 MB.
Swap used: min 4868 MB, max 7290 MB (memory pressure on the host skews results).

Camera back = when the NVR had the camera's stream again (2 s resolution), i.e. the rig's part. Pipeline analysing = from then until the camera is analysed at ≥ 50% of target (5 s resolution): the part the pipeline owns, and the one the criterion judges. Recovery measured to ≥ 50% of target. Frames lost = target × (fault + recovery time) − frames actually analysed. First 180 s excluded.
