"""Backfill runs against a fake API: what a run fetches, skips, writes and logs, and that every stop
(429, budget, repeated errors, missing game list) actually fires."""

import gzip
import json

import pytest

from euroleague_lab import archive as archive_mod
from euroleague_lab.archive import Archive
from euroleague_lab.backfill import MAX_CONSECUTIVE_ERRORS, backfill_season
from euroleague_lab.fetch import GAME_KINDS, Fetcher, games_url

S = "E2015"


class Resp:
    def __init__(self, status, body=b""):
        self.status_code, self.content = status, body


class FakeAPI:
    """URL -> (status, body). Unknown URLs answer 200 with a small JSON body naming the URL."""

    def __init__(self, routes=None):
        self.routes = routes or {}
        self.calls: list[str] = []

    def get(self, url, headers=None, timeout=None):
        self.calls.append(url)
        status, body = self.routes.get(url, (200, json.dumps({"url": url}).encode()))
        return Resp(status, body)


def game_list(played, unplayed=()):
    data = [{"gameCode": g, "played": True} for g in played]
    data += [{"gameCode": g, "played": False} for g in unplayed]
    return (200, json.dumps({"data": data, "total": len(data)}).encode())


def run(tmp_path, api, max_calls=1000, kinds=("boxscore", "pbp"), **kw):
    sleeps = []
    fetcher = Fetcher(session=api, max_calls=max_calls, sleep=sleeps.append)
    res = backfill_season(Archive(tmp_path), fetcher, S, kinds=kinds, **kw)
    return res, sleeps


def log(tmp_path):
    return [json.loads(x) for x in (tmp_path / "raw" / "_fetch_log.jsonl").read_text().splitlines()]


def test_fetches_played_games_only_and_archives_them_gzipped(tmp_path):
    api = FakeAPI({games_url(S): game_list([1, 2], unplayed=[3])})
    res, sleeps = run(tmp_path, api)

    assert res.fetched == 4 and res.stopped is None and res.pending == 0
    assert len(api.calls) == 5  # game list + 2 games x 2 kinds; game 3 not played
    assert not any("gamecode=3" in u for u in api.calls)
    box = tmp_path / "raw" / "boxscore" / S / "2.json.gz"
    assert json.loads(gzip.decompress(box.read_bytes())) == {"url": GAME_KINDS["boxscore"](S, 2)}
    assert sleeps == [1.5] * 4  # a pause between calls, none before the first
    assert {e["status"] for e in log(tmp_path)} == {"ok"}


def test_rerun_makes_no_calls_when_everything_is_archived(tmp_path):
    api = FakeAPI({games_url(S): game_list([1, 2])})
    run(tmp_path, api)
    api.calls.clear()
    res, _ = run(tmp_path, api)
    assert api.calls == [] and res.skipped == 4 and res.fetched == 0


def test_empty_body_is_logged_not_written_and_not_refetched(tmp_path):
    pbp1 = GAME_KINDS["pbp"](S, 1)
    api = FakeAPI({games_url(S): game_list([1]), pbp1: (200, b"")})
    res, _ = run(tmp_path, api)
    assert res.empty == 1 and res.fetched == 1
    assert not (tmp_path / "raw" / "pbp" / S / "1.json.gz").exists()
    assert [e["status"] for e in log(tmp_path) if e["url"] == pbp1] == ["empty"]

    api.calls.clear()
    run(tmp_path, api)
    assert api.calls == []
    run(tmp_path, api, retry_empty=True)
    assert api.calls == [pbp1]


def test_429_stops_at_once_and_is_logged(tmp_path):
    box2 = GAME_KINDS["boxscore"](S, 2)
    api = FakeAPI({games_url(S): game_list([1, 2, 3]), box2: (429, b"")})
    res, _ = run(tmp_path, api)
    assert res.stopped == "rate_limited"
    assert api.calls[-1] == box2  # nothing after the 429
    assert res.pending == 4  # box2 itself + pbp2, box3, pbp3
    assert log(tmp_path)[-1]["status"] == "rate_limited"


