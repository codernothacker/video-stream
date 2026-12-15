# M1: Replay rig: a fake building NVR you can break on purpose

> Phase 1 of [ROADMAP.md](../ROADMAP.md). Every step says **what** you do, **why** you do it, **how** (exact commands), and **what you should see**.
> All code and commands here were run on a Mac (Apple silicon, Homebrew ffmpeg 9.1, MediaMTX 1.22.1, Toxiproxy 2.13.0). The "what you should see" numbers come from those runs.

---

## 0. What you're building, and why it comes first

```
 footage/cams/*.mp4                    MediaMTX  = the "NVR"                 your pipeline (M2 onwards)
 (pre-encoded once)                    rtsp://127.0.0.1:8554                 reads rtsp://…/Streaming/Channels/101
        │                              API :9997   metrics :9998                      ▲
        ▼                                        ▲                                    │
 60 publisher processes  ──RTSP push (TCP)──────┘└───────── RTSP pull ───────────────┤
 (30 cameras × main + sub,                                                            │
  ffmpeg -re -stream_loop -1 -c copy)        Toxiproxy :9001-9030 ── "bad cable" ─────┘
                                             per camera: freeze, throttle, cut
```

**What:** a machine that pretends to be a building: 30 IP cameras, each with a main stream (1080p) and a sub stream (360p), served by an NVR at real-looking URLs. Any camera, cable or the NVR itself can fail on command.

**Why it comes first:**
1. **You can't test "30 cameras" without 30 cameras.** The job is "take the pipeline from 4 live streams to 30". Every milestone after this one is measured against this rig.
2. **Repeatable input = fair comparisons.** In M4 you'll make changes and claim "this got 2× faster". That claim only means something if the input is identical every run. Live cameras never are; a replay rig is.
3. **Failures on demand.** Real buildings break in specific ways: a camera reboots, a cable degrades, the NVR restarts, the link saturates. To survive 72 hours (M9) you have to make each failure happen on purpose and watch what your code does.
4. **They do exactly this.** The JD says their pipeline "runs live on four replayed camera streams" and asks you to build "replay rigs, load tests, and dashboards". Their trial is "a simulated building with eight live cameras". This milestone is the first tool in that kit.

**What you'll have at the end:** `rig/` with three files (`prepare_footage.sh`, `mediamtx.yml`, `rig.py`), 30 cameras running at once, measured numbers, five failure experiments written up, and the first entries in `WHAT_BROKE.md`.

**Rough time:** reading ~1 day, building and experiments ~1–2 days.

---

## Part A: Learn first (and why each piece matters)

Read in this order. For each item, here's *why* it's on the list and what you must be able to explain afterwards. Part B's exercises will make you prove each idea on your own rig.

### A1. [Digital video introduction](https://github.com/leandromoreira/digital_video_introduction)
- **Why:** your pipeline's first job is decoding. Decode cost, latency and the damage a lost packet does all come from how codecs compress video.
- **Read:** from the start up to and including how a codec works. Skim the deep maths.
- **Be able to explain:** I, P and B frames; why a decoder can't start on a P-frame; why bitrate, resolution and fps are separate knobs; why H.265 gives a smaller stream that costs more to decode.

### A2. [AWS: Back to basics, GOPs explained](https://aws.amazon.com/blogs/media/part-1-back-to-basics-gops-explained/)
- **Why:** the GOP (keyframe interval) decides two things you'll care about. How long a reconnecting reader waits before it gets a picture, and how far corruption from one lost packet spreads.
- **Be able to explain:** what "GOP = 50 at 25 fps" means in seconds, and why a fixed GOP makes measurement easier.

### A3. [FFmpeg libav tutorial](https://github.com/leandromoreira/ffmpeg-libav-tutorial)
- **Why:** every tool you'll touch (OpenCV, PyAV, GStreamer, DeepStream) does *demux → decode → frames* underneath. Knowing the stages lets you read errors like `Missing reference picture` or `Failed reading RTSP data: End of file` and know which stage failed.
- **Read:** the intro (video / audio / codec / container), the command-line crash course, and chapter 0 ("hello world").
- **Be able to explain:** container vs codec (`.mp4` vs H.264), packet vs frame, and what `-c copy` skips.

### A4. RTSP and RTP: [Wowza: RTSP explained](https://www.wowza.com/blog/rtsp-the-real-time-streaming-protocol-explained) and [Cardinal Peak: the many ways to stream with RTP/RTSP](https://www.cardinalpeak.com/blog/the-many-ways-to-stream-video-using-rtp-and-rtsp)
- **Why:** RTSP is the language between the building's NVR and your pipeline. Failures show up differently on the control side (RTSP: a 404, a refused connection) than on the media side (RTP: silence, gaps, corruption).
- **Be able to explain:** DESCRIBE / SETUP / PLAY; that RTSP is control and RTP carries the video; RTP over UDP vs TCP-interleaved, and what packet loss does to each.

