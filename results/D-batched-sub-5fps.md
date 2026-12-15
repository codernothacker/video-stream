# Load test: D-batched-sub-5fps

mode `batched`, stream `sub`, analyse 5 fps, CPU decode, model imgsz 640, 40 s per step, machine: Apple M4, 10 cores, 16 GB

| cams | keeps up | analysed fps/cam (min / mean) | lag growth (s/s, max) | lost upstream % (max) | stale drop % | detect+track ms/frame | of which pre / net / post ms | batch | convert ms/frame | CPU cores | GPU busy % | RAM MB | first problem |
|---:|:---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 8 | yes | 5.0 / 5.0 | 0.00 | 0.0 | 0 | 14.5 | 0.7 / 8.7 / 3.4 | 3.9 | 0.4 | 0.5 | 77 (idle 13) | 1323 |  |
| 16 | yes | 5.0 / 5.0 | 0.00 | 0.0 | 0 | 9.5 | 0.5 / 5.4 / 2.5 | 2.8 | 0.2 | 0.6 | 73 (idle 0) | 1780 |  |
| 24 | yes | 5.0 / 5.0 | 0.00 | 0.0 | 0 | 8.1 | 0.4 / 4.5 / 1.9 | 5.3 | 0.2 | 0.9 | 78 (idle 0) | 2384 |  |
| 30 | yes | 4.6 / 4.6 | 0.00 | 0.0 | 9 | 7.3 | 0.3 / 0.7 / 4.8 | 29.1 | 0.3 | 0.8 | 95 (idle 0) | 1710 |  |