def test_budget_stops_the_run_and_the_next_run_resumes(tmp_path):
    api = FakeAPI({games_url(S): game_list([1, 2, 3])})
    res, _ = run(tmp_path, api, max_calls=3)
    assert res.stopped == "budget" and res.fetched == 2 and res.pending == 4
    res, _ = run(tmp_path, api)
    assert res.fetched == 4 and res.skipped == 2 and res.stopped is None


def test_http_errors_are_logged_and_the_run_goes_on(tmp_path):
    box1 = GAME_KINDS["boxscore"](S, 1)
    api = FakeAPI({games_url(S): game_list([1, 2]), box1: (500, b"oops")})
    res, _ = run(tmp_path, api)
    assert res.errors == 1 and res.fetched == 3 and res.stopped is None
    assert res.error_keys == [f"boxscore {S}/1"]
    # an error is not "empty": the next run tries it again
    api.calls.clear()
    run(tmp_path, api)
    assert api.calls == [box1]


def test_repeated_errors_stop_the_run(tmp_path):
    games = list(range(1, MAX_CONSECUTIVE_ERRORS + 3))
    routes = {GAME_KINDS["boxscore"](S, g): (503, b"") for g in games}
    api = FakeAPI({games_url(S): game_list(games), **routes})
    res, _ = run(tmp_path, api, kinds=("boxscore",))
    assert res.stopped == "errors" and res.errors == MAX_CONSECUTIVE_ERRORS
    assert len(api.calls) == 1 + MAX_CONSECUTIVE_ERRORS
    assert res.pending == len(games) - MAX_CONSECUTIVE_ERRORS


def test_missing_game_list_stops_before_any_game_call(tmp_path):
    api = FakeAPI({games_url(S): (200, b"")})
    res, _ = run(tmp_path, api)
    assert res.stopped == "no_game_list" and api.calls == [games_url(S)]


def test_refresh_games_refetches_the_list_and_picks_up_new_games(tmp_path):
    api = FakeAPI({games_url(S): game_list([1], unplayed=[2])})
    run(tmp_path, api)
    api.routes[games_url(S)] = game_list([1, 2])
    res, _ = run(tmp_path, api)
    assert res.fetched == 0  # stale list: game 2 still unplayed
    res, _ = run(tmp_path, api, refresh_games=True)
    assert res.fetched == 2


def test_a_failed_write_leaves_no_file(tmp_path, monkeypatch):
    def boom(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(archive_mod.os, "replace", boom)
    with pytest.raises(OSError):
        Archive(tmp_path).write("boxscore", S, 1, b"{}")
    folder = tmp_path / "raw" / "boxscore" / S
    assert list(folder.iterdir()) == []  # neither the target nor a leftover temp file


def test_scattered_errors_do_not_stop_the_run(tmp_path):
    # every other game fails: more errors than the limit in total, never that many in a row
    games = list(range(1, 2 * MAX_CONSECUTIVE_ERRORS + 3))
    routes = {GAME_KINDS["boxscore"](S, g): (503, b"") for g in games if g % 2}
    api = FakeAPI({games_url(S): game_list(games), **routes})
    res, _ = run(tmp_path, api, kinds=("boxscore",))
    assert res.errors > MAX_CONSECUTIVE_ERRORS and res.stopped is None and res.pending == 0


def test_cli_kind_fetches_only_that_payload(tmp_path, monkeypatch):
    from euroleague_lab import backfill

    api = FakeAPI({games_url(S): game_list([1, 2])})
    monkeypatch.setattr(backfill, "data_dir", lambda: tmp_path)
    monkeypatch.setattr(
        backfill, "Fetcher", lambda max_calls: Fetcher(session=api, max_calls=max_calls, sleep=lambda s: None)
    )
    assert backfill.main(["--season", S, "--kind", "boxscore"]) == 0
    assert api.calls == [games_url(S), GAME_KINDS["boxscore"](S, 1), GAME_KINDS["boxscore"](S, 2)]
