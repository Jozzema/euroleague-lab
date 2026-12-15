"""Warehouse build over a small synthetic archive shaped like the live API (docs/data-sources.md): the
tables it produces, each check firing on the inconsistency it guards, and a failed build leaving the
previous warehouse in place."""

import json
import shutil
from pathlib import Path

import duckdb
import pytest

from euroleague_lab.archive import Archive
from euroleague_lab.build import SQL_DIR, build

S = "E2015"


def player(pid, team, name, minutes, pts=0, fg2=(0, 0), fg3=(0, 0), ft=(0, 0), reb=0, ast=0, valuation=None):
    row = {
        "Player_ID": f"{pid:<10}",
        "IsStarter": 1,
        "IsPlaying": 0,
        "Team": f"{team:<10}",
        "Dorsal": "1",
        "Player": name,
        "Minutes": minutes,
        "Points": pts,
        "FieldGoalsMade2": fg2[0],
        "FieldGoalsAttempted2": fg2[1],
        "FieldGoalsMade3": fg3[0],
        "FieldGoalsAttempted3": fg3[1],
        "FreeThrowsMade": ft[0],
        "FreeThrowsAttempted": ft[1],
        "OffensiveRebounds": 0,
        "DefensiveRebounds": reb,
        "TotalRebounds": reb,
        "Assistances": ast,
        "Steals": 0,
        "Turnovers": 0,
        "BlocksFavour": 0,
        "BlocksAgainst": 0,
        "FoulsCommited": 0,
        "FoulsReceived": 0,
        "Plusminus": 0,
    }
    misses = (fg2[1] - fg2[0]) + (fg3[1] - fg3[0]) + (ft[1] - ft[0])
    row["Valuation"] = pts + reb + ast - misses if valuation is None else valuation
    return row


def boxscore(home, away):
    return {
        "Live": False,
        "Stats": [
            {"Team": "HOME TEAM", "Coach": "COACH, H", "PlayersStats": home},
            {"Team": "AWAY TEAM", "Coach": "COACH, A", "PlayersStats": away},
        ],
    }


def game_entry(code, home_score, away_score, played=True):
    club = lambda c: {"code": c, "name": f"{c} name"}  # noqa: E731
    return {
        "gameCode": code,
        "round": 1,
        "phaseType": {"code": "RS"},
        "played": played,
        "utcDate": "2015-10-15T18:00:00Z",
        "isNeutralVenue": False,
        "local": {"club": club("HOM"), "score": home_score},
        "road": {"club": club("AWY"), "score": away_score},
        "winner": {"code": "XXX"},
    }  # wrong on purpose, like the real API


def event(no, team, pid, ptype, a=None, b=None):
    return {
        "TYPE": 1,
        "NUMBEROFPLAY": no,
        "CODETEAM": f"{team:<10}",
        "PLAYER_ID": f"{pid:<10}",
        "PLAYTYPE": ptype,
        "PLAYER": "X",
        "TEAM": "T",
        "DORSAL": "1",
        "MINUTE": 1,
        "MARKERTIME": "09:00",
        "POINTS_A": a,
        "POINTS_B": b,
        "COMMENT": "",
        "PLAYINFO": ptype,
    }


def pbp(extra_time):
    q = [event(1, "HOM", "P1", "2FGM", 2, 0)]
    return {
        "TeamA": "HOME",
        "TeamB": "AWAY",
        "FirstQuarter": q,
        "SecondQuarter": [],
        "ThirdQuarter": [],
        "ForthQuarter": [],
        "ExtraTime": extra_time,
    }


def shot(pid, team, action, points):
    return {
        "NUM_ANOT": 1,
        "TEAM": f"{team:<10}",
        "ID_PLAYER": f"{pid:<10}",
        "PLAYER": "X",
        "ID_ACTION": action,
        "ACTION": action,
        "POINTS": points,
        "COORD_X": -100,
        "COORD_Y": 300,
        "ZONE": "C",
        "FASTBREAK": "0",
        "SECOND_CHANCE": "1",
        "POINTS_OFF_TURNOVER": "0",
        "MINUTE": 1,
        "CONSOLE": "09:00",
        "POINTS_A": 2,
        "POINTS_B": 0,
        "UTC": None,
    }


