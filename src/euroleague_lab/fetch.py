"""A gentle HTTP fetcher for the EuroLeague APIs: a pause between calls, a call budget per run, and a
hard stop on HTTP 429 (never retried)."""

import time
from collections.abc import Callable

import requests

API = "https://api-live.euroleague.net"
LIVE = "https://live.euroleague.net/api"
HEADERS = {"User-Agent": "euroleague-lab/0.1"}

# Per-game payloads we keep (docs/data-sources.md). Skipped as repeats: `game_stats` (the box score) and
# the single-game endpoint (the season's game list carries the same fields for every game).
GAME_KINDS = {
    "boxscore": lambda s, g: f"{LIVE}/Boxscore?gamecode={g}&seasoncode={s}",
    "pbp": lambda s, g: f"{LIVE}/PlaybyPlay?gamecode={g}&seasoncode={s}",
    "shots": lambda s, g: f"{LIVE}/Points?gamecode={g}&seasoncode={s}",
}


def games_url(season: str) -> str:
    return f"{API}/v2/competitions/E/seasons/{season}/games"


class RateLimited(Exception):
    """HTTP 429: stop the run; do not retry."""


class BudgetExhausted(Exception):
    """This run's call budget is spent."""


class Fetcher:
    def __init__(
        self,
        session=None,
        pause_s: float = 1.5,
        max_calls: int = 1000,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.session = session or requests.Session()
        self.pause_s = pause_s
        self.max_calls = max_calls
        self.sleep = sleep
        self.calls = 0

    def get(self, url: str) -> tuple[int, bytes]:
        if self.calls >= self.max_calls:
            raise BudgetExhausted(f"{self.calls} calls made")
        if self.calls:
            self.sleep(self.pause_s)
        self.calls += 1
        r = self.session.get(url, headers=HEADERS, timeout=30)
        if r.status_code == 429:
            raise RateLimited(url)
        return r.status_code, r.content
