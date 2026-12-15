# Load-test summary

Machine: NVIDIA L4 + x86_64, 32 cores, 336 GB. Modal container with 16 reserved CPUs and 32 GB (psutil reports the host's 32 cores / 336 GB). Steps of 40 s (A–F) or 60 s (E re-run, G–J). 10 s warm-up excluded from every step.

![summary](summary.png)

| test | design | target fps/cam | most cameras that keep up | first failing step |
|---|---|---:|---:|---|
| A | process per camera, every frame, main stream, CPU decode | 25 | **12** | 16 cams: 22.1 fps/cam, lost 0%, CPU 15.9 cores, GPU 83% |
| B | one process, batched, every frame, main stream, CPU decode | 25 | **4** | 8 cams: 17.9 fps/cam, lost 0%, CPU 1.6 cores, GPU 9% |
| C | one process, batched, 5 fps, main stream, resized 640x360, CPU decode | 5 | **16** | 24 cams: 2.7 fps/cam, lost 0%, CPU 4.9 cores, GPU 7% |
| D | one process, batched, 5 fps, sub stream, CPU decode | 5 | **30** | none up to 30 |
| E | one process, batched, 5 fps, main stream, resized 640x360, cuda decode | 5 | **16** | 24 cams: 1.7 fps/cam, lost 0%, CPU 2.7 cores, GPU 23% |
| F | one process, batched, every frame, main stream, resized 640x360, cuda decode | 25 | **4** | 8 cams: 21.5 fps/cam, lost 0%, CPU 1.4 cores, GPU 16% |
| G | 6 batched worker processes, every frame, main stream, resized 640x360, cuda decode, TensorRT FP16 | 25 | **30** | none up to 30 |
| H | 4 batched worker processes, 5 fps, main stream, resized 640x360, CPU decode | 5 | **30** | none up to 30 |
| I | 4 batched worker processes, 5 fps, main stream, resized 640x360, cuda decode | 5 | **30** | none up to 30 |
| J | 6 batched worker processes, every frame, main stream, resized 640x360, cuda decode | 25 | **24** | 30 cams: 19.0 fps/cam, lost 0%, CPU 8.0 cores, GPU 70% |

Per-test tables: [A-naive-main-every-frame](A-naive-main-every-frame.md), [B-batched-main-every-frame](B-batched-main-every-frame.md), [C-batched-main-5fps-resized](C-batched-main-5fps-resized.md), [D-batched-sub-5fps](D-batched-sub-5fps.md), [E-batched-main-5fps-resized-hwdecode](E-batched-main-5fps-resized-hwdecode.md), [F-batched-main-every-frame-resized-hwdecode](F-batched-main-every-frame-resized-hwdecode.md), [G-sharded6-main-every-frame-resized-hwdecode-tensorrt](G-sharded6-main-every-frame-resized-hwdecode-tensorrt.md), [H-sharded4-main-5fps-resized](H-sharded4-main-5fps-resized.md), [I-sharded4-main-5fps-resized-hwdecode](I-sharded4-main-5fps-resized-hwdecode.md), [J-sharded6-main-every-frame-resized-hwdecode](J-sharded6-main-every-frame-resized-hwdecode.md)
