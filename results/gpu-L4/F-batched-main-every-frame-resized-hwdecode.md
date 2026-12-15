# Load test: F-batched-main-every-frame-resized-hwdecode

mode `batched`, stream `main`, analyse every frame, resize 640x360, hw decode cuda, model imgsz 640, 40 s per step, machine: NVIDIA L4 + x86_64, 32 cores, 336 GB

| cams | keeps up | analysed fps/cam (min / mean) | lag growth (s/s, max) | lost upstream % (max) | stale drop % | detect+track ms/frame | of which pre / net / post ms | batch | convert ms/frame | CPU cores | GPU busy % | RAM MB | first problem |
|---:|:---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 4 | yes | 24.7 / 24.8 | 0.00 | 0.0 | 1 | 10.0 | 0.7 / 6.1 / 1.0 | 2.4 | 0.8 | 1.1 | 12 (idle 0) | 6166 |  |
| 8 | **no** | 21.5 / 21.6 | 0.00 | 0.0 | 14 | 5.8 | 0.8 / 2.1 / 0.5 | 7.9 | 0.8 | 1.4 | 16 (idle 0) | 6763 | cam01: analysed 21.7 of 25 fps |
| 12 | **no** | 12.7 / 12.9 | 0.00 | 0.0 | 49 | 6.5 | 1.2 / 2.0 / 0.6 | 12.0 | 1.1 | 2.1 | 18 (idle 0) | 7353 | cam01: analysed 12.9 of 25 fps |