def put(a: Archive, kind, game, obj):
    a.write(kind, S, game, json.dumps(obj).encode())


def make_archive(root: Path, **overrides) -> Archive:
    """Two played games and one unplayed. Game 1 (home 7 - away 3): home P1 scores a 2 and a 3 plus 2 FT
    with 5 rebounds; home P2 doesn't play; away P3 a 3. Game 2 (2 - 4)."""
    a = Archive(root)
    put(a, "games", None, {"data": [game_entry(1, 7, 3), game_entry(2, 2, 4), game_entry(3, 0, 0, False)]})
    box1 = boxscore(
        [
            player("P1", "HOM", "ONE, P", "30:15", pts=7, fg2=(1, 2), fg3=(1, 1), ft=(2, 3), reb=5),
            player("P2", "HOM", "TWO, P", "DNP"),
        ],
        [player("P3", "AWY", "THREE, P", "10:00", pts=3, fg3=(1, 4), ast=1)],
    )
    box2 = boxscore(
        [player("P1", "HOM", "ONE, P", "20:00", pts=2, fg2=(1, 1))],
        [player("P3", "AWY", "THREE, P", "20:00", pts=4, fg2=(2, 2))],
    )
    put(a, "boxscore", 1, overrides.get("box1", box1))
    if overrides.get("box2", True):
        put(a, "boxscore", 2, box2)
    put(a, "pbp", 1, pbp(extra_time=[event(99, "AWY", "P3", "3FGM", 7, 3)]))
    put(a, "pbp", 2, pbp(extra_time=[]))  # empty overtime list alongside a full one
    put(
        a,
        "shots",
        1,
        {
            "Rows": overrides.get(
                "shots1",
                [
                    shot("P1", "HOM", "2FGM", 2),
                    shot("P1", "HOM", "2FGA", 0),
                    shot("P1", "HOM", "3FGM", 3),
                    shot("P1", "HOM", "FTM", 1),
                    shot("P3", "AWY", "3FGM", 3),
                    shot("P3", "AWY", "3FGA", 0),
                ],
            )
        },
    )
    return a


def q(root, sql):
    con = duckdb.connect(str(root / "warehouse.duckdb"), read_only=True)
    try:
        return con.sql(sql).fetchall()
    finally:
        con.close()


def test_clean_archive_builds_every_table_with_all_checks_empty(tmp_path):
    make_archive(tmp_path)
    checks = build(tmp_path)
    assert checks == {
        "check_box_score_vs_game": 0,
        "check_pir_mismatch": 0,
        "check_played_without_box_score": 0,
        "check_shots_vs_box_score": 0,
    }

    assert q(tmp_path, "select game_code, played, winner_code from game order by 1") == [
        (1, True, "HOM"),
        (2, True, "AWY"),
        (3, False, None),
    ]  # winner from scores, not the API field
    rows = q(
        tmp_path,
        "select game_code, player_id, team_code, is_home, seconds, pir, pir_rebuilt "
        "from player_game order by game_code, player_id",
    )
    assert rows[:3] == [
        (1, "P1", "HOM", True, 1815, 10, 10),
        (1, "P2", "HOM", True, 0, 0, 0),
        (1, "P3", "AWY", False, 600, 1, 1),
    ]
    assert q(
        tmp_path, "select game_code, period, play_no, team_code, player_id from pbp_event where period = 5"
    ) == [(1, 5, 99, "AWY", "P3")]
    assert q(tmp_path, "select count(*), sum(points), bool_and(second_chance) from shot") == [(6, 9, True)]


def test_pir_mismatch_is_reported(tmp_path):
    bad = boxscore(
        [player("P1", "HOM", "ONE, P", "30:00", pts=7, fg2=(2, 2), fg3=(1, 1), valuation=99)],
        [player("P3", "AWY", "THREE, P", "10:00", pts=3, fg3=(1, 1))],
    )
    make_archive(tmp_path, box1=bad)
    checks = build(tmp_path)
    assert checks["check_pir_mismatch"] == 1
    assert q(tmp_path, "select player_name, pir, pir_rebuilt from check_pir_mismatch") == [("ONE, P", 99, 7)]


