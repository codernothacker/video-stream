"""One JSON line per thing that happened: worker started/died/restarted, chaos started/ended, etc.

Every process appends to the same <run-dir>/events.jsonl. Small appends to a file opened in append mode
don't interleave, so no lock is needed. The soak report and the dashboard annotations read it.
"""
from __future__ import annotations

import json
import time
from pathlib import Path


def log_event(run_dir: str | Path, event_type: str, /, **fields) -> dict:
    # positional-only: events carry their own fields (e.g. chaos events have a "kind"), which must never
    # collide with this function's parameter names. That collision crashed the first chaos run.
    ev = {"t": round(time.time(), 3), "type": event_type, **fields}
    with open(Path(run_dir) / "events.jsonl", "a") as f:
        f.write(json.dumps(ev) + "\n")
    return ev


def read_events(run_dir: str | Path) -> list[dict]:
    p = Path(run_dir) / "events.jsonl"
    return [json.loads(line) for line in p.read_text().splitlines() if line.strip()] if p.exists() else []


class Heartbeat:
    """Touches a file at most once a second. Written from the inference loop, so it stops when that loop
    hangs even if other threads (stats, metrics) are still alive. The supervisor watches its age."""

    def __init__(self, path: str | Path):
        self.path, self.last = Path(path), 0.0

    def beat(self):
        now = time.time()
        if now - self.last >= 1.0:
            self.path.write_text(f"{now:.3f}")
            self.last = now