### A5. [Hikvision RTSP URL guide](https://us-legacy.hikvision.com/sites/default/files/tb/tb_rtsp_and_http_urls_120915us.pdf)
- **Why:** at a real site you'll be handed URLs like `rtsp://nvr/Streaming/Channels/701`. Your rig uses the same pattern, so your pipeline's config looks real from day one.
- **Be able to explain:** channel ID = camera × 100 + stream type (1 = main, 2 = sub). So `1202` is camera 12's sub stream.

### A6. [MediaMTX README](https://github.com/bluenviron/mediamtx)
- **Why:** it's the NVR stand-in. You need to know publish vs read, paths, the control API and the metrics endpoint (M6 uses it).

<details>
<summary><b>Self-check before you build</b> (click for answers once you've tried)</summary>

1. *A reader connects to a camera halfway through a GOP. What does it see first?* Packets it can't decode, until the next keyframe arrives (you'll measure 0.4–0.9 s in Step 7).
2. *Why does `-c copy` make the rig cheap?* It moves compressed packets without decoding or encoding them. 60 streams used about half of one CPU core.
3. *Same 2 % packet loss: what happens on RTP/UDP vs RTP/TCP?* UDP: missing data, so smeared or grey blocks until the next keyframe. TCP: no corruption, but retransmission causes stalls and growing delay.
4. *30 cameras at 4 Mbit/s: how much traffic, and how much storage per day?* 120 Mbit/s, and 120 × 86,400 ÷ 8 ≈ 1.3 TB/day.
</details>

---

## Part B: Build it, step by step

### Step 1: Project layout and tools

**What:** create the folders and install ffmpeg, MediaMTX and Toxiproxy.

