"""The projection model: walk-forward only, recency weights, shrinkage, team ratings and coach points."""

from datetime import UTC, datetime, timedelta

import duckdb
import numpy as np
import pytest

from euroleague_lab import projection as P

T0 = datetime(2024, 10, 1, 18, 0, tzinfo=UTC)


class League:
    """A tiny warehouse: games between teams A and B, with whoever plays in each."""

    def __init__(self):
        self.games, self.lines = [], []

    def game(self, day, home, away, hs, as_, season="E2024", round_=None, lines=(), neutral=False):
        code = len(self.games) + 1
        when = T0 + timedelta(days=day)
        winner = home if hs > as_ else away
        row = (season, code, when, round_ or code, "RS", True, home, away, hs, as_, winner, neutral)
        self.games.append(row)
        for team, player, seconds, pir, starter in lines:
            self.lines.append((season, code, team, player, team == home, starter, seconds, pir))
        return when

    def con(self):
        c = duckdb.connect()
        c.execute(
            "create table game (season varchar, game_code int, utc_date timestamptz, round int,"
            " phase varchar, played boolean, home_code varchar, away_code varchar, home_score int,"
            " away_score int, winner_code varchar, neutral_venue boolean)"
        )
        c.execute(
            "create table player_game (season varchar, game_code int, team_code varchar, player_id varchar,"
            " is_home boolean, is_starter boolean, seconds int, pir int)"
        )
        c.executemany("insert into game values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", self.games)
        if self.lines:
            c.executemany("insert into player_game values (?, ?, ?, ?, ?, ?, ?, ?)", self.lines)
        return c


def at(day):
    return (T0 + timedelta(days=day)).timestamp()


def est(league, t, season=2024, **params):
    h = P.load(league.con())
    return h, P.estimate(h, P.cut(h, t, season), P.Params(**params))


def rate_of(h, e, player):
    return e.rate[h.players.index(player)]


def test_a_game_after_the_cut_off_changes_nothing():
    lg = League()
    for d in range(6):
        lg.game(d, "A", "B", 80, 70, lines=[("A", "x", 1200, 10, True), ("B", "y", 1200, 5, True)])
    _, before = est(lg, at(5.5))
    lg.game(6, "A", "B", 60, 90, lines=[("A", "x", 2400, 60, True), ("B", "y", 2400, -10, True)])
    _, after = est(lg, at(5.5))
    assert np.allclose(before.rate, after.rate) and np.allclose(before.minutes, after.minutes)
    assert np.allclose(before.var, after.var) and np.allclose(before.opponent, after.opponent)


def test_recent_games_weigh_more_and_by_the_half_life():
    # x played 20 minutes in old games and 30 in the last one: with a short half-life the estimate
    # is closer to 30 than with a long one.
    lg = League()
    for d in range(10):
        lg.game(d, "A", "B", 80, 70, lines=[("A", "x", 1200, 10, True)])
    lg.game(10, "A", "B", 80, 70, lines=[("A", "x", 1800, 15, True)])
    h, short = est(lg, at(11), half_life_minutes=1)
    _, long = est(lg, at(11), half_life_minutes=50)
    i = h.players.index("x")
    assert short.minutes[i] > long.minutes[i] > 20


def test_decay_halves_at_the_half_life_and_discounts_each_summer():
    w = P.decay(np.array([0.0, 5.0, 5.0]), np.array([0.0, 0.0, 1.0]), half_life=5, d=0.6)
    assert w == pytest.approx([1.0, 0.5, 0.3])


def test_few_minutes_stay_near_the_league_rate_many_minutes_near_his_own():
    lg = League()
    for d in range(30):
        lines = [("A", "regular", 1800, 18, True), ("B", "avg", 1800, 12, True)]
        if d == 29:
            lines.append(("A", "cameo", 120, 8, False))  # 4 PIR a minute in 2 minutes
        lg.game(d, "A", "B", 80, 70, lines=lines)
    h, e = est(lg, at(30), half_life_rate=1000, shrink_minutes=150)
    league = (30 * 30 + 8) / (1800 + 2)  # PIR per minute over everyone
    assert rate_of(h, e, "cameo") < league + 0.5  # pulled almost all the way back from 4.0
    regular = rate_of(h, e, "regular")
    assert abs(regular - 0.6) < abs(regular - league) / 4  # 900 minutes: close to his own 0.6


def test_ratings_move_towards_the_winner_and_shrink_over_the_summer():
    lg = League()
    for d in range(10):  # A wins by 20, home and away
        lg.game(d, "A", "B", 90, 70) if d % 2 else lg.game(d, "B", "A", 70, 90)
    lg.game(200, "A", "B", 80, 80 - 1, season="E2025")
    h = P.load(lg.con())
    p = P.Params(elo_k=0.1, elo_carry=0.5)
    r = P.Ratings(h, p).until(at(100))
    a, b = h.teams.index("A"), h.teams.index("B")
    assert r.p_win(a, b, 0) > 0.6 > 0.4 > r.p_win(b, a, 0)
    before = r.r[a]
    r.until(at(201))  # the new season's first game: ratings were halved before it (and A barely won)
    assert r.r[a] <= 0.5 * before


