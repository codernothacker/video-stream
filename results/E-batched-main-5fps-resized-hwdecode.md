# Load test: E-batched-main-5fps-resized-hwdecode

mode `batched`, stream `main`, analyse 5 fps, resize 640x360, hw decode videotoolbox, model imgsz 640, 40 s per step, machine: Apple M4, 10 cores, 16 GB

| cams | keeps up | analysed fps/cam (min / mean) | lag growth (s/s, max) | lost upstream % (max) | stale drop % | detect+track ms/frame | of which pre / net / post ms | batch | convert ms/frame | CPU cores | GPU busy % | RAM MB | first problem |
|---:|:---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 8 | yes | 5.0 / 5.0 | 0.00 | 0.0 | 0 | 15.7 | 0.7 / 9.6 / 3.7 | 2.3 | 0.7 | 0.6 | 74 (idle 12) | 1429 |  |
| 16 | yes | 5.0 / 5.0 | 0.00 | 0.0 | 0 | 9.4 | 0.4 / 5.3 / 2.9 | 2.7 | 0.4 | 0.6 | 72 (idle 12) | 2026 |  |
| 24 | **no** | 3.5 / 3.5 | 0.00 | 0.0 | 31 | 12.1 | 1.2 / 3.4 / 4.4 | 22.3 | 2.7 | 2.4 | 90 (idle 36) | 2365 | cam01: analysed 3.5 of 5 fps |
| 30 | **no** | 2.0 / 2.0 | 0.00 | 0.0 | 61 | 17.1 | 1.9 / 4.2 / 6.3 | 29.3 | 3.5 | 2.9 | 88 (idle 0) | 2226 | cam01: analysed 2.0 of 5 fps |
