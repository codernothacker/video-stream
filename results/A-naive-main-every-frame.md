# Load test: A-naive-main-every-frame

mode `naive`, stream `main`, analyse every frame, model imgsz 640, 40 s per step, machine: Apple M4, 10 cores, 16 GB

| cams | keeps up | analysed fps/cam (min / mean) | lag growth (s/s, max) | lost upstream % (max) | stale drop % | infer ms/frame | decode ms/frame | convert ms/frame | CPU cores | GPU busy % | RAM MB | first problem |
|---:|:---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 1 | yes | 25.0 / 25.0 | 0.00 | 0.0 | 0 | 18.8 | 0.1 | 0.8 | 0.5 | 52 (idle 11) | 1071 |  |
| 2 | yes | 25.0 / 25.0 | -0.00 | 0.0 | 0 | 21.4 | 0.0 | 0.6 | 0.7 | 66 (idle 10) | 1736 |  |
| 4 | yes | 25.0 / 25.0 | 0.00 | 0.0 | 0 | 18.9 | 0.0 | 0.6 | 1.2 | 68 (idle 16) | 2471 |  |
| 5 | yes | 25.0 / 25.0 | 0.00 | 0.0 | 0 | 27.3 | 0.1 | 1.4 | 3.4 | 71 (idle 14) | 3505 |  |
| 6 | **no** | 13.8 / 14.6 | 0.21 | 37.9 | 0 | 64.3 | 0.4 | 3.6 | 3.5 | 69 (idle 10) | 3889 | cam01: analysed 15.2 of 25 fps; lag growing 0.21 s/s; 23% frames lost upstream |
| 8 | **no** | 8.4 / 9.0 | 0.26 | 71.2 | 0 | 104.1 | 2.3 | 4.9 | 3.3 | 68 (idle 11) | 4733 | cam01: analysed 9.2 of 25 fps |
