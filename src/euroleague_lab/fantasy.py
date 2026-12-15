"""Read-only fetcher for the fantasy game (Dunkest's Fantaking API; docs/data-sources.md).

    python -m euroleague_lab.fantasy snapshot   # now: config, current matchday's players list, schedule
    python -m euroleague_lab.fantasy history    # past matchdays' players lists and schedules, points trends

`snapshot` is meant to run often (ownership, P(playing) and injuries change before each deadline and are
gone afterwards: the API only serves today's values). Its files are keyed by matchday and UTC time.
`history` fills what the API still serves for past matchdays (prices, results) and each player's points
per matchday; it skips what is already archived, so it can be rerun.

GET only: the session is used for nothing else. Needs EL_FANTASY_TOKEN in .env (never printed or logged:
it travels in a header, and the logged URLs carry no token). Stops on 401 (token expired: exit 3) and on
429 (exit 2), like the EuroLeague fetcher.
"""

import argparse
import json
import os
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from urllib.parse import urlencode

import requests
from dotenv import load_dotenv

from euroleague_lab.archive import Archive
from euroleague_lab.config import REPO, data_dir
from euroleague_lab.fetch import BudgetExhausted, Fetcher, RateLimited

API = "https://fantaking-api.dunkest.com/api/v1"
SEASON = "E2026"
LEAGUE = 10  # EuroLeague (11 is EuroCup)
COMPETITION = 49  # also the schedule and players-list id in 2026-27


class TokenExpired(Exception):
    """HTTP 401: the token is missing, wrong or expired. Stop; a new one has to be put in .env."""


class FantasyFetcher(Fetcher):
    def get(self, url: str) -> tuple[int, bytes]:
        http, content = super().get(url)
        if http == 401:
            raise TokenExpired(url)
        return http, content


def url(path: str, **params) -> str:
    return API + path + ("?" + urlencode(params) if params else "")


def config_url() -> str:
    return url(f"/leagues/{LEAGUE}/config")


def players_url(matchday_id: int) -> str:
    return url(f"/players-lists/{COMPETITION}/matchdays/{matchday_id}/players", per_page=500, page=1)


def schedule_url(matchday_id: int) -> str:
    return url(f"/schedules/{COMPETITION}/matchdays/{matchday_id}", lang="en")


def injuries_url() -> str:
    return url(f"/leagues/{LEAGUE}/injuries", lang="en")


def trend_url(player_id: int) -> str:
    return url(f"/players/{player_id}/trend", league=LEAGUE)


def session(token: str) -> requests.Session:
    s = requests.Session()
    s.headers.update({"Authorization": f"Bearer {token}", "Accept": "application/json"})
    return s


@dataclass
class Result:
    fetched: int = 0
    skipped: int = 0
    errors: list[str] = field(default_factory=list)
    stopped: str | None = None  # "token_expired" | "rate_limited" | "budget"


def _save(archive: Archive, fetcher: Fetcher, kind: str, key: str, u: str) -> dict | None:
    """One call, archived and logged. Returns the parsed body, or None if it wasn't a 200 with content."""
    log_key = f"{SEASON}/{key}"
    try:
        http, content = fetcher.get(u)
    except TokenExpired:
        archive.log(kind=kind, key=log_key, url=u, status="unauthorized", http=401)
        raise
    except RateLimited:
        archive.log(kind=kind, key=log_key, url=u, status="rate_limited", http=429)
        raise
    if http == 200 and content.strip():
        archive.write(kind, SEASON, key, content)
        archive.log(kind=kind, key=log_key, url=u, status="ok", http=http, content=content)
        return json.loads(content)
    archive.log(kind=kind, key=log_key, url=u, status="error", http=http, content=content)
    return None


def _stamp(now: datetime) -> str:
    return now.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def _run(body) -> Result:
    res = Result()
    try:
        body(res)
    except TokenExpired:
        res.stopped = "token_expired"
    except RateLimited:
        res.stopped = "rate_limited"
    except BudgetExhausted:
        res.stopped = "budget"
    return res


