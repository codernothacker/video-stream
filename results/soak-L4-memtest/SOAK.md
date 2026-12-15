# Soak: L4-memtest

**FAIL**: 1.01 h, 30 cameras, config `g25` (main stream, target 25 fps), 11 chaos faults, started 2026-12-15 03:23:09.

| criterion | result | detail |
|---|---|---|
| Supervisor never restarted | ✅ pass | 1 start(s), died: False |
| Every fault recovered: pipeline back ≤ 30 s (p95) after the camera was | ❌ FAIL | 11/11 recovered, p95 31 s |
| ≥ 99% camera-minutes at ≥ 90% of target outside faults | ✅ pass | 100.00% of 833 camera-minutes |
| Memory growth < 50 MB/h (processes alive ≥ 1 h) | ✅ pass | worst +0.9 MB/h |
| Every 15-min bucket has every camera | ✅ pass | 3/3 buckets complete |

![per-camera fps](heatmap.png)

![memory](memory.png)

Worker restarts by reason: none

## Faults and recovery

| time | fault | cameras | camera back at NVR (after fault end) | pipeline analysing (after camera back) | end to end | frames lost |
|---|---|---:|---:|---:|---:|---:|
| 03:28:18 | NVR down 17.9s | 30 | 3 s | 27 s | 27 s | 24136 |
| 03:32:28 | NVR down 17.3s | 30 | 3 s | 22 s | 23 s | 21219 |
| 03:36:39 | NVR down 11.7s | 30 | 50 s | 21 s | 68 s | 20214 |
| 03:41:39 | NVR down 18.5s | 30 | 2 s | 25 s | 27 s | 21672 |
| 03:47:46 | NVR down 22.6s | 30 | 3 s | 30 s | 33 s | 27824 |
| 03:53:21 | NVR down 17.9s | 30 | 4 s | 25 s | 26 s | 23456 |
| 03:59:51 | NVR down 12.7s | 30 | 4 s | 25 s | 27 s | 21290 |
| 04:04:52 | NVR down 16.2s | 30 | 2 s | 25 s | 27 s | 22561 |
| 04:10:55 | NVR down 21.4s | 30 | 2 s | 24 s | 26 s | 25368 |
| 04:15:30 | NVR down 11.3s | 30 | 4 s | 23 s | 27 s | 17929 |
| 04:19:35 | NVR down 20.6s | 30 | 4 s | 31 s | 33 s | 23939 |

## Memory growth (linear fit, MB per hour)

| process | pid | extra env | lived (h) | MB/h | first RSS MB | last RSS MB |
|---|---:|---|---:|---:|---:|---:|
| supervisor | 2221 | — | 0.75 | +0.9 | 10 | 34 |
| worker0 | 2230 | — | 0.74 | +91.2 | 6028 | 6192 |
| worker1 | 2231 | MALLOC_ARENA_MAX=2 | 0.74 | +116.0 | 6050 | 6194 |
| worker2 | 2232 | — | 0.74 | +111.5 | 6023 | 6210 |
| worker3 | 2233 | MALLOC_ARENA_MAX=2 | 0.74 | +132.9 | 6142 | 6296 |
| worker4 | 2234 | — | 0.74 | +122.0 | 6024 | 6219 |
| worker5 | 2235 | MALLOC_ARENA_MAX=2 | 0.74 | +110.8 | 6147 | 6280 |

A/B by worker environment (mean MB/h over workers): `MALLOC_ARENA_MAX=2` +119.9 (n=3); `default` +108.2 (n=3)

GPU memory: start 4 MB, end 12295 MB.
Swap used: min 0 MB, max 0 MB (memory pressure on the host skews results).

Camera back = when the NVR had the camera's stream again (2 s resolution), i.e. the rig's part. Pipeline analysing = from then until the camera is analysed at ≥ 50% of target (5 s resolution): the part the pipeline owns, and the one the criterion judges. Recovery measured to ≥ 50% of target. Frames lost = target × (fault + recovery time) − frames actually analysed. First 180 s excluded.
