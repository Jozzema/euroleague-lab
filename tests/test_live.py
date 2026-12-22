import gzip
import json

from euroleague_lab import live


def match(start):
    return {"id": 1, "started_at": start}


SCHEDULE = {
    "id": 1544,
    "number": 17,
    "rounds": [
        {
            "number": 1,
            "matches": [match("2026-12-15T19:15:00.000000Z"), match("2026-12-15T17:00:00.000000Z")],
        },
        {"number": 2, "matches": [match("2026-12-16T17:30:00.000000Z")]},
        {"number": 3, "matches": []},
    ],
}


def test_turn_locks_a_minute_before_its_first_tip_off():
    rows = live.turn_locks(SCHEDULE)
    assert [(r["turn"], r["locks_at"]) for r in rows] == [
        (1, "2026-12-15T16:59:00+00:00"),
        (2, "2026-12-16T17:29:00+00:00"),
    ]
    assert all(r["matchday_id"] == 1544 for r in rows)


def test_latest_schedule_is_the_newest_snapshot(tmp_path):
    d = tmp_path / "raw" / "fantasy_schedule" / "E2026"
    d.mkdir(parents=True)
    for name, number in (("1544_20261213T090000Z", 17), ("1545_20261217T090000Z", 18), ("1543", 16)):
        with gzip.open(d / f"{name}.json.gz", "wb") as f:
            f.write(json.dumps({"data": {"id": 0, "number": number}}).encode())
    assert live.latest_schedule(tmp_path)["number"] == 18


class FakeSession:
    def post(self, url, json, headers, timeout):
        self.url, self.json, self.headers = url, json, headers
        return type("R", (), {"raise_for_status": lambda self: None})()


def test_publish_upserts_by_matchday_and_turn():
    s = FakeSession()
    live.publish(live.turn_locks(SCHEDULE), "https://x.supabase.co/", "k", session=s)
    assert s.url == "https://x.supabase.co/rest/v1/turn_lock?on_conflict=matchday_id,turn"
    assert "merge-duplicates" in s.headers["Prefer"]
    assert len(s.json) == 2


def test_a_lock_day_is_the_madrid_date_of_a_turn_lock():
    from datetime import UTC, datetime

    rows = [{"locks_at": "2026-12-22T23:29:00+00:00"}]  # Wed 23 Dec 00:29 in Madrid
    assert not live.lock_day(rows, datetime(2026, 12, 22, 9, 0, tzinfo=UTC))
    assert live.lock_day(rows, datetime(2026, 12, 23, 8, 0, tzinfo=UTC))
    assert not live.lock_day([], datetime(2026, 12, 23, 8, 0, tzinfo=UTC))
