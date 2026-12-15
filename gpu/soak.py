"""Soak test on a Modal L4: rig + Toxiproxy + supervised pipeline (G config: 30 cams x 25 fps) + chaos.

  P=MODAL_PROFILE=other-account
  env $P modal run gpu/soak.py --hours 0.15 --label L4-smoke --chaos-every 60 --chaos-scale 0.3   # ~$0.30 check
  env $P modal run --detach gpu/soak.py --hours 4 --label L4-4h                                     # ~$6.50
  env $P modal volume get video-stream-data /soak/<label>/ results/soak-<label>/
  memory A/B (1 h, NVR restart every ~5 min; workers 1,3,5 with MALLOC_ARENA_MAX=2, 0,2,4 as before):
  env $P python3 gpu/launch_soak.py --hours 1 --label L4-memtest --chaos-every 300 --chaos-types nvr_restart \
      --extra "--worker-env 1,3,5:MALLOC_ARENA_MAX=2"

Same image as gpu/suite.py plus Toxiproxy and prometheus-client. The run folder and report are copied to the
`video-stream-data` volume every 10 minutes, so a crash or timeout keeps everything up to that point.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import modal

ROOT = Path(__file__).resolve().parent.parent
SRC, WORK = "/root/project", "/work"
vol = modal.Volume.from_name("video-stream-data", create_if_missing=True)
app = modal.App("video-stream-soak")

image = (
    modal.Image.debian_slim(python_version="3.11")
    .apt_install("ffmpeg", "curl", "procps")
    .run_commands(
        "curl -sL https://github.com/bluenviron/mediamtx/releases/download/v1.22.1/mediamtx_v1.22.1_linux_amd64.tar.gz"
        " | tar -xz -C /usr/local/bin mediamtx",
        "curl -sL -o /usr/local/bin/toxiproxy-server"
        " https://github.com/Shopify/toxiproxy/releases/download/v2.13.0/toxiproxy-server-linux-amd64"
        " && chmod +x /usr/local/bin/toxiproxy-server && toxiproxy-server -version",
    )
    .pip_install("ultralytics", "supervision", "trackers", "av==18.1.1", "psutil", "numpy", "onnx", "onnxslim",
                 "prometheus-client", "matplotlib")
    .env({"NVIDIA_DRIVER_CAPABILITIES": "compute,utility,video"})
    .add_local_dir(ROOT / "pipeline", f"{SRC}/pipeline", ignore=["__pycache__"])
    .add_local_dir(ROOT / "rig", f"{SRC}/rig", ignore=["footage", ".rig", "*.key", "*.crt", "__pycache__"])
    .add_local_dir(ROOT / "scripts", f"{SRC}/scripts", ignore=["__pycache__"])
    .add_local_file(ROOT / "soak.py", f"{SRC}/soak.py")
    .add_local_file(ROOT / "models" / "yolo11n.pt", f"{SRC}/models/yolo11n.pt")
)


def _workdir():
    import os
    if not os.path.exists(WORK):
        shutil.copytree(SRC, WORK)
    if not os.path.exists(f"{WORK}/rig/footage"):
        os.symlink("/data/footage", f"{WORK}/rig/footage")


def _export_tensorrt() -> str:
    """Same as gpu/suite.py: FP16, dynamic batch up to 8 (a batch-32 engine ran 6 workers out of GPU memory).
    Built in a separate process: done in-process, torch + the TensorRT builder kept 6.9 GB resident in this
    function's process for the whole soak, memory the workers could need over 4 hours."""
    t = time.time()
    code = (f"from ultralytics import YOLO; YOLO('{WORK}/models/yolo11n.pt').export(format='engine', half=True, "
            "dynamic=True, batch=8, imgsz=640, device=0, verbose=False)")
    subprocess.run([sys.executable, "-c", code], cwd=WORK, check=True)
    if not Path(f"{WORK}/models/yolo11n.engine").exists():
        raise RuntimeError("TensorRT export finished but no engine file was written")
    import psutil
    rss = psutil.Process().memory_info().rss / 1e6
    return f"TensorRT engine built in {time.time() - t:.0f}s (function process RSS now {rss:.0f} MB)"


def _sync(label: str):
    """Copy the run folder + report to the volume (skipping the SQLite WAL side files) and commit."""
    run, res = Path(f"{WORK}/runs/soak-{label}"), Path(f"{WORK}/results/soak-{label}")
    dest = Path(f"/data/soak/{label}")
    if run.exists():
        shutil.copytree(run, dest / "run", dirs_exist_ok=True, ignore=shutil.ignore_patterns("*.db-wal", "*.db-shm"))
    if res.exists():
        shutil.copytree(res, dest / "report", dirs_exist_ok=True)
    vol.commit()


@app.function(image=image, gpu="L4", volumes={"/data": vol}, cpu=16, memory=32768, timeout=6 * 3600)
def soak_l4(hours: float = 4.0, label: str = "L4-4h", chaos_every: float = 480, chaos_scale: float = 1.0,
            chaos_types: str = "", extra: str = "") -> str:
    _workdir()
    log = [_export_tensorrt()]
    print(log[-1], flush=True)
    cmd = [sys.executable, "soak.py", "--label", label, "--hours", str(hours), "--config", "g25",
           "--chaos-every", str(chaos_every), "--chaos-scale", str(chaos_scale)]
    if chaos_types:
        cmd += ["--chaos-types", chaos_types]
    if extra:
        cmd += [f"--extra={extra}"]
    proc = subprocess.Popen(cmd, cwd=WORK, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    done = threading.Event()

    def syncer():
        while not done.wait(600):
            _sync(label)
    threading.Thread(target=syncer, daemon=True).start()
    for line in proc.stdout:
        if "objc[" not in line:
            log.append(line.rstrip())
            print(line.rstrip(), flush=True)
    proc.wait()
    done.set()
    _sync(label)
    report = Path(f"{WORK}/results/soak-{label}/SOAK.md")
    return report.read_text() if report.exists() else "\n".join(log[-40:])


@app.local_entrypoint()
def main(hours: float = 4.0, label: str = "L4-4h", chaos_every: float = 480, chaos_scale: float = 1.0):
    print(soak_l4.remote(hours=hours, label=label, chaos_every=chaos_every, chaos_scale=chaos_scale))