**Why each tool:**
| Tool | Role in the rig | Why this one |
|---|---|---|
| **ffmpeg / ffprobe** | encodes camera-like files; plays each "camera"; probes streams | it's what everything else is built on, and you'll use it to debug every milestone |
| **MediaMTX** | the NVR: accepts 60 published streams and serves them over RTSP | a single binary with no dependencies, an HTTP API, and Prometheus metrics built in |
| **Toxiproxy** | a "bad cable" per camera: freeze, throttle, cut | works on macOS (Linux `tc netem` doesn't); a per-camera TCP proxy you control from the CLI |

**Do (Mac):**
```bash
brew install ffmpeg mediamtx toxiproxy
cd ~/Developer/video-stream
mkdir -p rig/footage/raw docs results
git init          # if you haven't; you'll commit results as you go
```
Create **`.gitignore`** in the project root. Video files and runtime state don't belong in git:
```gitignore
rig/footage/
rig/.rig/
```

**Check:**
```bash
ffmpeg -version | head -1      # ffmpeg version 9.x …
mediamtx --version             # v1.22.x
toxiproxy-cli --version        # 2.13.x
```
> On Homebrew, ffmpeg has **no `drawtext` filter**, so you can't burn "cam07 / frame#" into the picture. That's optional, and most Linux builds have it.

---

### Step 2: Get source footage

**What:** one or more video clips that the 30 cameras will show.

**Why synthetic first:** the rig doesn't care what's in the picture. Decode load comes from resolution, fps and bitrate, all of which *you* set in Step 3. A test pattern unblocks you now.
**Why real footage next:** from M2 on, the detector needs people in the frame.

**Do (now):** a 20-second moving test pattern:
```bash
cd rig
ffmpeg -hide_banner -loglevel error -y -f lavfi -i testsrc2=size=1280x720:rate=30 -t 20 \
  -c:v libx264 -pix_fmt yuv420p footage/raw/test_source.mp4
```

**Do (before M2):** add real clips of people walking indoors to `footage/raw/`:
- **MOT17** ([motchallenge.net](https://motchallenge.net/)) ships image sequences. Turn one into a video. Check `seqinfo.ini` in each sequence for its `frameRate`:
  ```bash
  ffmpeg -framerate 30 -i MOT17-04-SDP/img1/%06d.jpg -c:v libx264 -pix_fmt yuv420p footage/raw/mot17_04.mp4
  ```
- **WILDTRACK / MMPTrack / AI City** (see ROADMAP): use these when you reach cross-camera work (M7), since their cameras watch the same space.
- Any freely licensed indoor footage works for M1–M2. Check the licence before you put it in a public repo.

---

### Step 3: Make camera-like files (`prepare_footage.sh`)

**What:** re-encode the source clips **once, offline** into `camNN_main.mp4` (1080p) and `camNN_sub.mp4` (360p), with the same properties a real IP camera produces.

**Why pre-encode instead of encoding live:** if the rig encoded 60 streams live, it would use more CPU than your pipeline. Then you couldn't tell whether a slowdown came from your code or from the rig. Encoding once and then sending with `-c copy` (Step 5) makes the rig almost free: **48 % of one core for all 60 streams**, measured.

**Why each setting:**
| Setting | Value | Why |
|---|---|---|
| `fps=25` | 25 fps | A typical CCTV main stream rate. A fixed rate lets `probe` tell you if frames go missing. |
| scale + pad to 1920×1080 | 1080p | Most installed cameras' main stream. Decode cost grows with pixels, so test with the real size. |
| `libx264 -profile:v main` | H.264 | The most common codec on installed cameras. `CODEC=h265` is there because newer NVRs default to H.265 (smaller stream, heavier decode); test both in M4. |
| `-g 50 -keyint_min 50` | keyframe every 2 s | Cameras call this the "I-frame interval". It sets how long a (re)connecting reader waits for a picture and how far a lost packet's damage spreads. |
| `-sc_threshold 0` | no extra keyframes | Without it the encoder adds keyframes on scene changes and your GOP measurements stop being predictable. |
| `-bf 0` | no B-frames | Most cameras don't send B-frames. They add reordering delay and change decode order. |
| `-b:v 4M -maxrate 4M -bufsize 4M` | ~constant 4 Mbit/s | 30 × 4 = 120 Mbit/s, the top of the JD's "60 to 120 Mbit/s". Near-constant bitrate keeps bandwidth predictable. |
| `-pix_fmt yuv420p` | 4:2:0 | What cameras send and what hardware decoders (NVDEC) expect. |
| `-an` | no audio | Analytics doesn't use it; fewer tracks, fewer edge cases. |
| sub: 640×360, 15 fps, 512 kbit/s, GOP 30 | | What NVRs offer as the "sub stream". Whether detection on the sub stream is good enough is one of the biggest levers for reaching 30 cameras (M4). |
| `-ss <offset>` per camera | different start points | Cameras sharing one clip would otherwise show identical frames, which hides bugs like mixing up two cameras' data. |
| `split=2` | one decode, two encodes | Faster, and main and sub show the same moment, like a real camera. |
| `LOOP_SECONDS=60` | loop length | Longer loops mean fewer loop seams but bigger files (4 Mbit/s × 60 s ≈ 30 MB per camera). |

**Do:** create `rig/prepare_footage.sh`:
```bash
#!/usr/bin/env bash
# Turn any source clips into "camera-like" files, once, offline:
#   footage/cams/camNN_main.mp4  1920x1080, H.264, fixed GOP, no B-frames, ~4 Mbit/s
#   footage/cams/camNN_sub.mp4    640x360,  H.264, fixed GOP, no B-frames, ~512 kbit/s
#
# Usage:  ./prepare_footage.sh <num_cams> <source.mp4> [more sources...]
# Knobs (env vars): LOOP_SECONDS FPS SUB_FPS MAIN_BITRATE SUB_BITRATE CODEC(h264|h265) LABEL(1 = burn "camNN frame#" in)
set -euo pipefail

N_CAMS=${1:?usage: prepare_footage.sh <num_cams> <source_video>...}; shift
SOURCES=("$@")
[ ${#SOURCES[@]} -gt 0 ] || { echo "give at least one source video"; exit 1; }

OUT=${OUT:-footage/cams}
LOOP_SECONDS=${LOOP_SECONDS:-60}
FPS=${FPS:-25}
SUB_FPS=${SUB_FPS:-15}
MAIN_BITRATE=${MAIN_BITRATE:-4M}
SUB_BITRATE=${SUB_BITRATE:-512k}
CODEC=${CODEC:-h264}
LABEL=${LABEL:-0}
mkdir -p "$OUT"

# Encoder settings that make a file behave like an IP camera:
#   -g / -keyint_min : a keyframe exactly every 2 seconds (cameras call this the "I-frame interval")
#   -sc_threshold 0  : no extra keyframes on scene cuts, so the GOP stays fixed
#   -bf 0            : no B-frames, like most cameras (lower latency)
#   maxrate/bufsize  : roughly constant bitrate, like a camera set to CBR
encoder() {  # $1 = bitrate, $2 = gop
  if [ "$CODEC" = "h265" ]; then
    echo "-c:v libx265 -preset veryfast -pix_fmt yuv420p -b:v $1 -maxrate $1 -bufsize $1 -x265-params keyint=$2:min-keyint=$2:scenecut=0:bframes=0:log-level=error"
  else
    echo "-c:v libx264 -preset veryfast -profile:v main -pix_fmt yuv420p -b:v $1 -maxrate $1 -bufsize $1 -g $2 -keyint_min $2 -sc_threshold 0 -bf 0"
  fi
}

label_filter=""
if [ "$LABEL" = "1" ]; then
  if ffmpeg -hide_banner -filters 2>/dev/null | grep -q drawtext; then
    label_filter=",drawtext=text='CAMNAME %{n}':x=20:y=20:fontsize=40:fontcolor=white:box=1:boxcolor=black@0.6"
  else
    echo "note: this ffmpeg has no drawtext filter, so no burned-in labels (fine on Mac; most Linux builds have it)"
  fi
fi

for ((i = 1; i <= N_CAMS; i++)); do
  cam=$(printf "cam%02d" "$i")
  src=${SOURCES[$(( (i - 1) % ${#SOURCES[@]} ))]}

  # Start each camera at a different point in its source, so cameras sharing a clip don't show identical frames.
  dur=$(ffprobe -v error -show_entries format=duration -of default=nw=1:nk=1 "$src" | cut -d. -f1)
  offset=$(( dur > 1 ? ((i - 1) * 7) % dur : 0 ))

  vf="fps=$FPS,scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2,setsar=1${label_filter//CAMNAME/$cam}"
  echo "[$cam] from $(basename "$src") at +${offset}s -> ${cam}_main.mp4, ${cam}_sub.mp4"

  # One decode, two encodes: split the picture into a main and a sub stream.
  # shellcheck disable=SC2046
  ffmpeg -y -hide_banner -loglevel error -stats_period 5 \
    -stream_loop -1 -ss "$offset" -i "$src" \
    -filter_complex "[0:v]${vf},split=2[m][s];[s]fps=$SUB_FPS,scale=640:360[s2]" \
    -map "[m]"  -t "$LOOP_SECONDS" $(encoder "$MAIN_BITRATE" $((FPS * 2)))     -an "$OUT/${cam}_main.mp4" \
    -map "[s2]" -t "$LOOP_SECONDS" $(encoder "$SUB_BITRATE"  $((SUB_FPS * 2))) -an "$OUT/${cam}_sub.mp4"
done

echo "done: $(ls "$OUT" | wc -l | tr -d ' ') files in $OUT ($(du -sh "$OUT" | cut -f1))"
```
```bash
chmod +x prepare_footage.sh
LOOP_SECONDS=20 ./prepare_footage.sh 4 footage/raw/test_source.mp4     # start with 4 cameras
```

**What you should see:** about 3 s per camera for a 20 s loop. Each `camNN_main.mp4` is about 10 MB, which is 4 Mbit/s × 20 s.

**Check that the files really look like a camera.** This is a habit: *never trust a tool's output until you've measured it.*
```bash
# frame types: expect one I then 49 Ps, repeating (no B)
ffprobe -v error -select_streams v:0 -show_entries frame=pict_type -of csv=p=0 footage/cams/cam01_main.mp4 | head -60 | tr -d '\n'; echo
# keyframe positions: expect 1 51 101 151 …
ffprobe -v error -select_streams v:0 -show_entries frame=key_frame -of csv=p=0 footage/cams/cam01_main.mp4 | grep -n '^1' | cut -d: -f1 | head -6 | tr '\n' ' '; echo
ffprobe -v error -select_streams v:0 -show_entries stream=codec_name,profile,width,height,r_frame_rate,bit_rate,has_b_frames -of default=nw=1 footage/cams/cam01_main.mp4
```
Measured on the test run:
```
IPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPIPPPPPPPPP
1 51 101 151 201 251
codec_name=h264  profile=Main  width=1920  height=1080  has_b_frames=0  r_frame_rate=25/1  bit_rate=4020243
```

---

### Step 4: Configure the NVR (`mediamtx.yml`)

**What:** a minimal MediaMTX config: RTSP only, plus the API and metrics.

**Why each setting:**
| Setting | Why |
|---|---|
| `readTimeout` / `writeTimeout: 10s` | How long the NVR tolerates a silent publisher or a stuck reader before dropping it. You'll see the NVR's side of this in Experiment 4. |
| `rtspTransports: [udp, tcp]` | Let readers choose. You'll compare them in Experiment 6. Multicast is off because it isn't needed. |
| `rtmp/hls/webrtc/srt: false` | Fewer ports, less log noise. A building NVR speaks RTSP. |
| `api: true` on `127.0.0.1:9997` | `rig.py status` asks the NVR what it is receiving. Bound to localhost because it has no password. |
| `metrics: true` on `127.0.0.1:9998` | Prometheus metrics per path (bytes received, readers). In M6 you'll scrape this into Grafana for free. |
| `paths: all_others:` | Accept any path name, so cameras can publish to `Streaming/Channels/NNNN` with no per-camera config. |

**Do:** create `rig/mediamtx.yml`:
```yaml
# MediaMTX config for the replay rig: it plays the part of the building's NVR.
# Cameras (ffmpeg loops) publish into it; your pipeline reads from it.

logLevel: info            # set to debug to watch DESCRIBE / SETUP / PLAY go by

# How long the server waits on a silent connection before dropping it.
readTimeout: 10s
writeTimeout: 10s

# RTSP only; everything else is off.
rtsp: true
rtspAddress: :8554
rtspTransports: [udp, tcp]   # readers choose UDP or TCP; the rig publishes over TCP
rtmp: false
hls: false
webrtc: false
srt: false

# Control API (rig.py status uses it) and Prometheus metrics (you'll scrape this in M6).
api: true
apiAddress: 127.0.0.1:9997
metrics: true
metricsAddress: 127.0.0.1:9998

paths:
  all_others:
```

---

### Step 5: The rig controller (`rig.py`)

**What:** one CLI that starts and stops the NVR, starts N cameras, breaks and restores them, and measures everything.

**Why it's designed this way:**
| Decision | Why |
|---|---|
| **Hikvision-style URLs** (`Streaming/Channels/701`) | Your pipeline config looks exactly like a real site's from day one. |
| **One OS process per camera stream** | Isolation: killing camera 7 can't affect camera 8, just like real hardware. |
| **`-re`** | Sends at the video's own frame rate. Without it, ffmpeg pushes the file as fast as it can, which no camera does. |
| **`-stream_loop -1`** | A camera never ends. The loop seam is clean: measured 25.0 fps over 25 s across the seam. |
| **`-c copy`** | No re-encoding, so the rig stays cheap and never becomes your bottleneck. |
| **`-rtsp_transport tcp` for publishing** | Reliable delivery camera → NVR on the same host. Readers still choose their own transport. |
| **`bash while true` reconnect loop** | Real cameras reconnect after an NVR reboot. Measured: all 60 streams back within ~5 s of the NVR restarting. |
| **Process groups** (`start_new_session`, `killpg`) | Stopping a camera kills both the bash loop and its ffmpeg child. Otherwise you leak orphan publishers. |
| **PID files in `.rig/pids/`** | Separate commands (`up`, later `kill 7`) can control the same running cameras. |
| **`layout.json`** | Remembers what *should* be running, so `status` can say **MISSING** and `probe` reports dead cameras as FAILED, not silently skipped. |
| **`status` vs `probe`** | Two vantage points. `status` = what the **NVR receives** (from its API). `probe` = what a **client actually gets** (a real RTSP read). The gap between them is "where frames go missing", the idea behind M6's dashboard. |
| **`probe` sets `-timeout 5000000`** | Without a socket timeout a reader can hang forever (Experiment 3 proves it). |
| **`probe` reads all cameras in parallel** | 30 concurrent readers, like your pipeline will be. Testing one at a time hides contention. |
| **Standard library only** | Runs on the GPU box later with no `pip install`. |

**Do:** create `rig/rig.py`:
```python
#!/usr/bin/env python3
"""rig.py: a fake building NVR. N looping RTSP cameras you can break on purpose.

  python rig.py server start | stop          # start/stop MediaMTX (the "NVR")
  python rig.py up 30 [--streams main,sub]    # cameras 1..30 start publishing
  python rig.py status                        # what the NVR sees: ready?, readers, live bitrate
  python rig.py probe [--stream main] [--seconds 5]   # read every stream like a client and measure it
  python rig.py kill 7  /  restore 7          # camera 7 goes offline / comes back
  python rig.py flap 7 --down 30 --up 60 --times 3    # camera 7 drops out repeatedly
  python rig.py down                          # stop all cameras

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
    s = sub.add_parser("flap"); s.add_argument("cam", type=int); s.add_argument("--down", type=float, default=30)
    s.add_argument("--up", type=float, default=60); s.add_argument("--times", type=int, default=3); s.set_defaults(fn=flap)
    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
```

---

### Step 6: First light, with 4 cameras

**What:** start the NVR and 4 cameras, then confirm from both vantage points.

**Why:** start small. If something is wrong you want to see it with 8 streams, not 60.

**Do:**
```bash
python3 rig.py server start
python3 rig.py up 4
python3 rig.py probe --stream main
python3 rig.py probe --stream sub
```

**What you should see** (measured):
```
mediamtx up: RTSP rtsp://127.0.0.1:8554, API http://127.0.0.1:9997, metrics http://127.0.0.1:9998/metrics
4 cameras x ['main', 'sub'] publishing. Example: rtsp://127.0.0.1:8554/Streaming/Channels/101
path                         ready readers  Mbit/s
Streaming/Channels/101       yes         0    3.85
Streaming/Channels/102       yes         0    0.51
…
8/8 expected paths live on the NVR, total in: 18.0 Mbit/s

cam   codec  res           fps   GOP  Mbit/s   took
cam01 h264   1920x1080    25.0    50    4.06   5.2s
cam02 h264   1920x1080    25.0    50    4.08   5.2s
…
4/4 streams OK; total 16.0 Mbit/s (main stream, measured over 5.0s)
```
(The sub stream shows 640x360, 15.0 fps, GOP 30, ~0.52 Mbit/s.)

**Look at it with your own eyes:**
```bash
ffplay -rtsp_transport tcp rtsp://127.0.0.1:8554/Streaming/Channels/101
```
Or in VLC: *File → Open Network → paste the URL*. For a 2×2 mosaic of four sub streams, record 10 s to a file and open it:
```bash
B=rtsp://127.0.0.1:8554/Streaming/Channels
ffmpeg -rtsp_transport tcp -i $B/102 -rtsp_transport tcp -i $B/202 -rtsp_transport tcp -i $B/302 -rtsp_transport tcp -i $B/402 \
  -filter_complex "[0:v][1:v][2:v][3:v]xstack=inputs=4:layout=0_0|w0_0|0_h0|w0_h0[v]" -map "[v]" -t 10 -y mosaic.mp4 && open mosaic.mp4
```

---

### Step 7: Look inside the stream (Part A, proven on your rig)

**Why:** reading about GOPs and RTSP is not the same as seeing them. Each exercise turns one Part A idea into something you've measured.

**7a. Watch the RTSP handshake.** Set `logLevel: debug` in `mediamtx.yml`, then restart: `python3 rig.py down; python3 rig.py server stop; python3 rig.py server start; python3 rig.py up 4`. Run one `ffprobe` against `…/Channels/101` and look in `.rig/logs/mediamtx.log` for lines with `[c->s]`:
```
[c->s] OPTIONS  …/Channels/101        ← a camera publishing:
[c->s] ANNOUNCE …/Channels/101           ANNOUNCE (here's my SDP) → SETUP → RECORD
[c->s] SETUP    …/Channels/101/streamid=0
[c->s] RECORD   …/Channels/101
[c->s] OPTIONS  …/Channels/101        ← a client reading:
[c->s] DESCRIBE …/Channels/101           DESCRIBE (what's in it?) → SETUP → PLAY
[c->s] SETUP    …/Channels/101/trackID=0
```
**Why it matters:** when a real NVR misbehaves, you'll know which step failed (a 401 on DESCRIBE is credentials; a 404 is a wrong channel; a timeout after PLAY means media isn't flowing). Set `logLevel` back to `info` afterwards, because debug is very noisy with 60 streams.

**7b. Time to first picture.** Connect 5 times and count how many packets arrive before the first keyframe:
```bash
for i in 1 2 3 4 5; do
  ffprobe -v error -rtsp_transport tcp -select_streams v:0 -show_entries packet=flags -read_intervals %+3 -of csv=p=0 \
    rtsp://127.0.0.1:8554/Streaming/Channels/101 \
  | awk '{n++} /K/ && !k {k=n} END {printf "first keyframe at packet #%d -> %.2fs of undecodable video\n", k, (k-1)/25}'
  sleep 0.7
done
```
Measured: **0.44, 0.56, 0.68, 0.80, 0.92 s**. It depends on where in the 2 s GOP you join, so the worst case is about 2 s.
**Why it matters:** every reconnect costs you up to one GOP of blindness *on top of* the outage. With 30 cameras reconnecting after an NVR reboot, that's 30 cameras blind at once. Keep this number for M9.

**7c. UDP vs TCP reading.** Read the same camera both ways:
```bash
ffprobe -v error -rtsp_transport udp -show_entries stream=codec_name,width,height -of csv=p=0 rtsp://127.0.0.1:8554/Streaming/Channels/101
ffprobe -v error -rtsp_transport tcp -show_entries stream=codec_name,width,height -of csv=p=0 rtsp://127.0.0.1:8554/Streaming/Channels/101
```
Both work on a perfect local network. The difference only shows under packet loss (Experiment 6, on Linux).

---

### Step 8: Scale to 30 cameras

**What:** 30 cameras × (main + sub) = 60 streams, all read at once.

**Why:** this is the job's target number. You need to know the rig can produce it cleanly. Otherwise, when your pipeline drops frames in M2–M5, you won't know whether the rig or the pipeline is to blame.

**Do:**
```bash
python3 rig.py down
rm -rf footage/cams
LOOP_SECONDS=60 ./prepare_footage.sh 30 footage/raw/*.mp4        # ~5 min; uses every clip in raw/
python3 rig.py up 30 --settle 5
ps -axo %cpu,comm | awk '/ffmpeg|mediamtx/ {s+=$1; n++} END {printf "rig CPU: %.0f%% of one core across %d processes\n", s, n}'
python3 rig.py probe --stream main --seconds 10
python3 rig.py probe --stream sub  --seconds 10
```

**What you should see** (measured, with 20 s loops):
```
60/60 expected paths live on the NVR, total in: 136.0 Mbit/s
rig CPU: 48% of one core across 61 processes
30/30 streams OK; total 120.7 Mbit/s (main stream, measured over 10.0s)     ← every camera 25.0 fps, GOP 50
30/30 streams OK; total 15.3 Mbit/s (sub stream, measured over 10.0s)
```

**Why these numbers matter. Do the maths yourself:**
- **120.7 Mbit/s** for 30 main streams is the top of the JD's "60 to 120 Mbit/s".
- Storage: 120 Mbit/s × 86,400 s ÷ 8 ≈ **1.3 TB/day**. The JD says **~650 GB/day**, which works out to **~60 Mbit/s average, about 2 Mbit/s per camera**. Real cameras run lower bitrates or H.265. **Exercise:** rebuild with `MAIN_BITRATE=2M` and confirm `probe` totals about 60 Mbit/s. Now your rig matches their building.
- Sub streams are **8× less data** (15 vs 120 Mbit/s). If detection on the sub stream is good enough, decode and network load fall sharply. That's a key question for M4.
- Decode budget: 30 cameras × 25 fps = **750 frames per second of 1080p** to decode if you use every main-stream frame. Remember this number; M4 is about making the GPU's NVDEC do it, or deciding you don't need every frame.

---

### Step 9: Break it on purpose (the most important step)

**Why:** M9 asks for 72 hours without a restart. You can only design for failures you've seen. Each experiment below gives you a finding for `WHAT_BROKE.md` and a requirement for your pipeline.

#### Experiment 1: a camera dies while you're reading it
```bash
# terminal A: a naive reader
ffmpeg -hide_banner -loglevel warning -rtsp_transport tcp -i rtsp://127.0.0.1:8554/Streaming/Channels/301 -c copy -f null -; echo "exit code: $?"
# terminal B, a few seconds later
python3 rig.py kill 3
```
**Observed:** at the start, `Missing reference picture` (it joined mid-GOP, see 7b). At the kill, `Failed reading RTSP data: End of file`, immediately. **Exit code 0.**
**Why it matters:** the reader can't tell "camera died" from "video ended normally". A loop like `while cap.read(): …` just finishes. **Requirement:** on a live source, end-of-file is a *failure*, and your pipeline must reconnect. `python3 rig.py restore 3` brings it back.

#### Experiment 2: a camera flaps
```bash
python3 rig.py flap 3 --down 10 --up 20 --times 3
```
While it runs, write a reader that reconnects (a `while true` loop around the Experiment 1 command with `sleep 1`) and log the time of every disconnect and reconnect.
**Measure:** seconds of video lost per outage = time down + your retry delay + time to first keyframe (7b).
**Why it matters:** this sets your reconnect policy. Retry too slowly and you lose data; retry too fast across 30 cameras and you hammer a struggling NVR. That's the start of backoff design for M9.

#### Experiment 3: the link freezes (the silent killer)
A frozen link is when the connection stays open but no data arrives: a bad switch port or a hung NVR channel. Set up a "cable" per camera with Toxiproxy:
```bash
toxiproxy-server -host 127.0.0.1 -port 8474 > .rig/logs/toxiproxy.log 2>&1 &     # leave it running
for i in $(seq 1 30); do
  toxiproxy-cli create --listen 127.0.0.1:$((9000+i)) --upstream 127.0.0.1:8554 cam$(printf %02d $i)
done
# camera 4 through its cable (Toxiproxy is a TCP proxy, so you must read with -rtsp_transport tcp):
U=rtsp://127.0.0.1:9004/Streaming/Channels/401
ffmpeg -hide_banner -loglevel warning -rtsp_transport tcp                   -i $U -c copy -f null - ; echo "A exit $?"   # terminal A: default
ffmpeg -hide_banner -loglevel warning -rtsp_transport tcp -timeout 5000000 -i $U -c copy -f null - ; echo "B exit $?"   # terminal B: 5 s timeout
# terminal C: freeze the cable (data stops, connection stays open)
toxiproxy-cli toxic add -t timeout -a timeout=0 -n freeze cam04
```
**Observed:** reader **A (defaults) was still hanging after 45 s**, with no error and no output. Reader **B** exited after ~11 s with `Operation timed out`, and again with **exit code 0**.
Undo it with `toxiproxy-cli toxic remove -n freeze cam04`.
**Why it matters:** this is the worst failure because nothing reports it. A frozen camera looks like "an empty room" in your footfall numbers. **Requirements:** (1) always set a socket timeout on every reader; (2) in M9, add a watchdog that restarts a source when its *last-frame age* passes a threshold; (3) in M2, find out what timeout your reader library actually uses.

#### Experiment 4: the link is too slow
Cap camera 4's cable at 300 KB/s, which is about 2.4 Mbit/s against a 4 Mbit/s stream:
```bash
toxiproxy-cli toxic add -t bandwidth -a rate=300 -n cap cam04
time ffprobe -v error -rtsp_transport tcp -timeout 5000000 -select_streams v:0 -show_entries packet=pts_time \
  -read_intervals %+10 -of csv=p=0 rtsp://127.0.0.1:9004/Streaming/Channels/401 | grep -vc N/A   # packets in 10 s of video
grep "too slow" .rig/logs/mediamtx.log | tail -3
toxiproxy-cli toxic remove -n cap cam04
```
**Observed:** 10 s of video took **16.3 s** to arrive, the client got **14 fps instead of 25**, and the NVR logged `reader is too slow, discarding 253 frames`.
**Why it matters, and it's the big one:** when a reader can't keep up, **the NVR throws frames away for it**, and your pipeline is never told. The same thing happens when *your pipeline* is the slow part, for example CPU decoding at 8 streams in M2. So "the pipeline falls behind" shows up as **frames missing at the source**, not only as lag inside your code. **Requirement for M6:** count frames *expected* (fps × time) vs *received*, per camera, and alert on the gap.

#### Experiment 5: the NVR reboots
```bash
python3 rig.py server stop; sleep 10; python3 rig.py server start; sleep 5; python3 rig.py status | tail -1
tail -4 .rig/logs/cam01_main.log
```
**Observed:** `60/60 expected paths live` about 5 s after the NVR came back. The camera logs show `Connection refused … reconnecting in 2s` during the outage.
**Why it matters:** cameras recover by themselves, but **every reader drops at the same moment, and all 30 reconnect together**. Each then waits up to a GOP for a keyframe (7b). **Requirement for M9:** reconnects with jitter and backoff, and a dashboard that shows "30 cameras dropped at 14:02:11" as *one* event, not 30.

#### Experiment 6 (later, on the Linux GPU box): packet loss, UDP vs TCP
`tc netem` exists only on Linux. On a dedicated test box:
```bash
sudo tc qdisc add dev lo root netem loss 2%      # ⚠ affects ALL local traffic on this machine
# read a camera with -rtsp_transport udp, then tcp, and record 10 s of each to a file to watch
sudo tc qdisc del dev lo root                    # always remove it afterwards
```
**What to look for** (this wasn't run here, so check it yourself): UDP should show smeared or grey blocks until the next keyframe; TCP should show clean pictures but stalls and growing delay. Write down which one your pipeline should use with a real NVR, and why.

---

### Step 10: Record what you learned

**Why:** the application asks for "what broke first". Your evidence starts here, and numbers you didn't write down don't exist.

**Do:** create `results/M1_RESULTS.md`:
```markdown
# M1 results (date, machine, ffmpeg/MediaMTX versions)
| Metric | Value |
|---|---|
| Cameras / streams | 30 / 60 |
| Into the NVR (main + sub) | ___ Mbit/s |
| 30 main streams read at once | 30/30 at ___ fps, GOP ___, total ___ Mbit/s |
| 30 sub streams read at once | 30/30 at ___ fps, total ___ Mbit/s |
| Rig CPU for 60 streams | ___ % of one core |
| Time to first picture for a new reader | ___ to ___ s |
| Same with MAIN_BITRATE=2M | total ___ Mbit/s (JD's 650 GB/day ≈ 60 Mbit/s) |

## Failure experiments
| # | Failure | What the reader did | Time to notice | Requirement for my pipeline |
|---|---|---|---|---|
| 1 | camera dies | EOF, exit code 0 | immediate | treat EOF as failure, reconnect |
| 2 | camera flaps | … | … | … |
| 3 | frozen link | hung forever without a timeout | never / ~11 s with 5 s timeout | timeouts + last-frame-age watchdog |
| 4 | slow link | 14 of 25 fps, NVR discarded frames | not visible to the reader | count expected vs received frames |
| 5 | NVR reboot | all readers dropped together | immediate | jittered reconnect, grouped alerts |
```
Start `WHAT_BROKE.md` in the project root with the three findings that will shape everything after this:
1. A naive reader treats a dead camera as "video finished" (EOF, exit code 0).
2. A reader with default settings hangs forever on a frozen link.
3. When a reader is too slow, the NVR silently discards its frames.

Commit: `git add rig docs results WHAT_BROKE.md .gitignore && git commit -m "M1: replay rig"`.

---

## Done when

- [ ] `prepare_footage.sh` makes 30 cameras; `ffprobe` confirms GOP 50, no B-frames, ~4 Mbit/s main and ~0.5 Mbit/s sub
- [ ] `rig.py up 30` → **60/60** paths live
- [ ] `rig.py probe --stream main` → **30/30 at 25.0 fps**, total ≈ 120 Mbit/s; sub → 30/30 at 15 fps
- [ ] `kill`, `restore` and `flap` work; `status` lists missing cameras; `probe` reports dead ones as FAILED
- [ ] Experiments 1–5 done, with observations in `results/M1_RESULTS.md`
- [ ] The first three entries in `WHAT_BROKE.md`

---

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `mediamtx did not come up` | Read `.rig/logs/mediamtx.log`. Usually port 8554 or 9997 is in use: `lsof -i :8554`. |
| `404 Not Found` from a reader | That camera isn't publishing. `python3 rig.py status` shows MISSING; read `.rig/logs/camNN_main.log`. |
| `missing footage/cams/camNN_main.mp4` | You ran `up 30` but only prepared 4 cameras. Rerun `prepare_footage.sh 30 …`. |
| A stream works with UDP but not through Toxiproxy | Toxiproxy only proxies TCP. Use `-rtsp_transport tcp`. |
| Stray ffmpeg processes after a crash | `python3 rig.py down && python3 rig.py server stop`; then check `pgrep -fl "Streaming/Channels"`. |
| No `drawtext` on Mac | Homebrew ffmpeg is built without it. Leave `LABEL` off, or use the Linux box. |

## Moving the rig to the Linux GPU box (for M2 onwards)

- **Install:** `sudo apt install ffmpeg` (it includes `drawtext`, so `LABEL=1` works). MediaMTX and Toxiproxy come as single binaries from their GitHub releases ([MediaMTX](https://github.com/bluenviron/mediamtx/releases), [Toxiproxy](https://github.com/Shopify/toxiproxy/releases)); put them on your `PATH`.
- **Copy** `rig/` across and rerun `prepare_footage.sh` there; the files are deterministic.
- **Readers on another machine** use `rtsp://<rig-ip>:8554/Streaming/Channels/NNNN`. Open TCP 8554, plus UDP 8000–8001 if you read over UDP.
- **Benchmark honestly:** the rig uses about half a core here. When you measure the pipeline in M2–M5, note the rig's CPU too, or run the rig on a second machine.

## How this was verified, and the habit to copy

Every command and number above was run before it went into this guide. Testing found two real bugs, both fixed in the code above:
1. **`flap` crashed on its second cycle.** A camera restarted by the same process lingered as a zombie, so "is it alive?" never became false. Fixed by reaping our own child processes in `alive()`.
2. **`probe` silently skipped dead cameras.** Fixed by probing every camera in `layout.json`.

That's the "AI-native" habit the JD asks for: let a coding agent write the tool, then **prove it with measurements and failure tests before you trust it**. Write it down when you do it. It's a good story for the interview.

---

**Next: M2.** Point a deliberately naive pipeline (CPU decode → YOLO → ByteTrack → counts) at `rtsp://127.0.0.1:8554/Streaming/Channels/{1..N}01`, scale N from 1 to 12, and record where it falls behind, now that you know what "falling behind" looks like from the NVR's side (Experiment 4).
