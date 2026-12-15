# Load test: J-sharded6-main-every-frame-resized-hwdecode

mode `sharded`, stream `main`, analyse every frame, resize 640x360, hw decode cuda, model yolo11n.pt imgsz 640, 60 s per step, machine: NVIDIA L4 + x86_64, 32 cores, 336 GB

| cams | keeps up | analysed fps/cam (min / mean) | lag growth (s/s, max) | lost upstream % (max) | stale drop % | detect+track ms/frame | of which pre / net / post ms | batch | convert ms/frame | CPU cores | GPU busy % | RAM MB | first problem |
|---:|:---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 8 | yes | 22.8 / 24.7 | 0.00 | 0.0 | 1 | 18.8 | 0.9 / 11.0 / 5.3 | 1.1 | 0.7 | 3.7 | 77 (idle 0) | 37518 |  |
| 16 | yes | 24.5 / 24.8 | 0.00 | 0.0 | 1 | 14.8 | 0.9 / 8.3 / 4.1 | 2.0 | 0.7 | 5.8 | 85 (idle 0) | 39075 |  |
| 24 | yes | 23.0 / 23.2 | 0.00 | 0.0 | 7 | 10.8 | 0.9 / 4.6 / 3.6 | 3.9 | 0.7 | 7.1 | 71 (idle 0) | 40258 |  |
| 30 | **no** | 19.0 / 19.2 | 0.00 | 0.0 | 23 | 10.4 | 1.0 / 4.1 / 3.8 | 4.8 | 0.8 | 8.0 | 70 (idle 0) | 41150 | cam01: analysed 19.1 of 25 fps |
