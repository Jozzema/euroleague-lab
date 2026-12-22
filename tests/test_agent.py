"""The dry-run agent: plans within the trades left, journals, never writes, and obeys its kill switch."""

import json
from datetime import UTC, datetime

import duckdb
import pytest

from euroleague_lab import agent
from euroleague_lab.fantasy import config_url, players_url, trend_url
from euroleague_lab.squad import RISK_SHARES, Player

NOW = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)
MD, TEAM = 1545, 99
POS = {"G": "Guard", "F": "Forward", "C": "Center", "HC": "Head Coach"}


def listed(pid, pos, club, price, p_play=1, injured=False, turn=1):
    return {
        "round": {"number": turn},
        "id": pid,
        "first_name": "P",
        "last_name": str(pid),
        "position": {"name": POS[pos]},
        "team": {"abbreviation": club},
        "quotation": price,
        "probability_of_playing": p_play,
        "is_injured": injured,
    }


# Current squad: ids 1-11, all scoring 10. Market: 21-24 score 30 (one injured), 25 is a 40-point
# centre who'd need two trades' worth of budget.
SQUAD = [(1, "G"), (2, "G"), (3, "G"), (4, "G"), (5, "F"), (6, "F"), (7, "F"), (8, "F"), (9, "C"), (10, "C")]
SQUAD += [(11, "HC")]
PLAYERS = [listed(i, pos, f"K{i}", 8) for i, pos in SQUAD]
PLAYERS += [listed(21, "G", "A", 8), listed(22, "F", "B", 8), listed(23, "F", "C", 8)]
PLAYERS += [listed(24, "G", "D", 8, injured=True), listed(25, "C", "E", 30)]


class FakeAPI:
    """GET only: a write attempt would fail with AttributeError."""

    def __init__(self, status_id=1, trades_used=0, roster=None):
        self.calls = []
        roster = [i for i, _ in SQUAD] if roster is None else roster
        self.routes = {
            config_url(): {"status_id": status_id, "current_matchday": {"id": MD, "number": 18}},
            agent.team_url(TEAM, MD): {
                "credits": 90.0,
                "max_num_trades_per_matchday": 4,
                "trades": trades_used,
            },
            agent.roster_url(TEAM, MD): {
                "formation_id": 27,
                "players": [
                    {"id": i, "court_position": n, "is_captain": n == 2} for n, i in enumerate(roster, 1)
                ],
            },
            players_url(MD): PLAYERS,
        }

    def get(self, url):
        self.calls.append(url)
        if url not in self.routes:
            return 404, b""
        return 200, json.dumps({"data": self.routes[url]}).encode()


@pytest.fixture
def con():
    c = duckdb.connect()
    c.execute("create table fantasy_points (player_id int, matchday int, fantasy_pts double)")
    rows = [(i, md, 10.0) for i, _ in SQUAD for md in range(10, 18)]
    rows += [(i, md, 30.0) for i in (21, 22, 23, 24) for md in range(13, 18)]
    rows += [(25, md, 40.0) for md in range(13, 18)]
    rows += [(21, 12, 500.0)]  # outside the 5-matchday window: must not count
    c.executemany("insert into fantasy_points values (?, ?, ?)", rows)
    return c


def test_plans_within_trades_left_and_skips_the_injured(con):
    e = agent.plan(FakeAPI(trades_used=1), con, TEAM, NOW)
    assert e["trades_left"] == 3
    ins = {t["in_id"] for t in e["trades"]}
    assert len(e["trades"]) <= 3
    assert 24 not in ins  # injured: projected 0
    assert {21, 22, 23} <= ins
    assert e["plan"]["cost"] <= 90.0
    assert e["gain_xp"] > 0


def test_form_window_is_last_five_matchdays(con):
    assert agent.recent_form(con)[21] == 30.0


def test_no_trades_left_keeps_the_squad(con):
    e = agent.plan(FakeAPI(trades_used=4), con, TEAM, NOW)
    assert e["trades"] == []
    assert e["gain_xp"] == 0
    assert e["decision"].startswith("would keep")


