#!/usr/bin/env bash
# Replay WILDTRACK's 7 cameras as live RTSP cameras on the rig's NVR, for the live M7 check.
#
#   eval/wildtrack_replay.sh build      # 2 fps PNG frames -> 10 fps H.264 files (each frame shown 5 times)
#   eval/wildtrack_replay.sh publish    # cameras 1..7 at rtsp://127.0.0.1:8554/Streaming/Channels/<cam>01, once
#
# Why one ffmpeg for all 7: the matcher compares where people are *at the same moment* on different cameras.
# Seven separate publishers start a fraction of a second apart, and at walking speed that is already tens of
# centimetres of fake disagreement. One process reading all inputs with -re keeps them in step.
# Why 10 fps: some RTSP clients treat a 2 fps stream as stalled; repeating frames costs nothing after encoding.
# Needs the NVR running: python rig/rig.py server start
set -euo pipefail
cd "$(dirname "$0")/.."
SRC=data/wildtrack/Wildtrack_dataset/Image_subsets
OUT=data/wildtrack/rig
RTSP=rtsp://127.0.0.1:8554/Streaming/Channels

case "${1:-}" in
  build)
    mkdir -p "$OUT"
    for c in 1 2 3 4 5 6 7; do
      f="$OUT/cam0${c}_main.mp4"
      [ -s "$f" ] && continue
      ffmpeg -hide_banner -loglevel error -framerate 2 -pattern_type glob -i "$SRC/C$c/*.png" \
        -vf fps=10 -c:v libx264 -preset veryfast -tune zerolatency -g 10 -pix_fmt yuv420p "$f"
      echo "built $f"
    done ;;
  publish)
    args=(); maps=()
    for c in 1 2 3 4 5 6 7; do args+=(-re -i "$OUT/cam0${c}_main.mp4"); done
    for i in 0 1 2 3 4 5 6; do
      maps+=(-map "$i:v" -c copy -f rtsp -rtsp_transport tcp "$RTSP/$((i + 1))01")
    done
    exec ffmpeg -hide_banner -loglevel warning "${args[@]}" "${maps[@]}" ;;
  *) echo "usage: $0 build|publish"; exit 1 ;;
esac
