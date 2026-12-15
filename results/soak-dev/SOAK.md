# Soak: dev

**FAIL**: 0.33 h, 30 cameras, config `sub4` (sub stream, target 4 fps), 6 chaos faults, started 2026-12-14 18:34:46.

| criterion | result | detail |
|---|---|---|
| Supervisor never restarted | ✅ pass | 1 start(s), died: False |
| Every fault recovered, p95 ≤ 30 s | ✅ pass | 6/6 recovered, p95 18 s |
| ≥ 99% camera-minutes at ≥ 90% of target outside faults | ❌ FAIL | 62.90% of 442 camera-minutes |
| Memory growth < 50 MB/h (processes alive ≥ 1 h) | — n/a | worst -47.2 MB/h |
| Every 15-min bucket has every camera | — n/a | 0/0 buckets complete |

![per-camera fps](heatmap.png)

![memory](memory.png)

Worker restarts by reason: {'exited': 1}

## Faults and recovery

| time | fault | cameras | recovered after fault ended | frames lost |
|---|---|---:|---:|---:|
| 18:36:09 | NVR down 7.9s | 30 | 20 s | 1706 |
| 18:37:17 | camera 19 flapped 3 times | 1 | 7 s | 59 |
| 18:38:46 | camera 27 link frozen 12.8s | 1 | 12 s | 57 |
| 18:40:31 | worker 0 SIGKILLed | 15 | 14 s | 573 |
| 18:41:49 | camera 13 offline 11.2s | 1 | 10 s | 55 |
| 18:43:05 | camera 18 link capped at 40 KB/s for 18.0s | 1 | 4 s | 15 |

## Memory growth (linear fit, MB per hour)

| process | pid | lived (h) | MB/h | last RSS MB |
|---|---:|---:|---:|---:|
| supervisor | 19728 | 0.33 | -47.2 | 33 |
| worker0 | 19736 | 0.08 | +276.3 | 786 |
| worker0 | 21136 | 0.23 | +79.4 | 835 |
| worker1 | 19737 | 0.32 | +454.2 | 844 |

GPU memory: start 81 MB, end 2799 MB.
Swap used: min 4468 MB, max 4832 MB (memory pressure on the host skews results).

Recovery = time from the fault ending to the camera analysing ≥ 50% of target again (5 s resolution). Frames lost = target × (fault + recovery time) − frames actually analysed. First 180 s excluded.
