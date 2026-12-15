"""Print the 15-minute report from a run's counts.db.

  python -m pipeline.report runs/<run>/counts.db [--bucket 900] [--json]
"""
import argparse
import json
import time
from pathlib import Path

from . import store


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("db")
    ap.add_argument("--bucket", type=int, default=900, help="bucket size in seconds (900 = 15 min)")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    rows = store.report(store.connect(Path(a.db)), a.bucket)
    if a.json:
        print(json.dumps(rows, indent=1))
        return
    print(f"{'bucket start':16} {'cam':>3} {'in':>5} {'out':>5} {'occ avg':>8} {'occ max':>8} {'tracks':>7} {'frames':>7} {'min':>4}")
    for r in rows:
        t = time.strftime("%Y-%m-%d %H:%M", time.localtime(r["bucket"]))
        print(f"{t:16} {r['cam']:>3} {r['line_in']:>5} {r['line_out']:>5} {r['occ_avg']:>8} {r['occ_max']:>8} "
              f"{r['tracks']:>7} {r['frames']:>7} {r['minutes']:>4}")
    print("\nCounts are per camera. A person seen by two cameras is counted twice until cross-camera de-dup (M7).")


if __name__ == "__main__":
    main()
