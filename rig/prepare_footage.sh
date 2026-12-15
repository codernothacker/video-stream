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
