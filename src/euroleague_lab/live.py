"""Glue for the unattended runs (GitHub Actions, started by the scheduler in Supabase).

    python -m euroleague_lab.live locks     # publish the current matchday's turn locks to Supabase

A turn locks one minute before its first tip-off (game-rules.md). The scheduler (sql/supabase/) starts
a pre-lock run before each published lock, so P(playing) and the agent's plan are as fresh as possible.
"""

import argparse
import gzip
import json
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

import requests
from dotenv import load_dotenv

from euroleague_lab.config import REPO, data_dir
from euroleague_lab.fantasy import SEASON

LOCK_BEFORE = timedelta(minutes=1)


def _ts(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def turn_locks(schedule: dict) -> list[dict]:
    """One row per turn of a matchday schedule: its lock time (first tip-off minus a minute)."""
    rows = []
    for turn in schedule.get("rounds") or []:
        starts = [_ts(m["started_at"]) for m in turn.get("matches") or [] if m.get("started_at")]
        if starts:
            rows.append(
                {
                    "matchday_id": schedule["id"],
                    "matchday": schedule["number"],
                    "turn": turn["number"],
                    "locks_at": (min(starts) - LOCK_BEFORE).isoformat(),
                }
            )
    return rows


def latest_schedule(root: Path) -> dict | None:
    """The newest snapshot of the latest matchday (files keyed <matchday id>_<UTC time>, so name order
    is matchday, then time)."""
    files = sorted((root / "raw" / "fantasy_schedule" / SEASON).glob("*_*.json.gz"))
    if not files:
        return None
    with gzip.open(files[-1], "rb") as f:
        return json.load(f)["data"]


def publish(rows: list[dict], url: str, key: str, session=None):
    """Upsert into turn_lock (PostgREST). A lock already dispatched keeps its dispatched_at."""
    s = session or requests.Session()
    r = s.post(
        url.rstrip("/") + "/rest/v1/turn_lock?on_conflict=matchday_id,turn",
        json=rows,
        headers={
            "Authorization": f"Bearer {key}",
            "apikey": key,
            "Prefer": "resolution=merge-duplicates,return=minimal",
        },
        timeout=30,
    )
    r.raise_for_status()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("command", choices=("locks",))
    ap.parse_args(argv)
    load_dotenv(REPO / ".env")
    url, key = os.environ.get("SUPABASE_URL"), os.environ.get("SUPABASE_SERVICE_KEY")
    if not url or not key:
        print("SUPABASE_URL and SUPABASE_SERVICE_KEY must be set", file=sys.stderr)
        return 3
    schedule = latest_schedule(data_dir())
    if schedule is None:
        print("no schedule snapshot in the archive", file=sys.stderr)
        return 1
    rows = turn_locks(schedule)
    publish(rows, url, key)
    for r in rows:
        print(f"matchday {r['matchday']} turn {r['turn']}: locks {r['locks_at']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
