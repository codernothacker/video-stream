# Soak: macshort

**PASS**: 0.12 h, 30 cameras, config `sub2` (sub stream, target 2 fps), 6 chaos faults, started 2026-12-14 19:27:48.

| criterion | result | detail |
|---|---|---|
| Supervisor never restarted | ✅ pass | 1 start(s), died: False |
| Every fault recovered: pipeline back ≤ 30 s (p95) after the camera was | ✅ pass | 6/6 recovered, p95 16 s |
| ≥ 99% camera-minutes at ≥ 90% of target outside faults | ✅ pass | 100.00% of 71 camera-minutes |
| Memory growth < 50 MB/h (processes alive ≥ 1 h) | — n/a | worst -23.8 MB/h |
| Every 15-min bucket has every camera | — n/a | 0/0 buckets complete |

![per-camera fps](heatmap.png)

![memory](memory.png)

Worker restarts by reason: {'exited': 1}

## Faults and recovery

| time | fault | cameras | camera back at NVR (after fault end) | pipeline analysing (after camera back) | end to end | frames lost |
|---|---|---:|---:|---:|---:|---:|
| 19:28:55 | NVR down 7.9s | 30 | 3 s | 16 s | 17 s | 933 |
| 19:29:51 | camera 19 flapped 3 times | 1 | 0 s | 6 s | 6 s | 27 |
| 19:31:07 | camera 27 link frozen 12.8s | 1 | 0 s | 11 s | 11 s | 35 |
| 19:32:33 | worker 0 SIGKILLed | 15 | 0 s | 16 s | 16 s | 301 |
| 19:33:35 | camera 13 offline 11.2s | 1 | 1 s | 12 s | 13 s | 33 |
| 19:34:38 | camera 18 link capped at 40 KB/s for 18.0s | 1 | 0 s | 4 s | 4 s | 6 |

## Memory growth (linear fit, MB per hour)

| process | pid | extra env | lived (h) | MB/h | first RSS MB | last RSS MB |
|---|---:|---|---:|---:|---:|---:|
| supervisor | 29328 | — | 0.12 | -23.8 | 2 | 39 |
| worker1 | 29340 | — | 0.11 | +485.7 | 855 | 742 |

GPU memory: start 230 MB, end 2566 MB.
Swap used: min 4421 MB, max 5575 MB (memory pressure on the host skews results).

Camera back = when the NVR had the camera's stream again (2 s resolution), i.e. the rig's part. Pipeline analysing = from then until the camera is analysed at ≥ 50% of target (5 s resolution): the part the pipeline owns, and the one the criterion judges. Recovery measured to ≥ 50% of target. Frames lost = target × (fault + recovery time) − frames actually analysed. First 180 s excluded.
