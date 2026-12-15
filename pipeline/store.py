"""Per-minute counts in SQLite, rolled up into 15-minute reports.

Why per minute and then 15: the pipeline writes small, frequent rows; the report is a query over
them, so the bucket size is a report setting, not something baked into the pipeline.
"""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS counts (
  ts INTEGER NOT NULL,       -- start of the minute (unix seconds)
  cam INTEGER NOT NULL,
  line_in INTEGER, line_out INTEGER,
  occ_avg REAL, occ_max INTEGER,
  tracks INTEGER,            -- distinct track IDs seen this minute, per camera (a person on 3 cameras counts 3 times)
  frames INTEGER,            -- frames analysed this minute (tells you how much to trust the row)
  PRIMARY KEY (ts, cam)
);
CREATE TABLE IF NOT EXISTS visitors (
  ts INTEGER PRIMARY KEY,    -- start of the minute; written by the cross-camera matcher (pipeline/matcher.py)
  unique_visitors INTEGER,   -- people seen this minute, each counted once across all cameras
  camera_tracks INTEGER,     -- the same minute summed over cameras, without de-duplication
  merges_overlap INTEGER,    -- running totals of joins, for the dashboard
  merges_gap INTEGER
);
"""


def connect(db: Path) -> sqlite3.Connection:
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db, timeout=10)
    # WAL lets several camera processes write at once. Switching to WAL needs an exclusive lock and does not
    # wait on the busy timeout, so two processes starting together crashed with "database is locked".
    # The naive launcher now creates the DB first; the retry is a safety net.
    for attempt in range(20):
        try:
            con.execute("PRAGMA journal_mode=WAL")
            con.executescript(SCHEMA)
            return con
        except sqlite3.OperationalError as e:
            if "locked" not in str(e) or attempt == 19:
                raise
            time.sleep(0.1 * (attempt + 1))
    return con


def write_row(con: sqlite3.Connection, row: dict):
    """Add a camera's counts for one minute. If that minute already has a row (a worker restarted mid-minute
    and wrote its part before dying), add to it instead of replacing it: INSERT OR REPLACE silently threw
    away the counts from before the restart. Occupancy is averaged weighted by frames."""
    con.execute("""
        INSERT INTO counts VALUES (:ts,:cam,:line_in,:line_out,:occ_avg,:occ_max,:tracks,:frames)
        ON CONFLICT(ts, cam) DO UPDATE SET
          line_in  = line_in + excluded.line_in,
          line_out = line_out + excluded.line_out,
          occ_avg  = CASE WHEN frames + excluded.frames > 0
                          THEN ROUND((occ_avg * frames + excluded.occ_avg * excluded.frames) / (frames + excluded.frames), 2)
                          ELSE 0 END,
          occ_max  = MAX(occ_max, excluded.occ_max),
          tracks   = tracks + excluded.tracks,
          frames   = frames + excluded.frames""", row)
    con.commit()


def write_visitors(con: sqlite3.Connection, row: dict):
    """One closed minute from the matcher. Written once the minute is past the matcher's watermark, so it is
    final; a matcher restart can only re-write the same minute, hence REPLACE (unlike per-camera counts)."""
    con.execute("INSERT OR REPLACE INTO visitors VALUES (:ts,:unique_visitors,:camera_tracks,:merges_overlap,:merges_gap)", row)
    con.commit()


def report(con: sqlite3.Connection, bucket_s: int = 900) -> list[dict]:
    q = f"""
      SELECT (ts / {bucket_s}) * {bucket_s} AS bucket, cam,
             SUM(line_in), SUM(line_out), ROUND(AVG(occ_avg), 2), MAX(occ_max), SUM(tracks), SUM(frames), COUNT(*)
      FROM counts GROUP BY bucket, cam ORDER BY bucket, cam"""
    keys = ["bucket", "cam", "line_in", "line_out", "occ_avg", "occ_max", "tracks", "frames", "minutes"]
    return [dict(zip(keys, r)) for r in con.execute(q)]
