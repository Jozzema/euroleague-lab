"""Backfill the raw archive season by season. Resumable: anything already archived, or logged as empty,
is skipped, so rerunning picks up where the last run stopped.

    python -m euroleague_lab.backfill --season E2015 [--season E2016 ...] [--max-calls 1000]
    python -m euroleague_lab.backfill --season E2026 --refresh-games --kind boxscore   # new games only

Stops at once on HTTP 429 (exit 2), after MAX_CONSECUTIVE_ERRORS failed calls in a row (exit 1), or
when the call budget is spent (exit 0, with what's still pending).
"""

import argparse
import sys
from dataclasses import dataclass, field

from euroleague_lab.archive import Archive
from euroleague_lab.config import data_dir
from euroleague_lab.fetch import GAME_KINDS, BudgetExhausted, Fetcher, RateLimited, games_url

MAX_CONSECUTIVE_ERRORS = 5


@dataclass
class Result:
    fetched: int = 0
    empty: int = 0
    errors: int = 0
    skipped: int = 0
    pending: int = 0
    stopped: str | None = None  # "rate_limited" | "budget" | "errors" | "no_game_list"
    error_keys: list[str] = field(default_factory=list)


def _fetch_into(
    archive: Archive, fetcher: Fetcher, kind: str, season: str, game: int | None, url: str
) -> str:
    """One call, archived and logged. Returns "ok", "empty" or "error"; RateLimited propagates."""
    key = season if game is None else f"{season}/{game}"
    try:
        http, content = fetcher.get(url)
    except RateLimited:
        archive.log(kind=kind, key=key, url=url, status="rate_limited", http=429)
        raise
    if http == 200 and content.strip():
        archive.write(kind, season, game, content)
        archive.log(kind=kind, key=key, url=url, status="ok", http=http, content=content)
        return "ok"
    status = "empty" if http == 200 else "error"
    archive.log(kind=kind, key=key, url=url, status=status, http=http, content=content)
    return status


def backfill_season(
    archive: Archive,
    fetcher: Fetcher,
    season: str,
    kinds: tuple[str, ...] = tuple(GAME_KINDS),
    refresh_games: bool = False,
    retry_empty: bool = False,
) -> Result:
    res = Result()
    try:
        if refresh_games or not archive.has("games", season):
            if _fetch_into(archive, fetcher, "games", season, None, games_url(season)) != "ok":
                res.stopped = "no_game_list"
                return res
        played = sorted(g["gameCode"] for g in archive.read("games", season)["data"] if g["played"])
        empty = set() if retry_empty else archive.logged_empty()

        todo = []
        for game in played:
            for kind in kinds:
                if archive.has(kind, season, game) or (kind, f"{season}/{game}") in empty:
                    res.skipped += 1
                else:
                    todo.append((kind, game))

        consecutive = 0
        for i, (kind, game) in enumerate(todo):
            res.pending = len(todo) - i
            status = _fetch_into(archive, fetcher, kind, season, game, GAME_KINDS[kind](season, game))
            if status == "error":
                res.errors += 1
                res.error_keys.append(f"{kind} {season}/{game}")
                consecutive += 1
                if consecutive >= MAX_CONSECUTIVE_ERRORS:
                    res.pending -= 1
                    res.stopped = "errors"
                    return res
                continue
            consecutive = 0
            res.fetched += status == "ok"
            res.empty += status == "empty"
        res.pending = 0
    except RateLimited:
        res.stopped = "rate_limited"
    except BudgetExhausted:
        res.stopped = "budget"
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--season", action="append", required=True, help="e.g. E2015; repeat for several")
    ap.add_argument("--max-calls", type=int, default=1000)
    ap.add_argument("--refresh-games", action="store_true", help="refetch the game list (current season)")
    ap.add_argument("--retry-empty", action="store_true", help="refetch payloads logged as empty")
    ap.add_argument(
        "--kind",
        action="append",
        choices=tuple(GAME_KINDS),
        help="only these per-game payloads (default all)",
    )
    args = ap.parse_args(argv)

    archive = Archive(data_dir())
    fetcher = Fetcher(max_calls=args.max_calls)
    code = 0
    for season in args.season:
        r = backfill_season(
            archive,
            fetcher,
            season,
            kinds=tuple(args.kind or GAME_KINDS),
            refresh_games=args.refresh_games,
            retry_empty=args.retry_empty,
        )
        print(
            f"{season}: fetched {r.fetched}, empty {r.empty}, errors {r.errors}, skipped {r.skipped}, "
            f"pending {r.pending}" + (f"; stopped: {r.stopped}" if r.stopped else "")
        )
        for k in r.error_keys:
            print(f"  error: {k}")
        if r.stopped == "rate_limited":
            print("HTTP 429: stopped. Don't rerun for a while.", file=sys.stderr)
            return 2
        if r.stopped in ("errors", "no_game_list"):
            code = 1
            break
        if r.stopped == "budget":
            break
    print(f"calls made: {fetcher.calls}")
    return code


if __name__ == "__main__":
    sys.exit(main())
