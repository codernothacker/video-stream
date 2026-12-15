#!/usr/bin/env python3
"""rig.py: a fake building NVR. N looping RTSP cameras you can break on purpose.

  python rig.py server start | stop          # start/stop MediaMTX (the "NVR")
  python rig.py up 30 [--streams main,sub]    # cameras 1..30 start publishing
  python rig.py status                        # what the NVR sees: ready?, readers, live bitrate
  python rig.py probe [--stream main] [--seconds 5]   # read every stream like a client and measure it
  python rig.py kill 7  /  restore 7          # camera 7 goes offline / comes back
  python rig.py flap 7 --down 30 --up 60 --times 3    # camera 7 drops out repeatedly
  python rig.py down                          # stop all cameras
  python rig.py links up 30 / links down      # per-camera Toxiproxy "cables" on ports 9001..9030

Stream URLs follow the Hikvision NVR pattern, so your pipeline is written against real-looking URLs:
  rtsp://127.0.0.1:8554/Streaming/Channels/701   camera 7, main stream
  rtsp://127.0.0.1:8554/Streaming/Channels/702   camera 7, sub stream
Only the Python standard library is used.
"""
import argparse
import json
import os
import shutil
import signal
import statistics
import subprocess
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FOOTAGE = ROOT / "footage" / "cams"
STATE = ROOT / ".rig"
PIDS = STATE / "pids"
LOGS = STATE / "logs"
HOST = os.environ.get("RIG_HOST", "127.0.0.1")
RTSP = f"rtsp://{HOST}:8554"
API = "http://127.0.0.1:9997"
STREAM_TYPE = {"main": 1, "sub": 2}


def channel_path(cam: int, stream: str) -> str:
    # Hikvision rule: id = channel * 100 + stream type (1 = main, 2 = sub)
    return f"Streaming/Channels/{cam * 100 + STREAM_TYPE[stream]}"


def url(cam: int, stream: str) -> str:
    return f"{RTSP}/{channel_path(cam, stream)}"


# ---------- process bookkeeping ----------

def pidfile(name: str) -> Path:
    return PIDS / f"{name}.pid"


def alive(pid: int) -> bool:
    try:
        # If it's our own child (e.g. restarted by `flap`), reap it, or it lingers as a zombie that still "exists".
        if os.waitpid(pid, os.WNOHANG)[0] == pid:
            return False
    except ChildProcessError:
        pass  # started by an earlier rig.py run: not our child
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def running(name: str):
    f = pidfile(name)
    if f.exists():
        pid = int(f.read_text())
        if alive(pid):
            return pid
        f.unlink()
    return None


def spawn(name: str, cmd: list[str]) -> int:
    PIDS.mkdir(parents=True, exist_ok=True)
    LOGS.mkdir(parents=True, exist_ok=True)
    log = open(LOGS / f"{name}.log", "a")
    log.write(f"\n=== {time.strftime('%F %T')} start: {' '.join(cmd)}\n")
    log.flush()
    # New session = new process group, so stopping it also stops the ffmpeg child.
    p = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    pidfile(name).write_text(str(p.pid))
    return p.pid


