# Load test: A-naive-main-every-frame

mode `naive`, stream `main`, analyse every frame, CPU decode, model imgsz 640, 40 s per step, machine: NVIDIA L4 + x86_64, 32 cores, 336 GB

| cams | keeps up | analysed fps/cam (min / mean) | lag growth (s/s, max) | lost upstream % (max) | stale drop % | detect+track ms/frame | of which pre / net / post ms | batch | convert ms/frame | CPU cores | GPU busy % | RAM MB | first problem |
|---:|:---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 1 | yes | 25.0 / 25.0 | 0.00 | 0.0 | 0 | 17.4 | 2.0 / 11.4 / 1.8 | 1.0 | 0.5 | 0.4 | 4 (idle 0) | 9323 |  |
| 2 | yes | 25.0 / 25.0 | 0.00 | 0.0 | 0 | 18.3 | 1.9 / 11.4 / 2.0 | 1.0 | 0.5 | 0.8 | 21 (idle 0) | 15017 |  |
| 4 | yes | 25.0 / 25.0 | 0.00 | 0.0 | 0 | 19.2 | 2.1 / 11.8 / 2.8 | 1.0 | 0.6 | 1.7 | 42 (idle 0) | 26468 |  |
| 6 | yes | 25.0 / 25.0 | 0.00 | 0.0 | 0 | 19.9 | 2.1 / 11.8 / 3.8 | 1.0 | 0.6 | 2.3 | 57 (idle 0) | 37882 |  |
| 8 | yes | 27.5 / 27.8 | -0.10 | 0.0 | 0 | 22.5 | 2.3 / 12.9 / 5.5 | 1.0 | 0.6 | 5.5 | 74 (idle 0) | 49285 |  |
| 12 | yes | 26.7 / 28.5 | -0.07 | 0.0 | 0 | 32.8 | 2.8 / 15.9 / 10.4 | 1.0 | 0.9 | 12.2 | 83 (idle 0) | 72191 |  |
| 16 | **no** | 22.1 / 22.6 | 0.12 | 0.0 | 0 | 42.3 | 3.6 / 19.2 / 15.3 | 1.0 | 1.3 | 15.9 | 83 (idle 0) | 94978 | cam01: analysed 22.3 of 25 fps; lag growing 0.11 s/s |