def test_coach_points_follow_the_margin_distribution():
    lg = League()
    lg.game(0, "A", "B", 80, 70)
    h = P.load(lg.con())
    r = P.Ratings(h, P.Params(margin_sd=12)).until(at(-1))  # no games seen: equal teams, no home edge yet
    a, b = h.teams.index("A"), h.teams.index("B")
    mean, var = r.coach(a, b, 0)
    # even game: each side of the table equally likely; win buckets average more than loss buckets cost
    assert 0 < mean < 10 and var > 0
    r.r[a] = 40  # a heavy favourite: nearly always a 21+ win
    assert r.coach(a, b, 0)[0] == pytest.approx(25, abs=1)
    assert r.coach(b, a, 0)[0] == pytest.approx(-20, abs=1)


def test_baseline_counts_a_missed_game_as_zero():
    lg = League()
    for d in range(5):
        lines = [("A", "x", 1200, 10, True)] if d != 2 else [("A", "z", 1200, 1, True)]
        lg.game(d, "A", "B", 60, 70, round_=d + 1, lines=lines)  # losses: no win bonus
    lg.game(5, "A", "B", 60, 70, round_=6, lines=[("A", "x", 1200, 10, True)])
    h = P.load(lg.con())
    rd = P.rounds(h, [2024], P.Params())[-1]
    assert P.baseline(h, rd) == pytest.approx([8.0])  # 4 games of 10 and one missed, over 5


def test_win_bonus_is_ten_percent_of_the_absolute_pir():
    assert P.fantasy_points(np.array([20.0, -3.0, 20.0]), np.array([True, True, False])) == pytest.approx(
        [22.0, -2.7, 20.0]
    )


def fantasy_tables(c, mapping):
    c.execute("create table fantasy_team_map (season varchar, fantasy_team varchar, club_code varchar)")
    c.executemany("insert into fantasy_team_map values ('E2024', ?, ?)", [("FA", "A"), ("FB", "B")])
    c.execute("create table fantasy_player_game (player_id int, el_player_id varchar)")
    c.executemany("insert into fantasy_player_game values (?, ?)", mapping)


def listed(pid, pos, team, opp, side, injured=False):
    return {
        "id": pid,
        "first_name": "P",
        "last_name": str(pid),
        "position": {"name": pos},
        "team": {"abbreviation": team, "position": side},
        "opponent": {"abbreviation": opp},
        "quotation": 10.0,
        "is_injured": injured,
        "probability_of_playing": 0 if injured else 1,
    }


def test_live_pool_scores_by_the_model_and_the_games_availability(monkeypatch):
    lg = League()
    for d in range(20):  # A, much the better team, wins by 20 home and away; x plays 30 minutes for 15
        lines = [("A", "x", 1800, 15, True), ("A", "hurt", 1800, 15, True), ("A", "dnp", 0, 0, False)]
        lg.game(d, "A", "B", 90, 70, lines=lines) if d % 2 else lg.game(d, "B", "A", 70, 90, lines=lines)
    c = lg.con()
    fantasy_tables(c, [(1, "x"), (2, "hurt"), (5, "dnp")])
    monkeypatch.setattr("euroleague_lab.fantasy.SEASON", "E2024")
    h = P.load(c)
    players = [
        listed(1, "Guard", "FA", "FB", "home"),
        listed(2, "Guard", "FA", "FB", "home", injured=True),
        listed(3, "Head Coach", "FA", "FB", "home"),
        listed(4, "Head Coach", "FB", "FA", "away"),
        listed(5, "Guard", "FA", "FB", "home"),
    ]
    pool = {p.id: p for p in P.live_pool(c, h, players, T0 + timedelta(days=21))}
    assert pool[1].xp > 13  # about 15 PIR, plus most of the win bonus
    assert pool[2].xp == 0  # same record, but the game lists him injured
    assert pool[3].xp > 10 > 0 > pool[4].xp  # coaches: the favourite's and the underdog's
    assert pool[5].xp < 2  # healthy, but never off the bench in 20 games
    assert pool[1].opp == "FB" and pool[4].opp == "FA"  # Heat Check links players to coaches by game


class Certain:
    def __init__(self, p):
        self.p = p

    def p_win(self, *_):
        return self.p


def test_one_game_adds_the_win_bonus_by_the_chance_of_winning():
    e = P.Estimates(
        np.array([30.0]),
        np.array([0.5]),
        np.array([4.0]),
        np.array([1.0]),
        np.ones(2),
        {1: 1.0, -1: 1.0, 0: 1.0},
    )
    assert P.one_game(e, Certain(1.0), 0, 0, 1, 1)[0] == pytest.approx(16.5)
    assert P.one_game(e, Certain(0.0), 0, 0, 1, 1)[0] == pytest.approx(15.0)


def test_live_pool_reads_home_and_away_from_the_list(monkeypatch):
    lg = League()
    for d in range(20):  # everyone does better at home
        lg.game(
            d,
            "A",
            "B",
            80,
            80 - 1 + 2 * (d % 2),
            lines=[("A", "x", 1800, 20, True), ("B", "y", 1800, 20, True)],
        )
        lg.game(
            d + 0.5,
            "B",
            "A",
            80,
            80 - 1 + 2 * (d % 2),
            lines=[("A", "x", 1800, 10, True), ("B", "y", 1800, 20, True)],
        )
    c = lg.con()
    fantasy_tables(c, [(1, "x")])
    monkeypatch.setattr("euroleague_lab.fantasy.SEASON", "E2024")
    h = P.load(c)
    when = T0 + timedelta(days=21)
    home = P.live_pool(c, h, [listed(1, "Guard", "FA", "FB", "home")], when)[0].xp
    away = P.live_pool(c, h, [listed(1, "Guard", "FA", "FB", "away")], when)[0].xp
    assert home > away * 1.3