def stop(name: str) -> bool:
    pid = running(name)
    if not pid:
        return False
    try:
        os.killpg(pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    for _ in range(30):
        if not alive(pid):
            break
        time.sleep(0.1)
    else:
        try:
            os.killpg(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    pidfile(name).unlink(missing_ok=True)
    return True


def cam_names():
    return sorted(p.stem for p in PIDS.glob("cam*.pid")) if PIDS.exists() else []


# ---------- the NVR (MediaMTX) ----------

def server(args):
    if args.action == "start":
        if running("mediamtx"):
            print("mediamtx already running")
            return
        if not shutil.which("mediamtx"):
            sys.exit("mediamtx not found: install it first (brew install mediamtx, or the release binary on Linux)")
        spawn("mediamtx", ["mediamtx", str(ROOT / "mediamtx.yml")])
        for _ in range(50):
            if api_get("/v3/paths/list") is not None:
                print(f"mediamtx up: RTSP {RTSP}, API {API}, metrics http://127.0.0.1:9998/metrics")
                return
            time.sleep(0.1)
        sys.exit(f"mediamtx did not come up; see {LOGS / 'mediamtx.log'}")
    else:
        print("mediamtx stopped" if stop("mediamtx") else "mediamtx was not running")


def api_get(path: str):
    try:
        with urllib.request.urlopen(API + path, timeout=2) as r:
            return json.load(r)
    except Exception:
        return None


# ---------- cameras ----------

def camera_cmd(cam: int, stream: str) -> list[str]:
    src = FOOTAGE / f"cam{cam:02d}_{stream}.mp4"
    if not src.exists():
        sys.exit(f"missing {src}: run prepare_footage.sh first")
    ff = (
        f'ffmpeg -hide_banner -loglevel warning -re -stream_loop -1 -i "{src}" '
        f'-c copy -f rtsp -rtsp_transport tcp "{RTSP}/{channel_path(cam, stream)}"'
    )
    # A real camera reconnects by itself when the NVR drops it; this loop does the same.
    return ["bash", "-c", f'while true; do {ff}; echo "publisher exited ($?), reconnecting in 2s"; sleep 2; done']


def start_cam(cam: int, streams):
    for s in streams:
        name = f"cam{cam:02d}_{s}"
        if not running(name):
            spawn(name, camera_cmd(cam, s))


def stop_cam(cam: int) -> bool:
    stopped = False
    for s in STREAM_TYPE:
        stopped |= stop(f"cam{cam:02d}_{s}")
    return stopped


def layout():
    # what `up` was asked for, so restore/status know what *should* be running
    f = STATE / "layout.json"
    return json.loads(f.read_text()) if f.exists() else {"n": 0, "streams": ["main", "sub"]}


def streams_of(cam: int):
    return layout()["streams"]


def up(args):
    if not running("mediamtx"):
        sys.exit("start the NVR first: python rig.py server start")
    streams = args.streams.split(",")
    STATE.mkdir(exist_ok=True)
    (STATE / "layout.json").write_text(json.dumps({"n": args.n, "streams": streams}))
    for cam in range(1, args.n + 1):
        start_cam(cam, streams)
    time.sleep(args.settle)
    print(f"{args.n} cameras x {streams} publishing. Example: {url(1, streams[0])}")
    status(argparse.Namespace(sample=2.0))


def down(_args):
    (STATE / "layout.json").unlink(missing_ok=True)
    names = cam_names()
    for n in names:
        stop(n)
    print(f"stopped {len(names)} publishers")


def kill(args):
    print(f"cam{args.cam:02d} offline" if stop_cam(args.cam) else f"cam{args.cam:02d} was not running")


def restore(args):
    start_cam(args.cam, streams_of(args.cam))
    print(f"cam{args.cam:02d} back online")


def flap(args):
    for i in range(1, args.times + 1):
        stop_cam(args.cam)
        print(f"{time.strftime('%T')} cam{args.cam:02d} DOWN ({i}/{args.times}) for {args.down}s", flush=True)
        time.sleep(args.down)
        start_cam(args.cam, streams_of(args.cam))
        print(f"{time.strftime('%T')} cam{args.cam:02d} UP for {args.up}s", flush=True)
        time.sleep(args.up)


# ---------- per-camera "cables" (Toxiproxy) ----------
# Camera N is also reachable at rtsp://127.0.0.1:(9000+N)/... through its own proxy, so chaos can freeze or
# throttle one camera's link without touching the others (M1 experiments 3 and 4, as code). TCP only.

TOXI = "http://127.0.0.1:8474"


def toxi(method: str, path: str, body: dict | None = None):
    req = urllib.request.Request(TOXI + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=5) as r:
        data = r.read()
        return json.loads(data) if data else None


def toxi_up() -> bool:
    try:
        toxi("GET", "/version")
        return True
    except Exception:
        return False


def links(args):
    if args.action == "up":
        if not toxi_up():
            if not shutil.which("toxiproxy-server"):
                sys.exit("toxiproxy-server not found: brew install toxiproxy (or the release binary on Linux)")
            spawn("toxiproxy", ["toxiproxy-server", "-host", "127.0.0.1", "-port", "8474"])
            for _ in range(50):
                if toxi_up():
                    break
                time.sleep(0.1)
        existing = {p for p in (toxi("GET", "/proxies") or {})}
        for cam in range(1, args.n + 1):
            name = f"cam{cam:02d}"
            if name not in existing:
                toxi("POST", "/proxies", {"name": name, "listen": f"127.0.0.1:{9000 + cam}",
                                          "upstream": "127.0.0.1:8554", "enabled": True})
        print(f"{args.n} camera links up: camera N at rtsp://127.0.0.1:(9000+N)/Streaming/Channels/...")
    else:
        if toxi_up():
            for name in toxi("GET", "/proxies") or {}:
                toxi("DELETE", f"/proxies/{name}")
        print("links removed" if stop("toxiproxy") else "links removed (toxiproxy left running)")


def toxic_add(cam: int, name: str, kind: str, attributes: dict):
    toxi("POST", f"/proxies/cam{cam:02d}/toxics",
         {"name": name, "type": kind, "stream": "downstream", "toxicity": 1.0, "attributes": attributes})


def toxic_remove(cam: int, name: str):
    try:
        toxi("DELETE", f"/proxies/cam{cam:02d}/toxics/{name}")
    except Exception:
        pass


# ---------- looking at it ----------

def status(args):
    a = api_get("/v3/paths/list?itemsPerPage=1000")
    if a is None:
        sys.exit("NVR API not reachable: is mediamtx running? (python rig.py server start)")
    time.sleep(args.sample)
    b = api_get("/v3/paths/list?itemsPerPage=1000") or {"items": []}
    before = {p["name"]: p.get("bytesReceived", 0) for p in a["items"]}
    rows, total = [], 0.0
    for p in sorted(b["items"], key=lambda p: p["name"]):
        mbps = (p.get("bytesReceived", 0) - before.get(p["name"], 0)) * 8 / args.sample / 1e6
        total += mbps
        rows.append((p["name"], "yes" if p.get("ready") else "NO", len(p.get("readers", [])), mbps))
    print(f"{'path':28} {'ready':5} {'readers':7} {'Mbit/s':>7}")
    for name, ready, readers, mbps in rows:
        print(f"{name:28} {ready:5} {readers:7} {mbps:7.2f}")
    lay = layout()
    expected = {channel_path(c, s): f"cam{c:02d} {s}" for c in range(1, lay["n"] + 1) for s in lay["streams"]}
    missing = [f"{expected[p]} ({p})" for p in expected if p not in {r[0] for r in rows}]
    for m in missing:
        print(f"MISSING  {m}")
    print(f"\n{len(rows)}/{len(expected)} expected paths live on the NVR, total in: {total:.1f} Mbit/s")


def probe_one(cam: int, stream: str, seconds: float):
    """Read the stream the way a client would and measure what actually arrives."""
    u = url(cam, stream)
    cmd = [
        "ffprobe", "-v", "error", "-rtsp_transport", "tcp", "-timeout", "5000000",
        "-select_streams", "v:0",
        "-show_entries", "stream=codec_name,width,height:packet=pts_time,size,flags",
        "-read_intervals", f"%+{seconds}", "-of", "json", u,
    ]
    t0 = time.time()
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=seconds + 15)
    except subprocess.TimeoutExpired:
        return {"cam": cam, "ok": False, "err": "timed out"}
    if out.returncode != 0:
        return {"cam": cam, "ok": False, "err": out.stderr.strip().splitlines()[-1] if out.stderr.strip() else "error"}
    d = json.loads(out.stdout)
    pk = [p for p in d.get("packets", []) if p.get("pts_time") not in (None, "N/A")]
    st = (d.get("streams") or [{}])[0]
    if len(pk) < 2:
        return {"cam": cam, "ok": False, "err": "no packets"}
    ts = [float(p["pts_time"]) for p in pk]
    span = max(ts) - min(ts)
    keys = [i for i, p in enumerate(pk) if "K" in p.get("flags", "")]
    gaps = [b - a for a, b in zip(keys, keys[1:])]
    return {
        "cam": cam, "ok": True, "codec": st.get("codec_name"), "res": f"{st.get('width')}x{st.get('height')}",
        "fps": (len(pk) - 1) / span if span else 0.0,
        "gop": statistics.mean(gaps) if gaps else None,
        "mbps": sum(int(p["size"]) for p in pk) * 8 / span / 1e6 if span else 0.0,
        "wall_s": time.time() - t0,
    }


def probe(args):
    cams = list(range(1, layout()["n"] + 1))  # every camera that *should* exist, so dead ones show up as FAILED
    if not cams:
        sys.exit("no cameras: run `python rig.py up N` first")
    with ThreadPoolExecutor(max_workers=len(cams)) as pool:
        results = list(pool.map(lambda c: probe_one(c, args.stream, args.seconds), cams))
    print(f"{'cam':5} {'codec':6} {'res':10} {'fps':>6} {'GOP':>5} {'Mbit/s':>7} {'took':>6}")
    bad = 0
    for r in results:
        if not r["ok"]:
            bad += 1
            print(f"cam{r['cam']:02d} FAILED: {r['err']}")
            continue
        gop = f"{r['gop']:.0f}" if r["gop"] else "-"
        print(f"cam{r['cam']:02d} {r['codec']:6} {r['res']:10} {r['fps']:6.1f} {gop:>5} {r['mbps']:7.2f} {r['wall_s']:5.1f}s")
    ok = [r for r in results if r["ok"]]
    print(f"\n{len(ok)}/{len(results)} streams OK; total {sum(r['mbps'] for r in ok):.1f} Mbit/s "
          f"({args.stream} stream, measured over {args.seconds}s)")
    sys.exit(1 if bad else 0)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("server"); s.add_argument("action", choices=["start", "stop"]); s.set_defaults(fn=server)
    s = sub.add_parser("up"); s.add_argument("n", type=int); s.add_argument("--streams", default="main,sub")
    s.add_argument("--settle", type=float, default=3.0); s.set_defaults(fn=up)
    s = sub.add_parser("down"); s.set_defaults(fn=down)
    s = sub.add_parser("status"); s.add_argument("--sample", type=float, default=2.0); s.set_defaults(fn=status)
    s = sub.add_parser("probe"); s.add_argument("--stream", default="main", choices=list(STREAM_TYPE))
    s.add_argument("--seconds", type=float, default=5.0); s.set_defaults(fn=probe)
    s = sub.add_parser("kill"); s.add_argument("cam", type=int); s.set_defaults(fn=kill)
    s = sub.add_parser("restore"); s.add_argument("cam", type=int); s.set_defaults(fn=restore)
    s = sub.add_parser("links"); s.add_argument("action", choices=["up", "down"]); s.add_argument("n", type=int, nargs="?", default=30)
    s.set_defaults(fn=links)
    s = sub.add_parser("flap"); s.add_argument("cam", type=int); s.add_argument("--down", type=float, default=30)
    s.add_argument("--up", type=float, default=60); s.add_argument("--times", type=int, default=3); s.set_defaults(fn=flap)
    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
