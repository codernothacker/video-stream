# Load test: E-batched-main-5fps-resized-hwdecode

mode `batched`, stream `main`, analyse 5 fps, resize 640x360, hw decode cuda, model yolo11n.pt imgsz 640, 60 s per step, machine: NVIDIA L4 + x86_64, 32 cores, 336 GB

| cams | keeps up | analysed fps/cam (min / mean) | lag growth (s/s, max) | lost upstream % (max) | stale drop % | detect+track ms/frame | of which pre / net / post ms | batch | convert ms/frame | CPU cores | GPU busy % | RAM MB | first problem |
|---:|:---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 8 | yes | 5.0 / 5.0 | 0.00 | 0.0 | 0 | 15.4 | 0.9 / 10.0 / 4.0 | 1.5 | 0.7 | 0.7 | 9 (idle 0) | 6684 |  |
| 16 | yes | 4.9 / 5.0 | -0.00 | 0.0 | 1 | 12.5 | 1.1 / 7.6 / 4.7 | 3.5 | 0.8 | 1.7 | 21 (idle 0) | 7874 |  |
| 24 | **no** | 1.7 / 1.9 | 0.04 | 0.0 | 62 | 22.5 | 1.9 / 7.9 / 15.4 | 23.6 | 1.5 | 2.7 | 23 (idle 0) | 9085 | cam01: analysed 1.9 of 5 fps |
| 30 | **no** | 1.5 / 1.5 | 0.19 | 20.6 | 65 | 23.4 | 3.2 / 7.2 / 21.3 | 29.3 | 1.5 | 3.2 | 29 (idle 0) | 9908 | cam01: analysed 1.5 of 5 fps; 20% frames lost upstream |
