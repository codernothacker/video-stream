# Load test: I-sharded4-main-5fps-resized-hwdecode

mode `sharded`, stream `main`, analyse 5 fps, resize 640x360, hw decode cuda, model yolo11n.pt imgsz 640, 60 s per step, machine: NVIDIA L4 + x86_64, 32 cores, 336 GB

| cams | keeps up | analysed fps/cam (min / mean) | lag growth (s/s, max) | lost upstream % (max) | stale drop % | detect+track ms/frame | of which pre / net / post ms | batch | convert ms/frame | CPU cores | GPU busy % | RAM MB | first problem |
|---:|:---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 16 | yes | 5.0 / 5.0 | 0.00 | 0.0 | 0 | 15.6 | 0.9 / 10.3 / 6.4 | 1.2 | 0.6 | 1.5 | 27 (idle 0) | 28045 |  |
| 24 | yes | 5.0 / 5.0 | 0.00 | 0.0 | 0 | 16.1 | 0.9 / 10.5 / 5.6 | 1.4 | 0.6 | 2.1 | 52 (idle 0) | 29192 |  |
| 30 | yes | 5.0 / 5.0 | 0.00 | 0.0 | 0 | 18.2 | 1.0 / 11.7 / 8.1 | 1.3 | 0.7 | 3.2 | 71 (idle 0) | 30067 |  |
