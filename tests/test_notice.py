"""Notices: one table comparing the teams on their objectives, each team's squad now and with the plan,
only actions that move points, only when they change, only on lock days, and what was sent is
remembered."""

import gzip
import json
from datetime import UTC, datetime, timedelta

from euroleague_lab import notice

NOW = datetime(2026, 12, 22, 9, 5, tzinfo=UTC)
LOCKS = [
    {"matchday_id": 1545, "matchday": 18, "turn": 1, "locks_at": "2026-12-22T16:59:00+00:00"},
    {"matchday_id": 1545, "matchday": 18, "turn": 2, "locks_at": "2026-12-23T16:59:00+00:00"},
]
STARTERS = ["A", "B", "C", "D", "E"]
POS = {"A": "G", "B": "G", "C": "F", "D": "F", "E": "C", "F": "C"}
POS |= {"G": "G", "H": "F", "I": "F", "J": "C", "K": "HC", "Z": "C"}
SQUAD = [*STARTERS, "F", "G", "H", "I", "J", "K"]


def detail(names, xp=10.0):
    return {n: {"pos": POS[n], "xp": xp, "price": 9.0, "rise": 0.1} for n in names}


def entry(
    objective="xp", at=NOW - timedelta(minutes=5), trades=(), captain="A", sixth="F", now=None, md=1545
):
    """A plan with starters A-E (2-2-1) and sixth F; `now` is the line-up as set in the game, by
    default the same squad in the same slots with A as captain."""
    ins = [i for _, i in trades]
    plan_names = [n for n in SQUAD if n not in {o for o, _ in trades}] + ins
    e = {
        "at": at.isoformat(),
        "team": "agent",
        "objective": objective,
        "matchday_id": md,
        "matchday": md - 1527,
        "decision": "would keep the squad, set line-up",
        "budget": 104.8,
        "trades_left": 4,
        "current": SQUAD,
        "trades": [{"out": o, "out_price": 9.0, "in": i, "in_price": 11.5} for o, i in trades],
        "gain_xp": 3.2,
        "shared": [4, 4],
        "keep": {"formation_id": 27, "xp": 100.0, "sd": 30.0, "own_mean": 0.2, "rise": 0.4},
        "plan": {
            "formation_id": 27,
            "captain": captain,
            "starters": STARTERS,
            "sixth": sixth,
            "bench": ["G", "H", "I", "J"],
            "coach": "K",
            "cost": 104.1,
            "xp": 103.2,
            "sd": 32.0,
            "own_mean": 0.1,
            "rise": 0.9,
            "detail": detail(plan_names) | detail(ins, xp=11.0),
        },
        "lineup": now
        or {
            "captain": "A",
            "full": sorted([*STARTERS, "F"]),
            "slots": {n: i for i, n in enumerate(SQUAD, 1)},
            "pos": {n: POS[n] for n in SQUAD},
        },
    }
    return e


def write(root, *entries):
    d = root / "journal" / "agent"
    d.mkdir(parents=True, exist_ok=True)
    for n, e in enumerate(entries):
        name = f"{e['matchday_id']}_agent_{e['objective']}_{n}_{e['at'][:16].replace(':', '')}.json"
        (d / name).write_text(json.dumps(e))


def row(text, label):
    """The summary or squad row that starts with this label."""
    start = f"| {label} |" if label else "| |"
    return next(line for line in text.splitlines() if line.startswith(start))


def test_swapping_the_sixth_man_with_a_starter_is_not_an_action():
    # Seen on 13 Dec: the solver put Perrin sixth and Jones starting; both score in full.
    swapped = entry(sixth="E")
    swapped["plan"]["starters"] = ["A", "B", "C", "D", "F"]
    assert notice.actions(swapped) == {}
    text = notice.render([swapped], LOCKS, None)
    assert "#### xP: nothing to do" in text and "| Now | Plan |" not in text


