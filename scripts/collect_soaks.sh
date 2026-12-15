#!/bin/bash
# Morning after: gather both soak reports into results/ and show the verdicts.
#   scripts/collect_soaks.sh
set -uo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"
export MODAL_PROFILE=other-account

echo "== L4 soak (Modal)"
CALL=$(cat runs/L4-4h.callid 2>/dev/null)
[ -n "$CALL" ] && python3 gpu/launch_soak.py --status "$CALL" | head -3
rm -rf runs/l4-4h && mkdir -p runs/l4-4h
modal volume get --force video-stream-data /soak/L4-4h/ runs/l4-4h/ >/dev/null 2>&1
RUN=$(dirname "$(find runs/l4-4h -name soak_meta.json | head -1)" 2>/dev/null)
if [ -n "$RUN" ] && [ "$RUN" != "." ]; then
  .venv/bin/python scripts/soak_report.py "$RUN" | sed -n '3,12p'      # regenerates results/soak-L4-4h/
else
  echo "no L4 results on the volume yet"
fi

echo "== Mac soak"
if pgrep -f "soak.py --label mac-12h" >/dev/null; then
  echo "still running (ends 12 h after it started); report appears in results/soak-mac-12h/ when done"
elif [ -f results/soak-mac-12h/SOAK.md ]; then
  sed -n '3,12p' results/soak-mac-12h/SOAK.md
else
  echo "no Mac report: see runs/soak-mac-12h.out"
fi

echo "== Modal spend today"
modal billing report --for today --json 2>/dev/null | python3 -c "
import json, sys
print('video-stream: \$%.2f' % sum(float(r['Cost']) for r in json.load(sys.stdin) if 'video-stream' in r.get('Description', '')))"
