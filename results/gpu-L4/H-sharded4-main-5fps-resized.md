# Load test: H-sharded4-main-5fps-resized

mode `sharded`, stream `main`, analyse 5 fps, resize 640x360, CPU decode, model yolo11n.pt imgsz 640, 60 s per step, machine: NVIDIA L4 + x86_64, 32 cores, 336 GB

| cams | keeps up | analysed fps/cam (min / mean) | lag growth (s/s, max) | lost upstream % (max) | stale drop % | detect+track ms/frame | of which pre / net / post ms | batch | convert ms/frame | CPU cores | GPU busy % | RAM MB | first problem |
|---:|:---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 16 | yes | 5.0 / 5.0 | 0.00 | 0.0 | 0 | 15.4 | 0.9 / 10.3 / 6.7 | 1.2 | 0.6 | 1.6 | 29 (idle 0) | 27658 |  |
| 24 | yes | 5.0 / 5.0 | 0.00 | 0.0 | 0 | 15.6 | 0.9 / 10.1 / 5.2 | 1.4 | 0.7 | 2.3 | 45 (idle 0) | 28693 |  |
| 30 | yes | 5.0 / 5.0 | 0.00 | 0.0 | 0 | 18.0 | 1.0 / 11.8 / 5.7 | 1.3 | 0.7 | 3.3 | 64 (idle 0) | 29464 |  |
