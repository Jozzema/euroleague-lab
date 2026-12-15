"""Fantasy fetcher against a fake API: what snapshot and history fetch, skip and archive, that a run only
ever reads, and that 401 / 429 / budget stops fire and leave nothing half-written."""

import gzip
import json
from datetime import UTC, datetime

import pytest

from euroleague_lab.archive import Archive
from euroleague_lab.fantasy import (
    SEASON,
    FantasyFetcher,
    config_url,
    history,
    injuries_url,
    players_url,
    schedule_url,
    snapshot,
    trend_url,
)

NOW = datetime(2026, 12, 12, 9, 30, 5, tzinfo=UTC)
TS = "20261212T093005Z"


class Resp:
    def __init__(self, status, body=b""):
        self.status_code, self.content = status, body


class FakeAPI:
    """A requests.Session stand-in with only `get`: any other method would raise AttributeError."""

    def __init__(self, routes):
        self.routes = routes
        self.calls: list[str] = []

    def get(self, url, headers=None, timeout=None):
        self.calls.append(url)
        status, body = self.routes.get(url, (404, b'{"code":"NOT_FOUND"}'))
        return Resp(status, body)


def ok(obj):
    return (200, json.dumps(obj).encode())


def config(current=3):
    """Matchdays 1..4 with ids 101..104; `current` is the matchday open for trades."""
    return ok(
        {
            "data": {
                "current_matchday": {"id": 100 + current, "number": current, "num_rounds": 1},
                "matchdays": [{"id": 100 + n, "number": n} for n in range(1, 5)],
            }
        }
    )


def players(*ids):
    return ok({"data": [{"id": i, "quotation": 10.0, "popularity": 0.1} for i in ids]})


def routes(current=3):
    r = {config_url(): config(current), injuries_url(): ok({"data": {"players": []}})}
    r[players_url(101)] = players(1, 2)
    r[players_url(102)] = players(2, 3)
    r[players_url(103)] = players(1, 2, 3, 4)
    for md in (101, 102, 103):
        r[schedule_url(md)] = ok({"data": {"id": md, "rounds": []}})
    for pid in (1, 2, 3, 4):
        r[trend_url(pid)] = ok({"data": {"trend": [{"fantasy_pts": pid}]}})
    return r


def fetcher(api, max_calls=1000):
    return FantasyFetcher(session=api, max_calls=max_calls, sleep=lambda s: None)


def files(root):
    raw = root / "raw"
    return sorted(str(p.relative_to(raw)) for p in raw.rglob("*.json.gz"))


def log(root):
    return [json.loads(x) for x in (root / "raw" / "_fetch_log.jsonl").read_text().splitlines()]


def test_snapshot_archives_the_current_matchday_under_one_timestamp(tmp_path):
    api = FakeAPI(routes())
    res = snapshot(Archive(tmp_path), fetcher(api), NOW)

    assert res.stopped is None and res.errors == [] and res.fetched == 4
    assert api.calls == [config_url(), players_url(103), schedule_url(103), injuries_url()]
    assert files(tmp_path) == [
        f"fantasy_config/{SEASON}/{TS}.json.gz",
        f"fantasy_injuries/{SEASON}/{TS}.json.gz",
        f"fantasy_players/{SEASON}/103_{TS}.json.gz",
        f"fantasy_schedule/{SEASON}/103_{TS}.json.gz",
    ]
    saved = tmp_path / "raw" / "fantasy_players" / SEASON / f"103_{TS}.json.gz"
    assert json.loads(gzip.decompress(saved.read_bytes()))["data"][3]["id"] == 4  # stored as served


def test_history_fetches_past_matchdays_and_trends_once(tmp_path):
    api = FakeAPI(routes(current=3))
    res = history(Archive(tmp_path), fetcher(api), NOW)

    assert res.stopped is None and res.errors == []
    # matchdays 1 and 2 are past (3 is current); players seen in them: 1, 2, 3 (4 only appears in 3)
    assert set(api.calls) == {
        config_url(),
        players_url(101),
        schedule_url(101),
        players_url(102),
        schedule_url(102),
        trend_url(1),
        trend_url(2),
        trend_url(3),
    }
    assert f"fantasy_trend/{SEASON}/3_md2.json.gz" in files(tmp_path)

    api2 = FakeAPI(routes(current=3))
    res2 = history(Archive(tmp_path), fetcher(api2), NOW)
    assert api2.calls == [config_url()]  # everything else already archived
    assert res2.fetched == 0 and res2.skipped == 7


def test_history_after_the_next_matchday_refreshes_trends_only_for_it(tmp_path):
    history(Archive(tmp_path), fetcher(FakeAPI(routes(current=3))), NOW)
    api = FakeAPI(routes(current=4))
    history(Archive(tmp_path), fetcher(api), NOW)

    assert set(api.calls) == {config_url(), players_url(103), schedule_url(103)} | {
        trend_url(p) for p in (1, 2, 3, 4)
    }


def test_expired_token_stops_at_once_and_writes_nothing(tmp_path):
    r = routes()
    r[config_url()] = (401, b'{"code":"UNAUTHENTICATED"}')
    api = FakeAPI(r)
    res = snapshot(Archive(tmp_path), fetcher(api), NOW)

    assert res.stopped == "token_expired"
    assert api.calls == [config_url()]
    assert files(tmp_path) == []
    assert [e["status"] for e in log(tmp_path)] == ["unauthorized"]


def test_expired_token_mid_history_stops_without_further_calls(tmp_path):
    r = routes()
    r[schedule_url(101)] = (401, b"{}")
    api = FakeAPI(r)
    res = history(Archive(tmp_path), fetcher(api), NOW)

    assert res.stopped == "token_expired"
    assert api.calls[-1] == schedule_url(101) and len(api.calls) == 3


def test_rate_limit_stops_and_is_logged(tmp_path):
    r = routes()
    r[players_url(103)] = (429, b"")
    api = FakeAPI(r)
    res = snapshot(Archive(tmp_path), fetcher(api), NOW)

    assert res.stopped == "rate_limited"
    assert len(api.calls) == 2
    assert log(tmp_path)[-1]["status"] == "rate_limited"


def test_failed_call_is_an_error_not_a_file(tmp_path):
    r = routes()
    del r[schedule_url(103)]  # 404
    res = snapshot(Archive(tmp_path), fetcher(FakeAPI(r)), NOW)

    assert res.errors == ["fantasy_schedule"] and res.fetched == 3
    assert not any(f.startswith("fantasy_schedule") for f in files(tmp_path))


def test_budget_stops_the_run(tmp_path):
    api = FakeAPI(routes())
    res = history(Archive(tmp_path), fetcher(api, max_calls=3), NOW)
    assert res.stopped == "budget" and len(api.calls) == 3


@pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
def test_fetcher_has_no_way_to_write(method):
    assert not hasattr(FantasyFetcher, method)
