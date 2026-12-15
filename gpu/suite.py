"""Run the replay rig + the load tests on a Modal NVIDIA GPU (personal workspace).

Everything runs in ONE container: MediaMTX + 30 camera publishers (the rig) and the pipeline under test,
talking over localhost, like the rig on the Mac. Footage lives in a Modal Volume.

  P="MODAL_PROFILE=other-account"
  # once: upload the source clips, then build 30 cameras in the cloud (CPU only, cheap)
  env $P modal volume create video-stream-data
  env $P modal volume put video-stream-data rig/footage/raw/people-walking.mp4 /raw/people-walking.mp4   (etc.)
  env $P modal run gpu/suite.py::prepare
  # the GPU run (results are committed to the volume after every test, so a crash keeps what finished)
  env $P modal run gpu/suite.py --gpu L4 --tests A,B,C,E,F,D
  env $P modal volume get video-stream-data /results/L4 results/gpu-L4

Why one container: the rig must be close to the pipeline (localhost), and Modal bills per second, so one
container that does everything and exits is the cheapest way to run it.
"""
from __future__ import annotations

from pathlib import Path

import modal

ROOT = Path(__file__).resolve().parent.parent
SRC = "/root/project"     # code as uploaded (treated as read-only)
WORK = "/work"            # writable copy we run from
vol = modal.Volume.from_name("video-stream-data", create_if_missing=True)
app = modal.App("video-stream-gpu")

image = (
    modal.Image.debian_slim(python_version="3.11")
    .apt_install("ffmpeg", "curl", "procps")
    .run_commands(
        "curl -sL https://github.com/bluenviron/mediamtx/releases/download/v1.22.1/mediamtx_v1.22.1_linux_amd64.tar.gz"
        " | tar -xz -C /usr/local/bin mediamtx",
        "mediamtx --version",
    )
    .pip_install("ultralytics", "supervision", "trackers", "av==18.1.1", "psutil", "numpy", "onnx", "onnxslim")
    .env({"NVIDIA_DRIVER_CAPABILITIES": "compute,utility,video"})
    .add_local_dir(ROOT / "pipeline", f"{SRC}/pipeline", ignore=["__pycache__"])
    .add_local_dir(ROOT / "rig", f"{SRC}/rig", ignore=["footage", ".rig", "*.key", "*.crt", "__pycache__"])
    .add_local_file(ROOT / "loadtest.py", f"{SRC}/loadtest.py")
    .add_local_file(ROOT / "models" / "yolo11n.pt", f"{SRC}/models/yolo11n.pt")
)

# Each test: (label, loadtest.py arguments). Same designs as on the Mac, plus F (every frame, GPU decode).
TESTS = {
    "A": ("A-naive-main-every-frame", "--mode naive --steps 1,2,4,6,8,12,16"),
    "B": ("B-batched-main-every-frame", "--mode batched --steps 4,8,12,16,24"),
    "C": ("C-batched-main-5fps-resized", "--mode batched --steps 8,16,24,30 --detect-fps 5 --resize 640x360"),
    "E": ("E-batched-main-5fps-resized-hwdecode",
          "--mode batched --steps 8,16,24,30 --detect-fps 5 --resize 640x360 --hwaccel cuda"),
    "F": ("F-batched-main-every-frame-resized-hwdecode",
          "--mode batched --steps 4,8,12,16,24,30 --resize 640x360 --hwaccel cuda"),
    "D": ("D-batched-sub-5fps", "--mode batched --stream sub --steps 30 --detect-fps 5"),
    # Sharded = several batched worker processes, each with a group of cameras (breaks the one-process ceiling)
    "H": ("H-sharded4-main-5fps-resized", "--mode sharded --workers 4 --steps 16,24,30 --detect-fps 5 --resize 640x360"),
    "I": ("I-sharded4-main-5fps-resized-hwdecode",
          "--mode sharded --workers 4 --steps 16,24,30 --detect-fps 5 --resize 640x360 --hwaccel cuda"),
    "J": ("J-sharded6-main-every-frame-resized-hwdecode",
          "--mode sharded --workers 6 --steps 8,16,24,30 --resize 640x360 --hwaccel cuda"),
    # G = J with the network compiled to a TensorRT FP16 engine (dynamic batch up to 32)
    "G": ("G-sharded6-main-every-frame-resized-hwdecode-tensorrt",
          "--mode sharded --workers 6 --steps 24,30 --resize 640x360 --hwaccel cuda --weights yolo11n.engine"),
    # diagnostic: one G step, logs kept (not part of the summary)
    "Gd": ("Gdiag-sharded6-24cams-tensorrt",
           "--mode sharded --workers 6 --steps 24 --resize 640x360 --hwaccel cuda --weights yolo11n.engine"),
}


def _export_tensorrt() -> str:
    """Compile YOLO11n to a TensorRT FP16 engine for *this* GPU (engines are GPU-specific)."""
    import time
    t = time.time()
    from ultralytics import YOLO
    # max batch 8: each worker only ever batches its own few cameras. A batch-32 engine reserved 1.5 GB of
    # activation memory per execution context, and 6 worker processes ran the 22 GB L4 out of memory.
    path = YOLO(f"{WORK}/models/yolo11n.pt").export(format="engine", half=True, dynamic=True, batch=8,
                                                     imgsz=640, device=0, verbose=False)
    pkgs = _sh("pip list 2>/dev/null | grep -i tensorrt | tr -s ' ' | tr '\\n' ';'", check=False)
    return f"TensorRT engine {path} built in {time.time() - t:.0f}s (packages: {pkgs})"