def test_a_transfer_and_a_new_captain_side_by_side_with_positions():
    e = entry(trades=[("F", "Z")], captain="B")
    e["plan"]["sixth"] = "Z"
    text = notice.render([e], LOCKS, None)
    assert "transfers lock Tue 22 Dec 17:59 (Madrid)" in text
    assert "#### xP: 1 transfer, +3.2 expected points" in text
    assert row(text, "Sixth man") == "| Sixth man | ~~F (C)~~ | **Z (C)** 🆕 | 11.0 |"
    assert "| | B (G) | B (G) © | 10.0 |" in text
    assert row(text, "Starters") == "| Starters | A (G) | A (G) | 10.0 |"
    assert row(text, "Coach") == "| Coach | K (HC) | K (HC) | 10.0 |"
    assert notice.LEGEND in text
    assert notice.actions(e) == {
        "trades": [("F", "Z")],
        "captain": "B",
        "full": ["A", "B", "C", "D", "E", "Z"],
    }


def test_the_summary_compares_the_teams_on_what_each_goal_is_judged_by():
    xp, heat = entry("xp", captain="B"), entry("heat", trades=[("F", "Z")])
    heat["plan"]["sixth"] = "Z"
    heat["plan"] |= {"sd": 40.0, "own_mean": 0.05}
    text = notice.render([xp, heat], LOCKS, None)
    assert row(text, "") == "| | **xP** | **Heat Check** |"
    assert row(text, "Goal") == "| Goal | most expected points | best chance of a top round score |"
    assert row(text, "Transfers") == "| Transfers | 0 of 4 | 1 of 4 |"
    heat["window"] = {"changes": 7, "max": 11}  # unlimited window: the count from its starting squad
    assert row(notice.render([xp, heat], LOCKS, None), "Transfers") == (
        "| Transfers | 0 of 4 | 1 swap; window 7 of 11 after them |"
    )
    del heat["window"]
    assert row(text, "Formation") == "| Formation | **2-2-1** | **2-2-1** |"
    assert row(text, "Captain") == "| Captain | A (G) → **B (G)** | **A (G)** |"
    assert (
        row(text, "Expected points")
        == "| Expected points | 100.0 → **103.2** (+3.2) | 100.0 → **103.2** (+3.2) |"
    )
    assert row(text, "Spread (sd)") == "| Spread (sd) | 30.0 → **32.0** | 30.0 → **40.0** |"
    # A good day is the 90th percentile: xp + 1.28 sd.
    assert row(text, "Good day (1 in 10)") == "| Good day (1 in 10) | 138 → **144** | 138 → **154** |"
    assert row(text, "Owned by (average)") == "| Owned by (average) | 20% → **10%** | 20% → **5%** |"
    assert row(text, "Expected value rise") == "| Expected value rise | +0.4 → **+0.9** | +0.4 → **+0.9** |"
    assert row(text, "Credits") == "| Credits | 104.1 of 104.8 (0.7 left) | 104.1 of 104.8 (0.7 left) |"
    xp["shared_with"], heat["shared_with"] = {"heat": 3, "value": 4}, {"xp": 3, "value": 2}
    text = notice.render([xp, heat], LOCKS, None)
    assert (
        row(text, "Shared with the others")
        == "| Shared with the others | Buy Low 4 · Heat Check 3 | xP 3 · Buy Low 2 |"
    )


def test_the_same_six_in_another_formation_shows_the_formation_as_set():
    # Seen on 22 Dec: the plan split the same six 1-2-2 against 1-3-1 as set, and said nothing to do.
    e = entry()
    e["plan"] |= {"starters": ["A", "C", "D", "E", "F"], "sixth": "B", "formation_id": 29}
    text = notice.render([e], LOCKS, None)
    assert row(text, "Formation") == "| Formation | **2-2-1** |" and "nothing to do" in text