def test_does_nothing_unless_trades_are_open(con):
    api = FakeAPI(status_id=2)
    e = agent.plan(api, con, TEAM, NOW)
    assert e["decision"].startswith("none")
    assert api.calls == [config_url()]


def test_journal_written_outside_repo(tmp_path, con):
    e = agent.plan(FakeAPI(), con, TEAM, NOW)
    path = agent.journal(tmp_path, e)
    assert path.parent == tmp_path / "journal" / "agent"
    assert json.loads(path.read_text())["plan"]["roster_body"]["formation_id"]


@pytest.mark.parametrize("mode", ["live", "write", "on", ""])
def test_kill_switch_refuses_anything_but_off_and_dry_run(monkeypatch, mode):
    monkeypatch.setenv("EL_AGENT_MODE", mode)
    with pytest.raises(agent.Refused):
        agent.mode_from_env()


def test_off_by_default_makes_no_calls(monkeypatch):
    monkeypatch.delenv("EL_AGENT_MODE", raising=False)
    monkeypatch.setattr(agent, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setattr(agent, "FantasyFetcher", lambda **k: pytest.fail("fetcher built while off"))
    assert agent.main([]) == 0


def test_brief_report_names_no_players(con, capsys, tmp_path):
    e = agent.plan(FakeAPI(), con, TEAM, NOW)
    agent._report(e, tmp_path / "j.json", brief=True)
    out = capsys.readouterr().out
    assert out.startswith("[xp] matchday 18: ") and out.count("\n") == 1
    assert "P " not in out and "j.json" not in out
    agent._report(e, tmp_path / "j.json")
    assert "P " in capsys.readouterr().out  # the full report, for local runs


def test_teams_from_env(monkeypatch):
    monkeypatch.setenv("EL_AGENT_TEAMS", "1:xp, 2:heat,3:value")
    assert agent.teams_from_env() == [(1, "xp"), (2, "heat"), (3, "value")]
    monkeypatch.setenv("EL_AGENT_TEAMS", "1:xp,2:yolo")
    with pytest.raises(agent.Refused):
        agent.teams_from_env()
    monkeypatch.delenv("EL_AGENT_TEAMS")
    monkeypatch.setenv("EL_AGENT_TEAM_ID", "7")
    assert agent.teams_from_env() == [(7, "xp")]


def test_new_team_plan_makes_no_team_calls(con):
    api = FakeAPI()
    e = agent.plan(api, con, None, NOW, "heat", budget=90.0)
    assert not any("fantasy-teams" in u for u in api.calls)
    assert e["team"] == "new" and e["plan"]["cost"] <= 90.0
    assert e["params"]["lambda"] > 0


def test_expected_rise_follows_the_price_rule():
    assert agent.expected_rise("G", 10.0, 36.0, 1.0) == pytest.approx((36 - 11) / 25)
    assert agent.expected_rise("G", 10.0, 36.0, 0.0) == pytest.approx(-0.1)
    assert agent.expected_rise("HC", 10.0, 14.0, 1.0) == pytest.approx(4 / 40)


def test_variance_shrinks_towards_position():
    stats = {
        1: {"form": 10.0, "played": 10.0, "var": 400.0, "n": 5},
        2: {"form": 10.0, "played": 10.0, "var": 0.0, "n": 5},
    }
    pool = agent.pool_from([listed(1, "G", "A", 8), listed(2, "G", "B", 8), listed(3, "G", "C", 8)], stats)
    v = {p.id: p.var for p in pool}
    assert v[1] == pytest.approx((5 * 400 + 5 * 200) / 10)  # position mean 200
    assert v[2] == pytest.approx((0 + 5 * 200) / 10)
    assert v[3] == pytest.approx(200)  # no history: the position's


def test_shares_at_most_four_players_with_our_other_teams(con):
    """The best squad is the current one plus the market's best; another team of ours holds 8 of
    those, so the plan may keep only 4 of them."""
    other = {1, 2, 3, 4, 5, 6, 7, 8}
    e = agent.plan(FakeAPI(), con, None, NOW, "xp", budget=200.0, others={"value": other})
    assert e["shared"] == {"value": 4}


def test_never_forced_to_trade_away_existing_overlap(con):
    other = {i for i, _ in SQUAD}  # identical squads already
    e = agent.plan(FakeAPI(trades_used=4), con, TEAM, NOW, "value", others={"xp": other})
    assert e["shared_cap"] == {"xp": 11} and e["trades"] == []


def test_shared_caps_come_down_as_fast_as_the_transfers_allow():
    current, planned, later = set(range(1, 12)), set(range(1, 9)), set(range(4, 10))  # 8 and 6 shared
    caps, relaxed = agent.shared_caps(current, 4, {"xp": planned}, {"heat": later})
    assert caps == {"xp": 4, "heat": 6} and relaxed == {"xp": 8, "heat": 6}
    assert agent.shared_caps(current, 2, {"xp": planned}, {})[0] == {"xp": 6}
    assert agent.shared_caps(set(), None, {"xp": planned}, {})[0] == {"xp": 4}  # a new team


def test_a_team_sheds_players_it_shares_with_a_planned_team(con):
    # The other team's plan holds 8 of ours; with 2 transfers left we can only come down to 6.
    e = agent.plan(FakeAPI(trades_used=2), con, TEAM, NOW, "value", others={"xp": set(range(1, 9))})
    assert e["shared_cap"] == {"xp": 6} and e["shared"] == {"xp": 6}
    e = agent.plan(FakeAPI(), con, TEAM, NOW, "value", others={"xp": set(range(1, 9))})
    assert e["shared"] == {"xp": 4}


def test_when_the_market_cannot_bring_the_overlap_down_it_at_least_does_not_grow(con):
    api = FakeAPI()
    api.routes[players_url(MD)] = PLAYERS[:11] + [listed(25, "C", "E", 30)]  # nobody to buy
    e = agent.plan(api, con, TEAM, NOW, "value", others={"xp": {i for i, _ in SQUAD}})
    assert e["shared_cap"] == {"xp": 11} and e["trades"] == [] and "plan" in e


def test_teams_are_planned_xp_then_buy_low_then_heat_each_against_those_before(con, monkeypatch, tmp_path):
    calls = []

    def fake_plan(fetcher, con, team_id, now, obj, budget, others, scores, later):
        calls.append((obj, sorted(others), sorted(later)))
        ids = {"xp": [1, 2, 3], "value": [3, 4, 5], "heat": [5, 6, 1]}[obj]
        players = [{"id": i} for i in ids]
        return {
            "objective": obj,
            "matchday": 18,
            "matchday_id": MD,
            "decision": "x",
            "at": NOW.isoformat(),
            "team": "agent",
            "plan": {"roster_body": {"players": players}},
        }

    api = FakeAPI()
    for t in (1, 2, 3):
        api.routes[agent.roster_url(t, MD)] = api.routes[agent.roster_url(TEAM, MD)]
    monkeypatch.setattr(agent, "plan", fake_plan)
    monkeypatch.setattr(agent, "FantasyFetcher", lambda **kw: api)
    monkeypatch.setattr(agent, "session", lambda token: None)
    monkeypatch.setattr(agent, "data_dir", lambda: tmp_path)
    monkeypatch.setattr(agent, "_report", lambda entry, path, brief=False: None)
    duckdb.connect(str(tmp_path / "warehouse.duckdb")).close()
    monkeypatch.setenv("EL_AGENT_MODE", "dry-run")
    monkeypatch.setenv("EL_FANTASY_TOKEN", "t")
    monkeypatch.setenv("EL_AGENT_TEAMS", "3:heat,1:xp,2:value")
    assert agent.main([]) == 0
    assert calls == [
        ("xp", [], ["heat", "value"]),
        ("value", ["xp"], ["heat"]),
        ("heat", ["value", "xp"], []),
    ]
    written = [json.loads(f.read_text()) for f in sorted((tmp_path / "journal" / "agent").glob("*.json"))]
    shares = {e["objective"]: e["shared_with"] for e in written}
    assert shares["xp"] == {"value": 1, "heat": 1} and shares["heat"] == {"xp": 1, "value": 1}


def test_the_line_up_as_set_is_journalled(con):
    # Court positions 1-6 score in full; the notice compares them with the plan.
    e = agent.plan(FakeAPI(), con, TEAM, NOW)
    assert e["lineup"]["captain"] == "P 2"
    assert e["lineup"]["full"] == sorted(f"P {i}" for i in range(1, 7))
    # Every slot and position, so the notice can show the squad as set part by part.
    assert e["lineup"]["slots"] == {f"P {i}": i for i in range(1, 12)}
    assert e["lineup"]["pos"]["P 9"] == "C" and e["lineup"]["pos"]["P 11"] == "HC"
    assert e["plan"]["detail"]["P 21"] == {"pos": "G", "xp": 30.0, "price": 8.0, "rise": 0.85}


def test_el_out_rules_players_out_for_the_round_it_names(con, monkeypatch):
    # 21 and 22 are the 30-point buys; ruled out (full name, then a surname, any case), they're not.
    monkeypatch.setenv("EL_OUT", " r18: p 21 ,22, Nobody ")
    e = agent.plan(FakeAPI(), con, TEAM, NOW)
    ins = {t["in_id"] for t in e["trades"]}
    assert not ins & {21, 22} and 23 in ins
    assert e["ruled_out"] == {"out": ["P 21", "P 22"], "unknown": ["Nobody"]}


def test_el_out_for_another_round_is_ignored_and_says_so(con, monkeypatch):
    monkeypatch.setenv("EL_OUT", "R17: P 21")
    e = agent.plan(FakeAPI(), con, TEAM, NOW)
    assert 21 in {t["in_id"] for t in e["trades"]}
    assert e["ruled_out"] == {"ignored": "EL_OUT is for R17, this is R18"}
    monkeypatch.setenv("EL_OUT", "P 21")  # no round: not applied
    e = agent.plan(FakeAPI(), con, TEAM, NOW)
    assert 21 in {t["in_id"] for t in e["trades"]} and "not understood" in e["ruled_out"]["ignored"]
    monkeypatch.delenv("EL_OUT")
    assert "ruled_out" not in agent.plan(FakeAPI(), con, TEAM, NOW)


def test_el_out_between_turns_benches_one_of_ours(con, monkeypatch):
    monkeypatch.setenv("EL_OUT", "R18: P 3")  # a starter still to play
    e = agent.plan(BetweenTurns(), con, TEAM, NOW, scores={})
    assert "P 3" in e["plan"]["bench"] and e["ruled_out"] == {"out": ["P 3"]}


class BetweenTurns(FakeAPI):
    """Turn 2 of 2 is next. Ids 1 and 2 (in the six, 2 captain) and 7 (bench) played turn 1 and scored
    2, 30 and 40; everyone else plays turn 2 and projects 10."""

    def __init__(self, scores=((1, 2.0), (2, 30.0), (7, 40.0))):
        super().__init__(status_id=3)
        self.routes[config_url()] |= {"current_round": {"number": 2}}
        self.routes[players_url(MD)] = [
            dict(x, round={"number": 1 if x["id"] in (1, 2, 7) else 2}) for x in PLAYERS
        ]
        for i in (1, 2, 7):
            self.routes[trend_url(i)] = {
                "trend": [{"fantasy_pts": s, "matchday": {"id": MD}} for j, s in scores if j == i]
            }


def test_between_turns_a_poor_early_score_is_benched_and_the_good_captain_kept(con):
    api, scores = BetweenTurns(), {}
    e = agent.plan(api, con, TEAM, NOW, scores=scores)
    assert e["decision"] == "would set the line-up for turn 2" and e["trades"] == []
    assert "P 1" in e["plan"]["bench"]  # scored 2; a turn-2 player projects 10
    assert e["plan"]["captain"] == "P 2"  # 30 is in: better than any 10 still to come
    assert "P 7" in e["plan"]["bench"]  # his 40 came on the bench: too late to promote him
    assert e["scores"] == {"P 1": 2.0, "P 2": 30.0, "P 7": 40.0}
    assert e["gain_xp"] == pytest.approx(4.0)  # 2 -> 1 on the bench, a 10 from half to full: -1 + 5
    # The second team reuses the scores already read.
    agent.plan(api, con, TEAM, NOW, scores=scores)
    assert sum(u == trend_url(1) for u in api.calls) == 1


def test_between_turns_odds_against_the_score_not_the_projection(con):
    con.execute("update fantasy_points set fantasy_pts = 9 where player_id = 8")  # beats 2, not promoted
    e = agent.plan(BetweenTurns(), con, TEAM, NOW)
    odds = {o["player"]: o for o in e["odds"]}
    assert set(odds) == {"P 1", "P 2"}  # P 7 played on the bench: no call to make
    assert odds["P 1"]["benched"] and odds["P 1"]["scored"] == 2.0 and odds["P 1"]["chance"] == 1.0
    assert not odds["P 2"]["benched"] and odds["P 2"]["chance"] == 0.0  # a sure 10 never beats 30
    assert odds["P 2"]["vs"] in {"P 8", "P 9", "P 10"}  # still to play, on the bench
    six = {*e["plan"]["starters"], e["plan"]["sixth"]}
    assert odds["P 1"]["vs"] in six - {"P 3", "P 4", "P 5", "P 6"}  # the one promoted in his place


def test_between_turns_without_scores_played_stay_put_and_the_injured_still_go(con):
    # Projections that would move them if they could: 1 and the captain 2 low, 7 (bench) high.
    con.execute("update fantasy_points set fantasy_pts = 1 where player_id in (1, 2)")
    con.execute("update fantasy_points set fantasy_pts = 50 where player_id = 7")
    api = BetweenTurns(scores=[])
    api.routes[players_url(MD)] = [dict(x, is_injured=x["id"] == 3) for x in api.routes[players_url(MD)]]
    e = agent.plan(api, con, TEAM, NOW)
    pl = e["plan"]
    six = {*pl["starters"], pl["sixth"]}
    assert {"P 1", "P 2"} <= six and pl["captain"] == "P 2" and "P 7" in pl["bench"]
    assert "P 3" in pl["bench"]  # injured, still to play: benched all the same
    assert e["unscored"] == ["P 1", "P 2", "P 7"] and e["odds"] == []
    assert e["decision"] == "would set the line-up for turn 2 (turn 1 scores missing for 3: left in place)"


def test_chance_to_beat_counts_not_playing_as_zero():
    p = Player(id=1, name="x", pos="G", club="A", price=5, xp=5.0, var=100.0)  # form 10 at p_play 0.5
    assert agent.chance_to_beat(p, 0.5, 10.0) == pytest.approx(0.25)
    assert agent.chance_to_beat(p, 0.5, -5.0) == pytest.approx(0.5 * 0.9332 + 0.5, abs=1e-4)
    assert agent.chance_to_beat(p, 0.0, 3.0) == 0.0


def test_model_projection_without_box_scores_falls_back_to_the_baseline_and_says_so(con, monkeypatch):
    monkeypatch.setenv("EL_PROJECTION", "model")
    players = [listed(1, "G", "AAA", 10)]
    pool, name = agent.projected_pool(con, players, NOW)
    assert name.startswith("baseline") and "no box scores" in name
    assert [p.id for p in pool] == [1]


def test_unknown_projection_is_refused(con, monkeypatch):
    monkeypatch.setenv("EL_PROJECTION", "magic")
    with pytest.raises(agent.Refused):
        agent.projected_pool(con, [], NOW)


def test_el_out_matches_accents_case_and_unique_surnames_only():
    people = [
        {"id": 1, "first_name": "Zacharie", "last_name": "Pérrin"},
        {"id": 2, "first_name": "Kenan", "last_name": "Kamenjas"},
        {"id": 3, "first_name": "Ann", "last_name": "Smith"},
        {"id": 4, "first_name": "Bob", "last_name": "Smith"},
    ]
    marked, out = agent.ruled_out(people, 19, "R19: zacharie perrin, KAMENJAS, Smith, Bob Smith")
    assert [p["id"] for p in marked if p.get("is_injured")] == [1, 2, 4]
    assert out == {"out": ["Zacharie Pérrin", "Kenan Kamenjas", "Bob Smith"], "unknown": ["Smith"]}
    assert all("is_injured" not in p for p in people)  # the game's list is left as it was


def test_in_a_window_transfers_count_against_the_squad_it_started_with(con):
    # Started the window with 1-11; bought 24 (injured since), 21, 22, 23 for 1, 2, 5, 6: 4 of 4 used.
    # Swapping 24 back to 1 restores a starting player, so it's free: the plan does it.
    current = [24, 21, 3, 4, 22, 23, 7, 8, 9, 10, 11]
    api = FakeAPI(trades_used=4, roster=current)
    api.routes[agent.roster_url(TEAM, MD - 1)] = {"players": [{"id": i} for i, _ in SQUAD]}
    e = agent.plan(api, con, TEAM, NOW)
    assert e["trades_left"] == 0
    outs, ins = {t["out_id"] for t in e["trades"]}, {t["in_id"] for t in e["trades"]}
    assert 24 in outs and ins <= {i for i, _ in SQUAD}  # back to players it started with
    assert e["window"]["max"] == 4 and e["window"]["changes"] <= 4
    # Without the window's start the game's counter is all we have: nothing can move.
    api = FakeAPI(trades_used=4, roster=current)
    assert agent.plan(api, con, TEAM, NOW)["trades"] == [] and "window" not in agent.plan(api, con, TEAM, NOW)


def test_players_bought_this_window_can_be_swapped_to_cut_the_overlap(con):
    # 0 transfers left by the game's count, but 21 and 22 came in this window: swapping them is free,
    # so the overlap with the planned team (8) must come down by those two.
    current = [21, 2, 3, 4, 22, 6, 7, 8, 9, 10, 11]  # 21 (G) for 1, 22 (F) for 5
    api = FakeAPI(trades_used=4, roster=current)
    api.routes[agent.roster_url(TEAM, MD - 1)] = {"players": [{"id": i} for i, _ in SQUAD]}
    e = agent.plan(api, con, TEAM, NOW, "value", others={"xp": {21, 22, 2, 3, 4, 6, 7, 8}})
    assert e["shared_cap"] == {"xp": 6} and e["shared"]["xp"] <= 6


def test_heat_check_reports_its_odds_and_the_risk_it_chose(con):
    e = agent.plan(FakeAPI(), con, TEAM, NOW, "heat")
    assert e["params"]["target"] == agent.TARGET_SCORE
    for d in (e["plan"], e["keep"]):
        assert 0 < d["odds"] < 1 and d["share"] in RISK_SHARES and d["sd_linked"] > 0
    assert "odds" not in agent.plan(FakeAPI(), con, TEAM, NOW, "xp")["plan"]


def test_last_rounds_rank_comes_from_the_largest_of_the_teams_rankings(con):
    api = FakeAPI()
    api.routes[agent.url(f"/fantasy-teams/{TEAM}/tournaments")] = [
        {"id": 9, "num_fantasy_teams": 100},
        {"id": 7, "num_fantasy_teams": 500},
    ]
    api.routes[agent.url(f"/tournaments/7/fantasy-teams/{TEAM}/position", matchday=MD - 1)] = {
        "position": 50,
        "pts": 150.5,
        "num_fantasy_teams": 500,
    }
    assert agent.plan(api, con, TEAM, NOW)["last_round"] == {"pts": 150.5, "position": 50, "of": 500}
    assert agent.plan(FakeAPI(), con, TEAM, NOW)["last_round"] is None  # not served: no row
