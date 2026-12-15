# Soak: steady

**FAIL**: 0.20 h, 30 cameras, config `sub4` (sub stream, target 4 fps), 0 chaos faults, started 2026-12-14 18:55:36.

| criterion | result | detail |
|---|---|---|
| Supervisor never restarted | ✅ pass | 1 start(s), died: False |
| Every fault recovered, p95 ≤ 30 s | — n/a | 0/0 recovered, p95 ∞ |
| ≥ 99% camera-minutes at ≥ 90% of target outside faults | ❌ FAIL | 0.00% of 270 camera-minutes |
| Memory growth < 50 MB/h (processes alive ≥ 1 h) | — n/a | worst -575.6 MB/h |
| Every 15-min bucket has every camera | — n/a | 0/0 buckets complete |

![per-camera fps](heatmap.png)

![memory](memory.png)

Worker restarts by reason: none

## Faults and recovery

| time | fault | cameras | recovered after fault ended | frames lost |
|---|---|---:|---:|---:|

## Memory growth (linear fit, MB per hour)

| process | pid | lived (h) | MB/h | last RSS MB |
|---|---:|---:|---:|---:|
| supervisor | 24773 | 0.19 | -575.6 | 34 |
| worker0 | 24782 | 0.19 | -2254.1 | 622 |
| worker1 | 24784 | 0.19 | -2201.8 | 611 |

GPU memory: start 349 MB, end 2914 MB.
Swap used: min 4513 MB, max 4639 MB (memory pressure on the host skews results).

Recovery = time from the fault ending to the camera analysing ≥ 50% of target again (5 s resolution). Frames lost = target × (fault + recovery time) − frames actually analysed. First 180 s excluded.