def test_a_new_formation_and_a_player_moving_off_the_bench_are_marked():
    e = entry()
    e["plan"] |= {"starters": ["A", "B", "G", "D", "E"], "bench": ["C", "H", "I", "J"], "formation_id": 31}
    text = notice.render([e], LOCKS, None)
    assert row(text, "Formation") == "| Formation | 2-2-1 → **3-1-1** |"
    assert "| | C (F) ↕ | G (G) ↕ | 10.0 |" in text
    assert "| Bench | H (F) | H (F) | 10.0 |" in text and "| | G (G) ↕ | C (F) ↕ | 10.0 |" in text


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
    assert "Changed since the last notice" in text and "D (F) ©" in text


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
    assert row(text, "Starters") == "| Starters | A (G) | A (G) | 3.5 scored |"
    assert row(text, "Transfers") == "| Transfers | none (turn 2: line-up only) |"
    assert "| Credits |" not in text  # between turns there is no market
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


def test_players_ruled_out_by_hand_are_named_and_a_typo_is_flagged():
    e = entry(captain="B") | {"ruled_out": {"out": ["Zacharie Perrin"], "unknown": ["Perin"]}}
    text = notice.render([e, entry("heat") | {"ruled_out": {"out": ["Zacharie Perrin"]}}], LOCKS, None)
    assert text.count("Treated as out (EL_OUT): Zacharie Perrin.") == 1
    assert "- EL_OUT: no player found for Perin" in text
    stale = entry(captain="B") | {"ruled_out": {"ignored": "EL_OUT is for R17, this is R18"}}
    assert "- EL_OUT is for R17, this is R18" in notice.render([stale], LOCKS, None)


def test_older_journal_entries_without_slots_still_render():
    e = entry(trades=[("F", "Z")])
    e["plan"]["sixth"] = "Z"
    e["lineup"] = {"captain": "A", "full": sorted([*STARTERS, "F"])}
    text = notice.render([e], LOCKS, None)
    assert row(text, "On court").startswith("| On court | A (G) | A (G) © |")
    assert "| | ~~F~~ | **Z (C)** 🆕 | 11.0 |" in text  # older entries don't carry a leaver's position


def schedule(root, md_id, number, tipoffs):
    d = root / "raw" / "fantasy_schedule" / "E2026"
    d.mkdir(parents=True, exist_ok=True)
    rounds = [{"number": i, "matches": [{"started_at": t}]} for i, t in enumerate(tipoffs, 1)]
    data = {"data": {"id": md_id, "number": number, "rounds": rounds}}
    (d / f"{md_id}_20261219T080000Z.json.gz").write_bytes(gzip.compress(json.dumps(data).encode()))


def test_notices_only_on_a_day_a_turn_locks(tmp_path):
    # Turns lock Tue 22 and Wed 23 Dec; the window opened on Sat 19.
    schedule(tmp_path, 1545, 18, ["2026-12-22T17:00:00Z", "2026-12-23T17:00:00Z"])
    saturday = datetime(2026, 12, 19, 9, 5, tzinfo=UTC)
    write(tmp_path, entry("xp", at=saturday - timedelta(minutes=5), captain="B"))
    assert notice.notice_text(tmp_path, saturday) == ("", "not a lock day")
    write(tmp_path, entry("xp", captain="B"))
    text, why = notice.notice_text(tmp_path, NOW)
    assert text.startswith("### R18: transfers lock Tue 22 Dec 17:59") and why == "written (1 plans)"


def test_heat_check_shows_its_odds_its_linked_spread_and_every_team_its_last_round():
    xp, heat = entry("xp"), entry("heat")
    heat["keep"] |= {"odds": 0.0052, "sd_linked": 33.0}
    heat["plan"] |= {"odds": 0.0074, "sd_linked": 36.0}
    xp["last_round"] = {"pts": 169.45, "position": 48034, "of": 516258}
    text = notice.render([xp, heat], LOCKS, None)
    assert row(text, "Odds of a top-25 score") == "| Odds of a top-25 score | | 0.52% → **0.74%** |"
    assert row(text, "Spread (sd)") == "| Spread (sd) | 30.0 → **32.0** | 33.0 → **36.0** |"
    assert row(text, "Last round") == "| Last round | 169.45 pts, #48,034 of 516,258 (top 9.3%) | |"
    assert "Odds of a top-25 score" not in notice.render([xp], LOCKS, None)  # no Heat Check: no row
