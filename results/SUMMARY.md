# Load-test summary

Machine: Apple M4, 10 cores, 16 GB. Steps of 40 s. 10 s warm-up excluded from every step.

![summary](summary.png)

| test | design | target fps/cam | most cameras that keep up | first failing step |
|---|---|---:|---:|---|
| A | process per camera, every frame, main stream, CPU decode | 25 | **5** | 6 cams: 13.8 fps/cam, lost 38%, CPU 3.5 cores, GPU 69% |
| B | one process, batched, every frame, main stream, CPU decode | 25 | **4** | 8 cams: 19.6 fps/cam, lost 0%, CPU 1.3 cores, GPU 86% |
| C | one process, batched, 5 fps, main stream, resized 640x360, CPU decode | 5 | **16** | 24 cams: 3.6 fps/cam, lost 0%, CPU 4.5 cores, GPU 84% |
| D | one process, batched, 5 fps, sub stream, CPU decode | 5 | **30** | none up to 30 |
| E | one process, batched, 5 fps, main stream, resized 640x360, videotoolbox decode | 5 | **16** | 24 cams: 3.5 fps/cam, lost 0%, CPU 2.4 cores, GPU 90% |

Per-test tables: [A-naive-main-every-frame](A-naive-main-every-frame.md), [B-batched-main-every-frame](B-batched-main-every-frame.md), [C-batched-main-5fps-resized](C-batched-main-5fps-resized.md), [D-batched-sub-5fps](D-batched-sub-5fps.md), [E-batched-main-5fps-resized-hwdecode](E-batched-main-5fps-resized-hwdecode.md)
