# Load test: B-batched-main-every-frame

mode `batched`, stream `main`, analyse every frame, CPU decode, model imgsz 640, 40 s per step, machine: NVIDIA L4 + x86_64, 32 cores, 336 GB

| cams | keeps up | analysed fps/cam (min / mean) | lag growth (s/s, max) | lost upstream % (max) | stale drop % | detect+track ms/frame | of which pre / net / post ms | batch | convert ms/frame | CPU cores | GPU busy % | RAM MB | first problem |
|---:|:---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 4 | yes | 24.8 / 24.8 | 0.00 | 0.0 | 1 | 10.0 | 1.8 / 5.2 / 1.0 | 2.7 | 0.7 | 1.1 | 9 (idle 0) | 6178 |  |
| 8 | **no** | 17.9 / 18.0 | 0.00 | 0.0 | 28 | 7.0 | 1.9 / 2.1 / 0.6 | 8.0 | 1.1 | 1.6 | 9 (idle 0) | 6891 | cam01: analysed 18.0 of 25 fps |
| 12 | **no** | 11.5 / 11.5 | 0.00 | 0.0 | 54 | 7.2 | 2.1 / 1.8 / 0.6 | 12.0 | 1.4 | 2.5 | 10 (idle 0) | 7543 | cam01: analysed 11.6 of 25 fps |
