# Load test: C-batched-main-5fps-resized

mode `batched`, stream `main`, analyse 5 fps, resize 640x360, CPU decode, model imgsz 640, 40 s per step, machine: NVIDIA L4 + x86_64, 32 cores, 336 GB

| cams | keeps up | analysed fps/cam (min / mean) | lag growth (s/s, max) | lost upstream % (max) | stale drop % | detect+track ms/frame | of which pre / net / post ms | batch | convert ms/frame | CPU cores | GPU busy % | RAM MB | first problem |
|---:|:---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 8 | yes | 5.0 / 5.0 | 0.00 | 0.0 | 0 | 16.8 | 1.0 / 11.3 / 1.7 | 1.4 | 0.9 | 1.0 | 4 (idle 0) | 6580 |  |
| 16 | yes | 4.9 / 4.9 | 0.00 | 0.0 | 1 | 12.6 | 1.4 / 7.2 / 1.3 | 3.9 | 1.3 | 2.6 | 7 (idle 0) | 7639 |  |
| 24 | **no** | 2.7 / 3.1 | 0.01 | 0.0 | 40 | 13.8 | 1.9 / 5.7 / 2.8 | 22.9 | 1.6 | 4.9 | 7 (idle 0) | 8712 | cam01: analysed 3.0 of 5 fps |
| 30 | **no** | 1.6 / 1.6 | 0.21 | 0.0 | 68 | 23.2 | 3.5 / 7.4 / 7.3 | 28.9 | 1.7 | 5.6 | 4 (idle 0) | 9481 | cam01: analysed 1.6 of 5 fps; lag growing 0.18 s/s |
