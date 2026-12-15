# Load test: C-batched-main-5fps-resized

mode `batched`, stream `main`, analyse 5 fps, resize 640x360, CPU decode, model imgsz 640, 40 s per step, machine: Apple M4, 10 cores, 16 GB

| cams | keeps up | analysed fps/cam (min / mean) | lag growth (s/s, max) | lost upstream % (max) | stale drop % | detect+track ms/frame | of which pre / net / post ms | batch | convert ms/frame | CPU cores | GPU busy % | RAM MB | first problem |
|---:|:---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 8 | yes | 5.0 / 5.0 | 0.00 | 0.0 | 0 | 12.4 | 0.4 / 8.2 / 3.0 | 2.7 | 0.6 | 0.8 | 75 (idle 19) | 1844 |  |
| 16 | yes | 5.0 / 5.0 | 0.00 | 0.0 | 0 | 8.9 | 0.3 / 5.8 / 1.9 | 3.4 | 0.8 | 1.5 | 74 (idle 24) | 3035 |  |
| 24 | **no** | 3.6 / 3.6 | 0.00 | 0.0 | 28 | 11.5 | 0.5 / 2.6 / 5.0 | 20.8 | 5.6 | 4.5 | 84 (idle 18) | 3366 | cam01: analysed 3.6 of 5 fps |
| 30 | **no** | 1.0 / 1.0 | 0.00 | 0.0 | 81 | 34.8 | 2.0 / 3.9 / 19.9 | 29.3 | 11.1 | 5.3 | 70 (idle 15) | 3429 | cam01: analysed 1.0 of 5 fps |
