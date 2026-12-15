"""One-minute probe: does a Modal GPU container give us NVDEC (hardware video decode)?

  MODAL_PROFILE=other-account modal run gpu/probe.py            # T4 (cheapest)
  MODAL_PROFILE=other-account modal run gpu/probe.py --gpu L4

Why first: NVIDIA's runtime only mounts the decoder library (libnvcuvid) when the container is given the
"video" driver capability. If Modal doesn't, the whole GPU-decode plan changes, so check before building on it.
"""
import modal

app = modal.App("video-stream-probe")

image = (
    modal.Image.debian_slim(python_version="3.11")
    .apt_install("ffmpeg")
    .pip_install("av==18.1.1")
    .env({"NVIDIA_DRIVER_CAPABILITIES": "compute,utility,video"})
)


def _probe() -> dict:
    import os
    import subprocess
    import time

    def sh(cmd: str) -> str:
        r = subprocess.run(cmd, shell=True, capture_output=True, text=True)
        return (r.stdout + r.stderr).strip()

    out = {
        "gpu": sh("nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv,noheader"),
        "NVIDIA_DRIVER_CAPABILITIES": os.environ.get("NVIDIA_DRIVER_CAPABILITIES"),
        "libnvcuvid (NVDEC library)": sh("ldconfig -p | grep -i nvcuvid | head -2; find / -name 'libnvcuvid.so*' 2>/dev/null | head -2"),
        "cpus / memory": sh("nproc") + " cpus, " + sh("free -g | awk '/Mem:/ {print $2\" GB\"}'"),
        "ffmpeg": sh("ffmpeg -version | head -1"),
        "ffmpeg hwaccels": sh("ffmpeg -hide_banner -hwaccels | tail -n +2 | tr '\\n' ' '"),
    }
    sh("ffmpeg -y -loglevel error -f lavfi -i testsrc2=size=1920x1080:rate=25 -t 20 -c:v libx264 -preset ultrafast -g 50 -bf 0 /tmp/t.mp4")
    for name, args in [("cpu decode", ""), ("nvdec decode", "-hwaccel cuda -hwaccel_output_format cuda")]:
        t = time.time()
        log = sh(f"ffmpeg -hide_banner -benchmark {args} -i /tmp/t.mp4 -f null - 2>&1")
        out[name] = f"{500 / (time.time() - t):.0f} fps wall | " + " ".join(
            l.strip() for l in log.splitlines() if "bench:" in l or "rror" in l)[:300]

    import av
    from av.codec.hwaccel import HWAccel, hwdevices_available
    out["pyav hw devices"] = str(hwdevices_available())
    try:
        t = time.time()
        with av.open("/tmp/t.mp4", hwaccel=HWAccel(device_type="cuda", allow_software_fallback=False)) as c:
            n = 0
            for f in c.decode(video=0):
                n += 1
                if n == 1:
                    fmt = f.format.name
                    img = f.reformat(width=640, height=360, format="bgr24").to_ndarray()
        out["pyav cuda decode"] = f"OK: {n} frames, {n / (time.time() - t):.0f} fps, frame format {fmt}, sample {img.shape}"
    except Exception as e:  # noqa: BLE001
        out["pyav cuda decode"] = f"FAILED: {type(e).__name__}: {e}"[:300]
    return out


@app.function(gpu="T4", image=image, timeout=300)
def probe_t4():
    return _probe()


@app.function(gpu="L4", image=image, timeout=300)
def probe_l4():
    return _probe()


@app.local_entrypoint()
def main(gpu: str = "T4"):
    res = (probe_l4 if gpu.upper() == "L4" else probe_t4).remote()
    for k, v in res.items():
        print(f"{k:28} {v}")
