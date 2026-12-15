# Load test: G-sharded6-main-every-frame-resized-hwdecode-tensorrt

mode `sharded`, stream `main`, analyse every frame, resize 640x360, hw decode cuda, model yolo11n.engine imgsz 640, 60 s per step, machine: NVIDIA L4 + x86_64, 32 cores, 336 GB

| cams | keeps up | analysed fps/cam (min / mean) | lag growth (s/s, max) | lost upstream % (max) | stale drop % | detect+track ms/frame | of which pre / net / post ms | batch | convert ms/frame | CPU cores | GPU busy % | RAM MB | first problem |
|---:|:---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 24 | yes | 24.8 / 24.9 | 0.00 | 0.0 | 0 | 9.9 | 1.0 / 2.3 / 5.5 | 2.1 | 0.7 | 6.9 | 76 (idle 0) | 38888 |  |
| 30 | yes | 24.8 / 24.9 | 0.00 | 0.0 | 0 | 8.0 | 0.9 / 1.6 / 3.8 | 3.3 | 0.8 | 7.9 | 73 (idle 0) | 39746 |  |
