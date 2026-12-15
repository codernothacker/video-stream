# Load test: D-batched-sub-5fps

mode `batched`, stream `sub`, analyse 5 fps, CPU decode, model imgsz 640, 40 s per step, machine: NVIDIA L4 + x86_64, 32 cores, 336 GB

| cams | keeps up | analysed fps/cam (min / mean) | lag growth (s/s, max) | lost upstream % (max) | stale drop % | detect+track ms/frame | of which pre / net / post ms | batch | convert ms/frame | CPU cores | GPU busy % | RAM MB | first problem |
|---:|:---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 30 | yes | 5.0 / 5.0 | 0.00 | 0.0 | 0 | 6.7 | 0.9 / 2.8 / 0.5 | 5.7 | 0.8 | 1.1 | 10 (idle 0) | 6478 |  |
