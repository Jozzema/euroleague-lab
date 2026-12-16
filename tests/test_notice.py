"""Notices: only actions that move points, only when they change, and what was sent is remembered."""

import json
from datetime import UTC, datetime, timedelta

from euroleague_lab import notice

NOW = datetime(2026, 12, 22, 9, 5, tzinfo=UTC)
LOCKS = [
    {"matchday_id": 1545, "matchday": 18, "turn": 1, "locks_at": "2026-12-22T16:59:00+00:00"},
    {"matchday_id": 1545, "matchday": 18, "turn": 2, "locks_at": "2026-12-23T16:59:00+00:00"},
]
STARTERS = ["A", "B", "C", "D", "E"]


def entry(
    objective="xp", at=NOW - timedelta(minutes=5), trades=(), captain="A", sixth="F", now=None, md=1545
):
    """A plan with starters A-E and sixth F; `now` is the line-up as set in the game."""
    e = {
        "at": at.isoformat(),
        "team": "agent",
        "objective": objective,
        "matchday_id": md,
        "matchday": md - 1527,
        "decision": "would keep the squad, set line-up",
        "budget": 104.8,
        "trades_left": 4,
        "trades": [{"out": o, "out_price": 9.0, "in": i, "in_price": 11.5} for o, i in trades],
        "gain_xp": 3.2,
        "shared": [4, 4],
        "plan": {
            "captain": captain,
            "starters": STARTERS,
            "sixth": sixth,
            "bench": ["G", "H", "I", "J"],
            "coach": "K",
            "cost": 104.1,
        },
        "lineup": now or {"captain": "A", "full": sorted([*STARTERS, "F"])},
    }
    return e


def write(root, *entries):
    d = root / "journal" / "agent"
    d.mkdir(parents=True, exist_ok=True)
    for n, e in enumerate(entries):
        (d / f"{e['matchday_id']}_agent_{e['objective']}_{n}.json").write_text(json.dumps(e))


def test_swapping_the_sixth_man_with_a_starter_is_not_an_action():
    # Seen on 13 Dec: the solver put Perrin sixth and Jones starting; both score in full.
    swapped = entry(sixth="E", now={"captain": "A", "full": sorted([*STARTERS, "E"])})
    swapped["plan"]["starters"] = ["A", "B", "C", "D", "F"]
    swapped["lineup"]["full"] = sorted(["A", "B", "C", "D", "E", "F"])
    assert notice.actions(swapped) == {}
    assert "nothing to do" in notice.render([swapped], LOCKS, None)


def test_transfers_and_a_new_captain_are_listed_with_prices_and_lock_time():
    e = entry(trades=[("F", "Z")], captain="B")
    e["plan"]["sixth"] = "Z"
    text = notice.render([e], LOCKS, None)
    assert "1 transfer (of 4 left)" in text
    assert "out **F** (9.0) → in **Z** (11.5)" in text
    assert "captain **B** (now A)" in text
    assert "transfers lock Tue 22 Dec 17:59 (Madrid)" in text
    assert notice.actions(e) == {
        "trades": [("F", "Z")],
        "captain": "B",
        "full": ["A", "B", "C", "D", "E", "Z"],
    }


def test_the_same_actions_are_not_sent_twice_but_a_change_is(tmp_path):
    write(tmp_path, entry("xp"), entry("heat", captain="C"))
    first = notice.render(notice.latest_entries(tmp_path, NOW), LOCKS, None)
    sent = tmp_path / "notice.md"
    sent.write_text(first)
    notice.record(tmp_path, sent, NOW)
    prev = notice.last_fingerprint(tmp_path, 1545)

    # The next run plans the same moves: silence.
    write(tmp_path, entry("xp", at=NOW), entry("heat", at=NOW, captain="C"))
    assert notice.render(notice.latest_entries(tmp_path, NOW), LOCKS, prev) == ""

    # An injury changes one team's plan: a new notice, flagged as a change.
    write(tmp_path, entry("xp", at=NOW), entry("heat", at=NOW, captain="D"))
    text = notice.render(notice.latest_entries(tmp_path, NOW), LOCKS, prev)
    assert "Changed since the last notice" in text and "captain **D**" in text


def test_only_fresh_plans_of_the_newest_matchday_count(tmp_path):
    write(tmp_path, entry("xp", at=NOW - timedelta(hours=4)))
    assert notice.latest_entries(tmp_path, NOW) == []
    write(tmp_path, entry("xp", md=1544), entry("heat"))
    assert [e["objective"] for e in notice.latest_entries(tmp_path, NOW)] == ["heat"]


def test_no_plan_means_no_notice():
    closed = {k: v for k, v in entry().items() if k != "plan"} | {"decision": "none: trades are not open"}
    assert notice.render([closed], LOCKS, None) == ""


def test_an_empty_notice_is_not_recorded(tmp_path):
    empty = tmp_path / "notice.md"
    empty.write_text("")
    assert notice.record(tmp_path, empty, NOW) is None
    assert notice.last_fingerprint(tmp_path, 1545) is None


def test_between_turns_the_notice_names_the_turn_its_lock_and_the_scores_in():
    before = entry()  # nothing to do before turn 1
    after = entry(captain="B") | {"turn": 2, "scores": {"A": 3.5}}
    text = notice.render([after], LOCKS, notice.fingerprint([before]))
    assert "R18, turn 2: line-up changes only, lock Wed 23 Dec 17:59 (Madrid)" in text
    assert "already scored: A 3.5" in text
    # A new turn always gets its notice, even when it says nothing new to do.
    quiet = entry() | {"turn": 2}
    assert "nothing to do" in notice.render([quiet], LOCKS, notice.fingerprint([before]))


def test_between_turns_the_notice_gives_the_odds_and_who_had_no_score():
    odds = [
        {"player": "A", "scored": 4.0, "benched": True, "vs": "G", "chance": 0.62},
        {"player": "B", "scored": 30.0, "benched": False, "vs": "H", "chance": 0.08},
    ]
    busy = entry(captain="B") | {"turn": 2, "odds": odds, "unscored": ["C"]}
    text = notice.render([busy], LOCKS, None)
    assert "- A scored 4, to the bench: G 62% to beat that" in text
    assert "- B scored 30, stays: best bench option H 8%" in text
    assert "- no score yet for C: left where they are" in text
    quiet = entry() | {"turn": 2, "odds": odds[1:]}
    assert "best bench option H 8%" in notice.render([quiet], LOCKS, None)


def test_in_a_transfer_window_the_notice_shows_credits_against_squad_value():
    quiet = entry() | {"current_cost": 104.6}
    text = notice.render([quiet], LOCKS, None)
    assert "- credits 104.8; squad worth 104.6 at today's prices (+0.2)" in text
    swap = entry(captain="B") | {"current_cost": 105.1}
    assert "squad worth 105.1 at today's prices (-0.3)" in notice.render([swap], LOCKS, None)
    turn2 = entry() | {"turn": 2}  # between turns there is no market
    assert "squad worth" not in notice.render([turn2], LOCKS, None)