@pytest.mark.parametrize("home_pts, away_pts", [(5, 3), (7, 2)])  # game 1 ended 7-3: each side short in turn
def test_box_score_points_not_matching_the_game_score_are_reported(tmp_path, home_pts, away_pts):
    short = boxscore(
        [player("P1", "HOM", "ONE, P", "30:00", pts=home_pts)],
        [player("P3", "AWY", "THREE, P", "10:00", pts=away_pts)],
    )
    make_archive(tmp_path, box1=short)
    assert build(tmp_path)["check_box_score_vs_game"] == 1


def test_played_game_without_box_score_is_reported(tmp_path):
    make_archive(tmp_path, box2=False)
    checks = build(tmp_path)
    assert checks["check_played_without_box_score"] == 1
    assert q(tmp_path, "select game_code from check_played_without_box_score") == [(2,)]


def test_shot_points_not_matching_the_box_score_are_reported(tmp_path):
    make_archive(
        tmp_path, shots1=[shot("P1", "HOM", "2FGM", 2), shot("P3", "AWY", "3FGM", 3)]
    )  # P1's 3 missing
    checks = build(tmp_path)
    assert checks["check_shots_vs_box_score"] == 1
    assert q(tmp_path, "select player_id, fg_pts, shot_pts from check_shots_vs_box_score") == [("P1", 5, 2)]


def test_failed_build_keeps_the_previous_warehouse(tmp_path):
    make_archive(tmp_path)
    build(tmp_path)
    before = (tmp_path / "warehouse.duckdb").read_bytes()

    broken = tmp_path / "sql"
    broken.mkdir()
    for f in SQL_DIR.glob("*.sql"):
        (broken / f.name).write_text(f.read_text())
    (broken / "050_broken.sql").write_text("select * from no_such_table;")
    with pytest.raises(duckdb.CatalogException):
        build(tmp_path, sql_dir=broken)
    assert (tmp_path / "warehouse.duckdb").read_bytes() == before
    assert not (tmp_path / "warehouse.duckdb.building").exists()


def sql_dir_with_issues(tmp_path: Path, *issues) -> Path:
    """A copy of the real SQL with source_issue holding only the given (season, game, check) rows."""
    d = tmp_path / "sql"
    d.mkdir()
    for f in SQL_DIR.glob("*.sql"):
        (d / f.name).write_text(f.read_text())
    values = ", ".join(f"('{s}', {g}, '{c}', 'test')" for s, g, c in issues)
    (d / "005_source_issue.sql").write_text(
        "create or replace table source_issue (season varchar, game_code integer, check_name varchar, "
        f"note varchar);\ninsert into source_issue values {values};"
    )
    return d


def test_known_source_issue_skips_only_its_check_and_game(tmp_path):
    short = boxscore(  # game 1 ended 7-3; the box score says 5-3
        [player("P1", "HOM", "ONE, P", "30:00", pts=5, fg2=(1, 1), fg3=(1, 1))],
        [player("P3", "AWY", "THREE, P", "10:00", pts=3, fg3=(1, 1))],
    )
    make_archive(tmp_path, box1=short, box2=False)

    listed = sql_dir_with_issues(
        tmp_path,
        (S, 1, "check_box_score_vs_game"),
        (S, 2, "check_pir_mismatch"),  # right game, other check
        (S, 99, "check_played_without_box_score"),  # right check, other game
        ("E1999", 2, "check_played_without_box_score"),  # right check and game code, other season
    )
    checks = build(tmp_path, sql_dir=listed)
    assert checks["check_box_score_vs_game"] == 0  # listed for this check and game
    assert checks["check_played_without_box_score"] == 1  # nothing listed matches game 2 and this check


def test_older_shot_codes_count_as_field_goals(tmp_path):
    """In E2008-E2014 made shots near the rim are DUNK / LAYUPMD and misses LAYUPATT, not 2FGM / 2FGA."""
    make_archive(
        tmp_path,
        shots1=[
            shot("P1", "HOM", "DUNK", 2),
            shot("P1", "HOM", "LAYUPATT", 0),
            shot("P1", "HOM", "3FGM", 3),
            shot("P1", "HOM", "FTM", 1),
            shot("P3", "AWY", "3FGM", 3),
        ],
    )
    assert build(tmp_path)["check_shots_vs_box_score"] == 0
    assert q(
        tmp_path, "select action, is_fg, made, is_three from shot where player_id = 'P1' order by action"
    ) == [
        ("3FGM", True, True, True),
        ("DUNK", True, True, False),
        ("FTM", False, True, False),
        ("LAYUPATT", True, False, False),
    ]


