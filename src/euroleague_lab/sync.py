"""Sync the archive with Supabase Storage, for runs that happen away from this machine.

    python -m euroleague_lab.sync pull     # fantasy files the cloud has and we don't
    python -m euroleague_lab.sync push     # fantasy files and journal entries we have and the cloud doesn't

Archive files are written once and never change (archive.py), so a sync only ever adds: a file present
on both sides is never sent again, and nothing is ever overwritten or deleted. What travels: the
fantasy-game files, the agent's journal and notices, and the part of the EuroLeague archive the
projection model reads (game lists and box scores of the recent seasons, euroleague_seasons()). The
rest of the EuroLeague archive (older seasons, play-by-play, shots) stays local.

The one file that does change is the current season's game list (backfill --refresh-games rewrites
it); the bucket keeps its first copy, so a runner refreshes the list itself before reading it.

Bucket layout mirrors the data directory (raw/fantasy_players/E2026/1544_....json.gz,
journal/agent/....json). Needs SUPABASE_URL and SUPABASE_SERVICE_KEY (env or .env); the key is only
ever sent as a header.
"""

import argparse
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests
from dotenv import load_dotenv

from euroleague_lab.config import REPO, data_dir
from euroleague_lab.fantasy import SEASON
from euroleague_lab.projection import HISTORY_SEASONS

BUCKET = "archive"
FANTASY_KINDS = ("fantasy_config", "fantasy_players", "fantasy_schedule", "fantasy_injuries", "fantasy_trend")
JOURNAL = "journal/agent"
# Parallel downloads in a pull: a planning run fetches ~2,000 small files, which one at a time took 14
# minutes. Our own bucket, so a few at once is fine.
PULL_WORKERS = 8
NOTICES = "journal/notice"


class Storage:
    """The three Supabase Storage calls we need. Paths are relative to the bucket."""

    def __init__(self, url: str, key: str, bucket: str = BUCKET, session: requests.Session | None = None):
        self.base = url.rstrip("/") + "/storage/v1"
        self.bucket = bucket
        self.s = session or requests.Session()
        self.s.headers.update({"Authorization": f"Bearer {key}", "apikey": key})

    def list(self, prefix: str) -> set[str]:
        """Every object path under prefix (recursing into folders)."""
        out, folders = set(), [prefix.rstrip("/")]
        while folders:
            folder = folders.pop()
            offset = 0
            while True:
                r = self.s.post(
                    f"{self.base}/object/list/{self.bucket}",
                    json={"prefix": folder, "limit": 1000, "offset": offset},
                    timeout=30,
                )
                r.raise_for_status()
                items = r.json()
                for it in items:
                    path = f"{folder}/{it['name']}"
                    # Folders come back without an id.
                    (out.add(path) if it.get("id") else folders.append(path))
                if len(items) < 1000:
                    break
                offset += 1000
        return out

    def upload(self, path: str, content: bytes):
        r = self.s.post(
            f"{self.base}/object/{self.bucket}/{path}",
            data=content,
            headers={"Content-Type": "application/octet-stream", "x-upsert": "false"},
            timeout=60,
        )
        if r.status_code == 409 or (r.status_code == 400 and "exists" in r.text.lower()):
            return  # already there: archive files never change
        r.raise_for_status()

    def download(self, path: str) -> bytes:
        r = self.s.get(f"{self.base}/object/{self.bucket}/{path}", timeout=60)
        r.raise_for_status()
        return r.content


def euroleague_seasons() -> list[str]:
    """The seasons whose box scores travel: the HISTORY_SEASONS the model reads, plus one before them so
    the team ratings (which carry over each summer) start from nearly where the full history puts them."""
    year = int(SEASON[1:])
    return [f"E{y}" for y in range(year - HISTORY_SEASONS, year + 1)]


def _prefixes(euroleague: bool = True) -> list[str]:
    seasons = euroleague_seasons() if euroleague else []
    return (
        [f"raw/{k}" for k in FANTASY_KINDS]
        + [f"raw/games/{s}.json.gz" for s in seasons]
        + [f"raw/boxscore/{s}" for s in seasons]
        + [JOURNAL, NOTICES]
    )


def local_files(root: Path) -> set[str]:
    out = set()
    for prefix in _prefixes():
        d = root / prefix
        if d.is_file():
            out.add(prefix)
        elif d.exists():
            out |= {
                p.relative_to(root).as_posix() for p in d.rglob("*") if p.is_file() and p.suffix != ".tmp"
            }
    return out


def remote_files(store, euroleague: bool = True) -> set[str]:
    """What the bucket holds under our prefixes. Game lists are single files: their folder is listed
    once and only the wanted seasons kept."""
    prefixes = _prefixes(euroleague)
    files = {p for p in prefixes if p.endswith(".json.gz")}
    out = set().union(*(store.list(p) for p in prefixes if p not in files))
    for folder in {f.rsplit("/", 1)[0] for f in files}:
        out |= store.list(folder) & files
    return out


def push(root: Path, store, run_tag: str | None = None) -> list[str]:
    """Send what the bucket lacks. With run_tag (a cloud run), also keep that run's call log as
    logs/fetch/<run_tag>.jsonl: the runner's log is new each run, so it is stored whole, once."""
    remote = remote_files(store)
    sent = sorted(local_files(root) - remote)
    for path in sent:
        store.upload(path, (root / path).read_bytes())
    log = root / "raw" / "_fetch_log.jsonl"
    if run_tag and log.exists():
        store.upload(f"logs/fetch/{run_tag}.jsonl", log.read_bytes())
        sent.append(f"logs/fetch/{run_tag}.jsonl")
    return sent


def pull(root: Path, store, trend_from: str | None = None, euroleague: bool = False) -> list[str]:
    """Fetch what we lack. With trend_from (e.g. "_md16"), only trend files of that matchday: each one
    holds the player's whole series, so a runner needs just the latest. The recent box scores and game
    lists (about 1,500 files) only with euroleague, for runs that use the projection model."""
    remote = remote_files(store, euroleague)
    wanted = sorted(remote - local_files(root))
    if trend_from:
        wanted = [p for p in wanted if not p.startswith("raw/fantasy_trend/") or trend_from in p]

    def fetch(path: str):
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_bytes(store.download(path))
        tmp.replace(target)

    with ThreadPoolExecutor(PULL_WORKERS) as pool:
        list(pool.map(fetch, wanted))  # list(): a failed download raises here
    return wanted


def latest_trend_tag(store) -> str | None:
    """The newest `_md<N>` among the trend files in the bucket."""
    tags = {p.rsplit("_md", 1)[1].split(".")[0] for p in store.list("raw/fantasy_trend") if "_md" in p}
    return f"_md{max(tags, key=int)}." if tags else None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("command", choices=("pull", "push"))
    ap.add_argument("--latest-trends", action="store_true", help="pull only the newest trend files")
    ap.add_argument("--euroleague", action="store_true", help="pull the recent box scores and game lists too")
    args = ap.parse_args(argv)
    load_dotenv(REPO / ".env")
    url, key = os.environ.get("SUPABASE_URL"), os.environ.get("SUPABASE_SERVICE_KEY")
    if not url or not key:
        print("SUPABASE_URL and SUPABASE_SERVICE_KEY must be set", file=sys.stderr)
        return 3
    store, root = Storage(url, key), data_dir()
    if args.command == "push":
        done = push(root, store, os.environ.get("RUN_TAG"))
    else:
        trend = latest_trend_tag(store) if args.latest_trends else None
        done = pull(root, store, trend, euroleague=args.euroleague)
    print(f"{args.command}: {len(done)} files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