def snapshot(archive: Archive, fetcher: Fetcher, now: datetime) -> Result:
    """Config, then the current matchday's players list and schedule, all keyed by the same time."""
    ts = _stamp(now)

    def body(res: Result):
        config = _save(archive, fetcher, "fantasy_config", ts, config_url())
        if config is None:
            res.errors.append("fantasy_config")
            return
        res.fetched += 1
        md = config["data"]["current_matchday"]["id"]
        for kind, u in (("fantasy_players", players_url(md)), ("fantasy_schedule", schedule_url(md))):
            if _save(archive, fetcher, kind, f"{md}_{ts}", u) is None:
                res.errors.append(kind)
            else:
                res.fetched += 1
        if _save(archive, fetcher, "fantasy_injuries", ts, injuries_url()) is None:
            res.errors.append("fantasy_injuries")
        else:
            res.fetched += 1

    return _run(body)


def history(archive: Archive, fetcher: Fetcher, now: datetime) -> Result:
    """Past matchdays' players lists and schedules (once each, keyed by matchday id) and every listed
    player's points trend as of the last finished matchday (keyed <player>_md<number>)."""
    ts = _stamp(now)

    def body(res: Result):
        config = _save(archive, fetcher, "fantasy_config", ts, config_url())
        if config is None:
            res.errors.append("fantasy_config")
            return
        current = config["data"]["current_matchday"]
        past = [m for m in config["data"]["matchdays"] if m["number"] < current["number"]]

        player_ids: set[int] = set()
        for m in past:
            calls = (("fantasy_players", players_url(m["id"])), ("fantasy_schedule", schedule_url(m["id"])))
            for kind, u in calls:
                key = str(m["id"])
                if archive.has(kind, SEASON, key):
                    res.skipped += 1
                    data = archive.read(kind, SEASON, key)
                else:
                    data = _save(archive, fetcher, kind, key, u)
                    if data is None:
                        res.errors.append(f"{kind} {key}")
                        continue
                    res.fetched += 1
                if kind == "fantasy_players":
                    player_ids |= {p["id"] for p in data["data"]}

        if not past:
            return
        as_of = max(m["number"] for m in past)
        for pid in sorted(player_ids):
            key = f"{pid}_md{as_of}"
            if archive.has("fantasy_trend", SEASON, key):
                res.skipped += 1
            elif _save(archive, fetcher, "fantasy_trend", key, trend_url(pid)) is None:
                res.errors.append(f"fantasy_trend {key}")
            else:
                res.fetched += 1

    return _run(body)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("command", choices=("snapshot", "history"))
    ap.add_argument("--max-calls", type=int, default=600)
    args = ap.parse_args(argv)

    load_dotenv(REPO / ".env")
    token = os.environ.get("EL_FANTASY_TOKEN")
    if not token:
        print("EL_FANTASY_TOKEN is not set in .env", file=sys.stderr)
        return 3
    fetcher = FantasyFetcher(session=session(token), max_calls=args.max_calls)
    run = snapshot if args.command == "snapshot" else history
    r = run(Archive(data_dir()), fetcher, datetime.now(UTC))

    print(
        f"{args.command}: fetched {r.fetched}, skipped {r.skipped}, errors {len(r.errors)}, "
        f"calls {fetcher.calls}"
    )
    for e in r.errors:
        print(f"  error: {e}")
    if r.stopped == "token_expired":
        print("HTTP 401: the token in .env is missing or expired. Put a fresh one in.", file=sys.stderr)
        return 3
    if r.stopped == "rate_limited":
        print("HTTP 429: stopped. Don't rerun for a while.", file=sys.stderr)
        return 2
    if r.stopped == "budget":
        print("call budget spent; rerun to continue", file=sys.stderr)
    return 1 if r.errors else 0


if __name__ == "__main__":
    sys.exit(main())
