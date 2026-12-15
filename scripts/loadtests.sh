#!/bin/bash
# The load tests behind results/ and WHAT_BROKE.md. Needs the rig up with 30 cameras.
# Run detached so a closed terminal can't kill a test halfway:  (nohup scripts/loadtests.sh > runs/loadtests.log 2>&1 &)
cd "$(dirname "$0")/.."
PY=.venv/bin/python
$PY loadtest.py --label A-naive-main-every-frame --mode naive --steps 1,2,4,5,6,8 --duration 40
$PY loadtest.py --label B-batched-main-every-frame --mode batched --steps 1,2,4,8 --duration 40 --stop-after-fail 3
$PY loadtest.py --label C-batched-main-5fps-resized --mode batched --steps 8,16,24,30 --detect-fps 5 --resize 640x360 --duration 40 --stop-after-fail 3
$PY loadtest.py --label E-batched-main-5fps-resized-hwdecode --mode batched --steps 8,16,24,30 --detect-fps 5 --resize 640x360 --hwaccel videotoolbox --duration 40 --stop-after-fail 3
$PY loadtest.py --label D-batched-sub-5fps --mode batched --stream sub --steps 8,16,24,30 --detect-fps 5 --duration 40 --stop-after-fail 3
echo ALL DONE