# --- Fantasy tables (sql/duckdb/010_fantasy.sql) -------------------------------------------------------

F = "E2026"  # fantasy_team_map holds this season's codes: RMB -> MAD, BAR -> BAR


def fantasy_player(pid, first, last, team, jersey, position="Guard", home=True):
    opp = "BAR" if team == "RMB" else "RMB"
    return {
        "id": pid,
        "first_name": first,
        "last_name": last,
        "quotation": 10.0,
        "jersey": jersey,
        "popularity": 0.1,
        "position": {"id": 1, "name": position},
        "team": {"id": 1, "name": team, "abbreviation": team, "position": "home" if home else "away"},
        "opponent": {"id": 2, "name": opp, "abbreviation": opp},
        "round": {"id": 1, "number": 1},
        "is_injured": False,
        "probability_of_playing": 1,
    }


def make_fantasy(root: Path, pts=None, fantasy_score=(17, 7)) -> Archive:
    """E2015 data from make_archive, plus 2026-27 round 1: Real Madrid 17 - 7 Barcelona, with box-score
    names written the EuroLeague way and fantasy names the game's way."""
    a = make_archive(root)
    home_club = {"code": "MAD", "name": "Real Madrid"}
    away_club = {"code": "BAR", "name": "FC Barcelona"}
    entry = game_entry(1, 17, 7) | {
        "local": {"club": home_club, "score": 17},
        "road": {"club": away_club, "score": 7},
    }
    a.write("games", F, None, json.dumps({"data": [entry]}).encode())
    box = boxscore(
        [
            player("P10", "MAD", "TAVARES, WALTER", "25:00", pts=10, fg2=(5, 5)) | {"Dorsal": "22"},
            player("P11", "MAD", "BACOT JR., ARMANDO", "20:00", pts=5, fg2=(2, 2), ft=(1, 1))
            | {"Dorsal": "3"},
            player("P12", "MAD", "OTHER, GUY", "10:00", pts=2, fg2=(1, 1)) | {"Dorsal": "7"},
            player("P13", "MAD", "UNLISTED, NEW", "DNP") | {"Dorsal": "99"},  # not in the fantasy game
        ],
        [
            player("P20", "BAR", "HORTON TUCKER, TALEN", "30:00", fg2=(0, 3)) | {"Dorsal": "11"},
            player("P21", "BAR", "NUNEZ, JUAN", "30:00", pts=7, fg2=(2, 2), fg3=(1, 1)) | {"Dorsal": "5"},
        ],
    )
    a.write("boxscore", F, 1, json.dumps(box).encode())

    players = [
        fantasy_player(1, "Walter", "Tavares", "RMB", "99"),  # the game has an outdated number
        fantasy_player(2, "Talen", "Horton-Tucker", "BAR", "11", home=False),
        fantasy_player(3, "Armando", "Bacot", "RMB", "3"),
        fantasy_player(4, "Ghost", "Player", "RMB", "7"),  # didn't play; his number is Other's in the box
        fantasy_player(5, "Guy", "Other", "RMB", "9"),
        fantasy_player(6, "Juan", "Nunez", "BAR", "5", home=False),
        fantasy_player(7, "Coach", "Home", "RMB", None, position="Head Coach"),
        fantasy_player(8, "Coach", "Away", "BAR", None, position="Head Coach", home=False),
    ]
    a.write("fantasy_players", F, "101", json.dumps({"data": players}).encode())
    a.write("fantasy_players", F, "101_20261212T093005Z", json.dumps({"data": players[:2]}).encode())
    pts = {1: 11.0, 2: -3.0, 3: 5.5, 4: 0.0, 5: 2.2, 6: 7.0, 7: 10.0, 8: -5.0} | (pts or {})
    for pid, p in pts.items():
        trend = {"data": {"trend": [{"fantasy_pts": p, "matchday": {"id": 101, "number": 1}}]}}
        a.write("fantasy_trend", F, f"{pid}_md1", json.dumps(trend).encode())
    hs, as_ = fantasy_score
    match = {
        "id": 900,
        "status": "played",
        "ot": False,
        "started_at": "2026-10-01T18:00:00.000000Z",
        "home_team": {"abbreviation": "RMB", "score": hs},
        "away_team": {"abbreviation": "BAR", "score": as_},
    }
    schedule = {"data": {"id": 101, "number": 1, "rounds": [{"id": 1, "number": 1, "matches": [match]}]}}
    a.write("fantasy_schedule", F, "101", json.dumps(schedule).encode())
    return a


