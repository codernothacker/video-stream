# Load test: B-batched-main-every-frame

mode `batched`, stream `main`, analyse every frame, model imgsz 640, 40 s per step, machine: Apple M4, 10 cores, 16 GB

| cams | keeps up | analysed fps/cam (min / mean) | lag growth (s/s, max) | lost upstream % (max) | stale drop % | detect+track ms/frame | of which pre / net / post ms | batch | convert ms/frame | CPU cores | GPU busy % | RAM MB | first problem |
|---:|:---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 1 | yes | 25.0 / 25.0 | -0.00 | 0.0 | 0 | 20.2 | 2.2 / 7.6 / 8.6 | 1.0 | 0.9 | 0.5 | 54 (idle 9) | 892 |  |
| 2 | yes | 25.0 / 25.0 | 0.00 | 0.0 | 0 | 16.1 | 0.9 / 6.7 / 7.0 | 1.2 | 0.6 | 0.6 | 73 (idle 7) | 1140 |  |
| 4 | yes | 25.0 / 25.0 | 0.00 | 0.0 | 0 | 9.9 | 0.6 / 5.5 / 2.8 | 2.3 | 0.5 | 0.8 | 75 (idle 7) | 1423 |  |
| 8 | **no** | 19.6 / 19.6 | 0.00 | 0.0 | 22 | 6.4 | 0.4 / 0.7 / 4.2 | 8.0 | 0.4 | 1.3 | 86 (idle 7) | 2154 | cam01: analysed 19.6 of 25 fps |
