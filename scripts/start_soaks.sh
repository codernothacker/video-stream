#!/bin/bash
# Start both overnight soaks with one command (run from anywhere):
#   scripts/start_soaks.sh
# - Mac: 12 h, 30 cameras x 2 fps (config sub2), chaos every ~8 min, kept awake by caffeinate.
#   Keep the Mac PLUGGED IN with the LID OPEN (closing the lid sleeps it whatever caffeinate says).
# - L4 on Modal: 4 h, 30 cameras x 25 fps (config g25), chaos every ~8 min, ~$6.50, spawned server-side so
#   it doesn't depend on this Mac or its connection.
# Prometheus + Grafana also start, so the dashboard has the night's history (http://127.0.0.1:3000).
# In the morning: scripts/collect_soaks.sh
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"
export MODAL_PROFILE=other-account          # personal workspace, never the work one

echo "== preflight"
[ -x .venv/bin/python ] || { echo "missing .venv"; exit 1; }
[ "$(ls rig/footage/cams/*.mp4 2>/dev/null | wc -l | tr -d ' ')" -ge 60 ] || { echo "missing camera footage (rig/footage/cams)"; exit 1; }
pmset -g batt 2>/dev/null | grep -q "AC Power" || echo "WARNING: not on AC power. Plug the Mac in."
modal profile current | grep -q other-account || { echo "Modal profile is not other-account"; exit 1; }
if pgrep -f "soak.py --label" >/dev/null; then echo "a soak is already running"; exit 1; fi

echo "== dashboard (Prometheus + Grafana)"
ops/observability.sh start

echo "== Mac soak: 12 h, sub2"
mkdir -p runs
nohup .venv/bin/python soak.py --label mac-12h --hours 12 --config sub2 > runs/soak-mac-12h.out 2>&1 &
sleep 20
tail -n 2 runs/soak-mac-12h.out

echo "== L4 soak on Modal: 4 h, g25"
modal deploy gpu/soak.py > runs/modal_deploy.log 2>&1 && echo "deployed gpu/soak.py"
python3 gpu/launch_soak.py --hours 4 --label L4-4h | tee runs/L4-4h.launch.txt
grep -oE "fc-[A-Za-z0-9]+" runs/L4-4h.launch.txt > runs/L4-4h.callid || true

echo
echo "Started $(date '+%F %H:%M'). Mac soak ends ~$(date -v+12H '+%H:%M') tomorrow; L4 soak ends ~$(date -v+4H -v+10M '+%H:%M')."
echo "Check the L4 run any time:  MODAL_PROFILE=other-account python3 gpu/launch_soak.py --status $(cat runs/L4-4h.callid 2>/dev/null)"