def test_fantasy_points_line_up_with_box_scores_and_rebuild(tmp_path):
    make_fantasy(tmp_path)
    checks = build(tmp_path)
    assert all(n == 0 for n in checks.values()), checks

    rows = q(
        tmp_path,
        "select player_id, el_player_id, match_by, pir, fantasy_pts, won, margin "
        "from fantasy_player_game order by player_id",
    )
    assert rows == [
        (1, "P10", "name", 10, 11.0, True, 10),
        (2, "P20", "name", -3, -3.0, False, -10),  # Horton-Tucker = HORTON TUCKER
        (3, "P11", "name", 5, 5.5, True, 10),  # Bacot = BACOT JR.
        (4, None, None, None, 0.0, True, 10),  # number 7 belongs to Other, matched by name
        (5, "P12", "name", 2, 2.2, True, 10),
        (6, "P21", "name", 7, 7.0, False, -10),
        (7, None, None, None, 10.0, True, 10),
        (8, None, None, None, -5.0, False, -10),
    ]
    assert q(tmp_path, "select fantasy_player_pts(-3, true), fantasy_player_pts(10, true)") == [(-2.7, 11.0)]
    edges = "[-21, -20, -11, -10, -1, 1, 10, 11, 20, 21]"
    assert q(tmp_path, f"select list(fantasy_coach_pts(m) order by m) from unnest({edges}) t(m)") == [
        ([-20, -10, -10, -5, -5, 10, 10, 20, 20, 25],)
    ]
    # the snapshot file goes to fantasy_snapshot, not into the per-matchday history
    assert q(tmp_path, "select count(*), min(taken_at)::varchar from fantasy_snapshot") == [
        (2, "2026-12-12 09:30:05")
    ]
    assert q(tmp_path, "select count(*) from fantasy_player_matchday") == [(8,)]


def test_coach_points_off_the_margin_scale_are_reported(tmp_path):
    make_fantasy(tmp_path, pts={7: 20.0})  # won by 10: should be 10
    assert build(tmp_path)["check_fantasy_coach_pts"] == 1


@pytest.mark.parametrize("pts, flagged", [(12.1, 0), (13.2, 0), (12.0, 1), (16.5, 1)])
def test_player_points_check_tolerates_small_drift_only(tmp_path, pts, flagged):
    # PIR 10 after a win: 12.1 / 13.2 are PIR 11 / 12 with the bonus (box-score drift); 12.0 or 16.5 no
    # PIR within 2 explains under the rule
    make_fantasy(tmp_path, pts={1: pts})
    checks = build(tmp_path)
    assert checks["check_fantasy_player_pts"] == flagged
    assert q(tmp_path, "select n_off from fantasy_pts_drift") == [(1,)]


def test_fantasy_match_without_a_matching_game_is_reported(tmp_path):
    make_fantasy(tmp_path, fantasy_score=(17, 9))
    assert build(tmp_path)["check_fantasy_match_vs_game"] == 1


def test_fantasy_only_archive_builds_the_fantasy_tables(tmp_path):
    """A cloud runner holds only the fantasy files: the EuroLeague tables, the join and their checks
    are skipped, and the fantasy tables still build."""
    make_fantasy(tmp_path)
    for kind in ("games", "boxscore", "pbp", "shots", "game"):
        shutil.rmtree(tmp_path / "raw" / kind, ignore_errors=True)
    checks = build(tmp_path)
    assert not any(c.startswith("check_fantasy") or c == "check_pir_mismatch" for c in checks)
    tables = {r[0] for r in q(tmp_path, "select table_name from duckdb_tables()")}
    assert {"fantasy_points", "fantasy_player_matchday"} <= tables
    assert "player_game" not in tables
    assert q(tmp_path, "select count(*) from fantasy_points")[0][0] > 0