def _workdir():
    """Copy the code somewhere writable and point rig/footage at the volume."""
    import os
    import shutil
    if not os.path.exists(WORK):
        shutil.copytree(SRC, WORK)
    link = f"{WORK}/rig/footage"
    if not os.path.exists(link):
        os.makedirs("/data/footage", exist_ok=True)
        os.symlink("/data/footage", link)


def _sh(cmd: str, cwd: str = WORK, check: bool = True) -> str:
    import subprocess
    r = subprocess.run(cmd, shell=True, cwd=cwd, capture_output=True, text=True)
    out = (r.stdout + r.stderr).strip()
    if check and r.returncode != 0:
        raise RuntimeError(f"{cmd} failed ({r.returncode}):\n{out[-2000:]}")
    return out


@app.function(image=image, volumes={"/data": vol}, cpu=16, memory=16384, timeout=1800)
def prepare(n_cams: int = 30, loop_seconds: int = 60):
    """Build camNN_main/sub.mp4 from /data/raw/*.mp4 into the volume. CPU only."""
    _workdir()
    raws = " ".join(sorted(str(p) for p in Path("/data/raw").glob("*.mp4")))
    if not raws:
        raise RuntimeError("no clips in /data/raw: upload them with `modal volume put` first")
    out = _sh(f"OUT=/data/footage/cams LOOP_SECONDS={loop_seconds} ./prepare_footage.sh {n_cams} {raws}", cwd=f"{WORK}/rig")
    vol.commit()
    return out.splitlines()[-1]


def _suite(tests: str, duration: int) -> str:  # noqa: C901
    import os
    import shutil
    import subprocess
    import sys
    _workdir()
    gpu = _sh("nvidia-smi --query-gpu=name --format=csv,noheader").split("\n")[0].replace("NVIDIA ", "").replace(" ", "-")
    dest = Path(f"/data/results/{gpu}")
    dest.mkdir(parents=True, exist_ok=True)
    log = [f"GPU {gpu}, {os.cpu_count()} cpus visible"]
    log.append(_sh("python3 rig.py server start", cwd=f"{WORK}/rig"))
    log.append(_sh("python3 rig.py up 30 --settle 8 | tail -1", cwd=f"{WORK}/rig"))
    log.append(_sh("python3 rig.py probe --stream main --seconds 5 | tail -1", cwd=f"{WORK}/rig", check=False))
    if any(k.startswith("G") for k in tests.split(",")):
        try:
            log.append(_export_tensorrt())
        except Exception as e:  # noqa: BLE001: report it, run the other tests anyway
            log.append(f"TensorRT export FAILED: {type(e).__name__}: {e}"[:500])
            tests = ",".join(k for k in tests.split(",") if not k.startswith("G"))
        print(log[-1], flush=True)
    for key in tests.split(","):
        label, args = TESTS[key]
        cmd = f"{sys.executable} loadtest.py --label {label} {args} --duration {duration}"
        r = subprocess.run(cmd, shell=True, cwd=WORK, capture_output=True, text=True)
        lines = [l for l in (r.stdout + r.stderr).splitlines() if l.startswith("[") or "Error" in l]
        log += lines
        print("\n".join(lines), flush=True)
        for f in Path(f"{WORK}/results").glob(f"{label}.*"):
            shutil.copy(f, dest / f.name)
        # keep the raw run folders (worker logs, per-camera stats) so failures can be diagnosed afterwards
        shutil.copytree(f"{WORK}/runs/{label}", dest / "runs" / label, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("*.db", "*.db-*"))
        (dest / "suite.log").write_text("\n".join(log) + "\n")
        vol.commit()      # keep finished tests even if a later one crashes or times out
    _sh("python3 rig.py down; python3 rig.py server stop", cwd=f"{WORK}/rig", check=False)
    return "\n".join(log)


# One function per GPU type (this Modal client has no Function.with_options). L4 is the closest to an
# on-site edge server; T4 is the cheapest; H100 is what the company trains on.
_kw = dict(image=image, volumes={"/data": vol}, cpu=16, memory=32768, timeout=3600)


@app.function(gpu="L4", **_kw)
def suite_l4(tests: str = "A,B,C,E,F,D", duration: int = 60) -> str:
    return _suite(tests, duration)


@app.function(gpu="T4", **_kw)
def suite_t4(tests: str = "A,B,C,E,F,D", duration: int = 40) -> str:
    return _suite(tests, duration)


@app.function(gpu="H100", **_kw)
def suite_h100(tests: str = "A,B,C,E,F,D", duration: int = 40) -> str:
    return _suite(tests, duration)


@app.local_entrypoint()
def main(gpu: str = "L4", tests: str = "A,B,C,E,F,D", duration: int = 60):
    fn = {"L4": suite_l4, "T4": suite_t4, "H100": suite_h100}[gpu.upper()]
    print(fn.remote(tests=tests, duration=duration))
