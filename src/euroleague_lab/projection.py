"""Projection model: expected fantasy points and their spread per player and game (technical note, 3.2).

    E[f] = P(plays) x E[minutes | plays] x PIR per minute x opponent x home, x (1 + 0.1 P(win))

Each part keeps its own memory. A game's weight is 0.5 ** (age / half-life) x d ** (season boundaries
crossed), with age counted in the player's team's games since that game, so the "prior" is simply older
data with less weight. A player with few weighted minutes is pulled towards the league's rate. Team
strength is a margin rating (Elo-like): it gives P(win) for the win bonus and the whole margin
distribution for head coaches, whose points depend on the result only.

Walk-forward only: an estimate as of time T uses games strictly before T.

    python -m euroleague_lab.projection backtest            # default parameters, report to stdout
    python -m euroleague_lab.projection sensitivity         # the parameter search (slow)
"""

import argparse
import math
from dataclasses import dataclass, field, replace
from itertools import product

import duckdb
import numpy as np
from scipy.stats import norm, spearmanr

VERSION = "v1"  # recorded in each journal entry that uses the model
WIN_BONUS = 0.1  # share of |PIR| added when the team wins (game-rules.md)
# margin interval and coach points (game-rules.md)
COACH_BUCKETS = (
    (-math.inf, -20.5, -20),
    (-20.5, -10.5, -10),
    (-10.5, 0, -5),
    (0, 10.5, 10),
    (10.5, 20.5, 20),
    (20.5, math.inf, 25),
)
HISTORY_SEASONS = 4  # seasons of history kept for an estimate; older games weigh almost nothing


@dataclass(frozen=True)
class Params:
    # Tuned on 2023-24 to 2025-26 (sensitivity analysis, technical note 3.2): the middle of each plateau.
    half_life_minutes: float = 6.0  # in team games
    half_life_rate: float = 80.0  # PIR per minute
    season_discount: float = 0.3  # extra weight factor per season boundary crossed
    shrink_minutes: float = 50.0  # pseudo-minutes of the league's rate mixed into a player's rate
    shrink_var: float = 5.0  # pseudo-games of the league's spread mixed into a player's
    half_life_opponent: float = 40.0
    shrink_opponent: float = 10.0  # pseudo-games
    elo_k: float = 0.06  # share of a game's margin surprise moved into the ratings
    elo_carry: float = 0.6  # share of a rating kept over the summer
    margin_sd: float = 11.5  # spread of the final margin around the expected one (observed)


# ---------------------------------------------------------------- data


@dataclass
class History:
    """Every played player-game and team-game, as arrays sorted by time. Built once per backtest."""

    # player-games
    t: np.ndarray  # game time, epoch seconds
    season: np.ndarray  # 2026 for E2026
    team: np.ndarray  # team index
    team_game: np.ndarray  # index of this game among the team's games (all seasons)
    player: np.ndarray  # player index
    opp: np.ndarray  # opponent team index
    round: np.ndarray
    regular: np.ndarray  # regular-season game
    home: np.ndarray  # +1 home, -1 away, 0 neutral
    played: np.ndarray  # seconds > 0
    minutes: np.ndarray
    pir: np.ndarray
    won: np.ndarray
    # team-games
    tg_t: np.ndarray
    tg_season: np.ndarray
    tg_team: np.ndarray
    tg_index: np.ndarray
    tg_allowed: np.ndarray  # opponents' total PIR in that game
    # games, for the ratings
    g_t: np.ndarray
    g_season: np.ndarray
    g_home: np.ndarray
    g_away: np.ndarray
    g_margin: np.ndarray  # home minus away
    g_neutral: np.ndarray
    players: list[str] = field(default_factory=list)
    teams: list[str] = field(default_factory=list)

    def team_games_before(self, t: float) -> np.ndarray:
        """Per team: how many of its games started before t."""
        m = self.tg_t < t
        return np.bincount(self.tg_team[m], minlength=len(self.teams))


def load(con) -> History:
    rows = con.execute(
        """
        select epoch(g.utc_date), cast(substr(pg.season, 2) as int), pg.team_code, pg.player_id,
               case when g.neutral_venue then 0 when pg.is_home then 1 else -1 end,
               coalesce(pg.seconds, 0), coalesce(pg.pir, 0), g.winner_code = pg.team_code,
               pg.season, pg.game_code,
               case when pg.team_code = g.home_code then g.away_code else g.home_code end, g.round, g.phase
        from player_game pg join game g using (season, game_code)
        where g.played
        order by 1, pg.game_code
        """
    ).fetchall()
    games = con.execute(
        """
        select epoch(utc_date), cast(substr(season, 2) as int), season, game_code, home_code, away_code,
               home_score - away_score, neutral_venue
        from game where played order by 1, game_code
        """
    ).fetchall()
    teams = sorted({g[4] for g in games} | {g[5] for g in games} | {r[2] for r in rows})
    ti = {c: i for i, c in enumerate(teams)}
    # team-games in time order, with each team's running index
    tg, count = [], [0] * len(teams)
    tg_key = {}
    for t, s, season, code, h, a, _, _ in games:
        for team in (h, a):
            tg_key[(season, code, team)] = count[ti[team]]
            tg.append((t, s, ti[team], count[ti[team]], season, code, team))
            count[ti[team]] += 1
    allowed = {}
    for r in rows:
        allowed[(r[8], r[9], r[2])] = allowed.get((r[8], r[9], r[2]), 0) + r[6]
    opp = {(g[2], g[3], g[4]): g[5] for g in games} | {(g[2], g[3], g[5]): g[4] for g in games}
    players = sorted({r[3] for r in rows})
    pi = {p: i for i, p in enumerate(players)}
    a = np.array
    return History(
        t=a([r[0] for r in rows], float),
        season=a([r[1] for r in rows]),
        team=a([ti[r[2]] for r in rows]),
        team_game=a([tg_key[(r[8], r[9], r[2])] for r in rows]),
        player=a([pi[r[3]] for r in rows]),
        opp=a([ti[r[10]] for r in rows]),
        round=a([r[11] for r in rows]),
        regular=a([r[12] == "RS" for r in rows]),
        home=a([r[4] for r in rows]),
        played=a([r[5] > 0 for r in rows]),
        minutes=a([r[5] / 60 for r in rows], float),
        pir=a([r[6] for r in rows], float),
        won=a([bool(r[7]) for r in rows]),
        tg_t=a([x[0] for x in tg], float),
        tg_season=a([x[1] for x in tg]),
        tg_team=a([x[2] for x in tg]),
        tg_index=a([x[3] for x in tg]),
        tg_allowed=a([allowed.get((x[4], x[5], opp[(x[4], x[5], x[6])]), 0.0) for x in tg], float),
        g_t=a([g[0] for g in games], float),
        g_season=a([g[1] for g in games]),
        g_home=a([ti[g[4]] for g in games]),
        g_away=a([ti[g[5]] for g in games]),
        g_margin=a([g[6] for g in games], float),
        g_neutral=a([bool(g[7]) for g in games]),
        players=players,
        teams=teams,
    )


# ---------------------------------------------------------------- weights and estimates


def decay(age: np.ndarray, seasons_back: np.ndarray, half_life: float, d: float) -> np.ndarray:
    """Weight of a game `age` team games ago and `seasons_back` season boundaries ago."""
    return 0.5 ** (age / half_life) * d**seasons_back


@dataclass
class Cut:
    """The history as seen at time t (games strictly before it), with each game's age."""

    t: float
    season: int
    idx: np.ndarray  # player-game rows used
    age: np.ndarray
    seasons_back: np.ndarray
    tg_idx: np.ndarray
    tg_age: np.ndarray
    tg_seasons_back: np.ndarray


def cut(h: History, t: float, season: int) -> Cut:
    before = h.team_games_before(t)
    idx = np.flatnonzero((h.t < t) & (h.season > season - HISTORY_SEASONS))
    tg_idx = np.flatnonzero((h.tg_t < t) & (h.tg_season > season - HISTORY_SEASONS))
    return Cut(
        t=t,
        season=season,
        idx=idx,
        age=(before[h.team[idx]] - 1 - h.team_game[idx]).astype(float),
        seasons_back=(season - h.season[idx]).astype(float),
        tg_idx=tg_idx,
        tg_age=(before[h.tg_team[tg_idx]] - 1 - h.tg_index[tg_idx]).astype(float),
        tg_seasons_back=(season - h.tg_season[tg_idx]).astype(float),
    )


@dataclass
class Estimates:
    """Per player (index into History.players): minutes when he plays, PIR per minute, spread of his
    game PIR, and the weighted games behind them. Per team: opponent factor (PIR it allows, relative)."""

    minutes: np.ndarray
    rate: np.ndarray
    var: np.ndarray
    games: np.ndarray
    opponent: np.ndarray
    home: dict[int, float]
    plays: np.ndarray | None = None  # share of games he plays when in the box score (not a DNP)


def estimate(h: History, c: Cut, p: Params) -> Estimates:
    n = len(h.players)
    i = c.idx
    pl, played = h.player[i], h.played[i]
    mins, pir = h.minutes[i], h.pir[i]

    w_all = decay(c.age, c.seasons_back, p.half_life_minutes, p.season_discount)
    w_m = w_all * played
    league_plays = played.mean() if len(played) else 0.85
    plays = (np.bincount(pl, w_m, n) + league_plays) / (np.bincount(pl, w_all, n) + 1.0)
    w_r = decay(c.age, c.seasons_back, p.half_life_rate, p.season_discount) * played

    sw_m = np.bincount(pl, w_m, n)
    league_minutes = mins[played].mean() if played.any() else 20.0
    minutes = (np.bincount(pl, w_m * mins, n) + 1.0 * league_minutes) / (sw_m + 1.0)

    league_rate = pir[played].sum() / max(mins[played].sum(), 1.0)
    wm_r = np.bincount(pl, w_r * mins, n)
    rate = (np.bincount(pl, w_r * pir, n) + p.shrink_minutes * league_rate) / (wm_r + p.shrink_minutes)

    # spread of game PIR around his expected PIR (expected minutes, so the minutes' own swings count),
    # shrunk to the league's
    sw_r = np.bincount(pl, w_r, n)
    resid = pir - rate[pl] * minutes[pl]
    league_var = float(np.var(resid[played])) if played.any() else 60.0
    var = (np.bincount(pl, w_r * resid**2, n) + p.shrink_var * league_var) / (sw_r + p.shrink_var)

    # home: league PIR per minute at home and away, relative to all
    home = {0: 1.0}
    for side in (1, -1):
        m = played & (h.home[i] == side)
        home[side] = (pir[m].sum() / max(mins[m].sum(), 1.0)) / league_rate if m.any() else 1.0

    # opponents: PIR a team allows per game, relative to the league, shrunk
    k = c.tg_idx
    w_o = decay(c.tg_age, c.tg_seasons_back, p.half_life_opponent, p.season_discount)
    nt = len(h.teams)
    league_allowed = h.tg_allowed[k].mean() if len(k) else 1.0
    allowed = (np.bincount(h.tg_team[k], w_o * h.tg_allowed[k], nt) + p.shrink_opponent * league_allowed) / (
        np.bincount(h.tg_team[k], w_o, nt) + p.shrink_opponent
    )
    return Estimates(minutes, rate, var, sw_r, allowed / league_allowed, home, plays)


# ---------------------------------------------------------------- team ratings


class Ratings:
    """Margin ratings: expected margin = r_home - r_away + home edge. After each game every rating moves
    by elo_k x the surprise; each summer ratings shrink towards 0 by elo_carry. Fed in time order."""

    def __init__(self, h: History, p: Params):
        self.h, self.p = h, p
        self.r = np.zeros(len(h.teams))
        self.season = None
        self.next = 0
        self.home_edge, self.home_n = 0.0, 0

    def edge(self) -> float:
        return self.home_edge / self.home_n if self.home_n else 3.0

    def until(self, t: float):
        h, p = self.h, self.p
        while self.next < len(h.g_t) and h.g_t[self.next] < t:
            g = self.next
            if self.season is not None and h.g_season[g] != self.season:
                self.r *= p.elo_carry
            self.season = h.g_season[g]
            a, b = h.g_home[g], h.g_away[g]
            edge = 0.0 if h.g_neutral[g] else self.edge()
            surprise = h.g_margin[g] - (self.r[a] - self.r[b] + edge)
            self.r[a] += p.elo_k * surprise
            self.r[b] -= p.elo_k * surprise
            if not h.g_neutral[g]:
                self.home_edge += h.g_margin[g]
                self.home_n += 1
            self.next += 1
        return self

    def expected_margin(self, team: int, opp: int, home: int) -> float:
        return self.r[team] - self.r[opp] + home * self.edge()

    def p_win(self, team: int, opp: int, home: int) -> float:
        return float(norm.cdf(self.expected_margin(team, opp, home) / self.p.margin_sd))

    def coach(self, team: int, opp: int, home: int) -> tuple[float, float]:
        """Expected coach points and their variance, from the margin distribution."""
        mu, sd = self.expected_margin(team, opp, home), self.p.margin_sd
        probs = [norm.cdf((hi - mu) / sd) - norm.cdf((lo - mu) / sd) for lo, hi, _ in COACH_BUCKETS]
        pts = [b[2] for b in COACH_BUCKETS]
        mean = sum(q * x for q, x in zip(probs, pts, strict=True))
        return mean, sum(q * (x - mean) ** 2 for q, x in zip(probs, pts, strict=True))


def one_game(
    e: Estimates, ratings: Ratings, player: int, team: int, opp: int, home: int
) -> tuple[float, float]:
    """Expected fantasy points and variance for one game, given that he plays."""
    pir = e.minutes[player] * e.rate[player] * e.opponent[opp] * e.home[home]
    bonus = 1 + WIN_BONUS * ratings.p_win(team, opp, home)
    return pir * bonus, e.var[player] * bonus**2


def fantasy_points(pir: np.ndarray, won: np.ndarray) -> np.ndarray:
    return pir + WIN_BONUS * np.abs(pir) * won


# ---------------------------------------------------------------- backtest (player level)


@dataclass
class Round:
    season: int
    number: int
    cut: Cut
    target: np.ndarray  # player-game rows of the round in which the player played
    p_win: np.ndarray  # per target row, from the ratings as of the round's start


def rounds(h: History, seasons: list[int], p: Params) -> list[Round]:
    """Regular-season rounds of the given seasons, each with its history cut and its targets."""
    out, ratings = [], Ratings(h, p)
    keys = sorted(
        {(s, r) for s, r, reg in zip(h.season, h.round, h.regular, strict=True) if reg and s in seasons}
    )
    for s, r in keys:
        rows = np.flatnonzero((h.season == s) & (h.round == r) & h.regular)
        t = h.t[rows].min()
        ratings.until(t)
        target = rows[h.played[rows]]
        pw = np.array([ratings.p_win(h.team[j], h.opp[j], h.home[j]) for j in target])
        out.append(Round(s, r, cut(h, t, s), target, pw))
    return out


def predict(h: History, rd: Round, p: Params) -> tuple[np.ndarray, np.ndarray]:
    e = estimate(h, rd.cut, p)
    j = rd.target
    home = np.vectorize(e.home.get)(h.home[j])
    bonus = 1 + WIN_BONUS * rd.p_win
    xp = e.minutes[h.player[j]] * e.rate[h.player[j]] * e.opponent[h.opp[j]] * home * bonus
    return xp, e.var[h.player[j]] * bonus**2


def baseline(h: History, rd: Round, window: int = 5) -> np.ndarray:
    """The live baseline: mean fantasy points over the team's last `window` games, 0 for a game missed."""
    c = rd.cut
    recent = (c.age < window) & (c.seasons_back == 0)
    f = fantasy_points(h.pir[c.idx], h.won[c.idx])
    total = np.bincount(h.player[c.idx], f * recent, len(h.players))
    return total[h.player[rd.target]] / window


def score(h: History, rds: list[Round], preds: list[np.ndarray], var: list[np.ndarray] | None = None) -> dict:
    actual = [fantasy_points(h.pir[rd.target], h.won[rd.target]) for rd in rds]
    err = np.concatenate([a - x for a, x in zip(actual, preds, strict=True)])
    rho = [
        spearmanr(a, x).statistic for a, x in zip(actual, preds, strict=True) if len(a) > 2 and np.std(x) > 0
    ]
    out = {
        "rmse": float(np.sqrt(np.mean(err**2))),
        "mae": float(np.mean(np.abs(err))),
        "bias": float(np.mean(-err)),
        "spearman": float(np.mean(rho)),
        "n": int(len(err)),
    }
    if var is not None:
        z = np.abs(err) / np.sqrt(np.concatenate(var))
        out["cover80"] = float(np.mean(z <= norm.ppf(0.9)))
    return out


def evaluate(h: History, rds: list[Round], p: Params) -> dict:
    xs, vs = zip(*(predict(h, rd, p) for rd in rds), strict=True)
    return score(h, rds, list(xs), list(vs))


# ---------------------------------------------------------------- sensitivity analysis

GRID = {
    "half_life_minutes": (2, 3, 5, 8, 12, 20),
    "half_life_rate": (10, 20, 30, 50, 80, 120),
    "season_discount": (0.3, 0.5, 0.7, 0.85, 1.0),
    "shrink_minutes": (50, 150, 300, 600),
}


def grid(h: History, rds: list[Round], base: Params, space: dict = GRID) -> list[tuple[dict, dict]]:
    """Every combination of `space` (the parameters interact, so jointly), scored on `rds`."""
    keys = list(space)
    out = []
    for values in product(*(space[k] for k in keys)):
        p = replace(base, **dict(zip(keys, values, strict=True)))
        out.append((dict(zip(keys, values, strict=True)), evaluate(h, rds, p)))
    return out


def sweep(h: History, rds: list[Round], base: Params, name: str, values) -> list[tuple[float, dict]]:
    """One parameter at a time around `base`."""
    return [(v, evaluate(h, rds, replace(base, **{name: v}))) for v in values]


# ---------------------------------------------------------------- the fantasy game: pools and squads

POSITION = {"Guard": "G", "Forward": "F", "Center": "C", "Head Coach": "HC"}
APPEARANCE_PRIOR = (0.7, 1.0)  # share of matchdays played, pseudo-matchdays


def appearance(con, before: int, half_life: float) -> dict[int, float]:
    """Per fantasy player: discounted share of this season's matchdays before `before` in which he scored
    (the game's trend gives 0 when he didn't play), shrunk to a prior. Used where the game's own
    P(playing) isn't available (past matchdays)."""
    prior, k = APPEARANCE_PRIOR
    rows = con.execute(
        "select player_id, sum(power(0.5, (? - 1 - matchday) / ?) * (fantasy_pts <> 0)::int),"
        " sum(power(0.5, (? - 1 - matchday) / ?)) from fantasy_points where matchday < ? group by 1",
        [before, half_life, before, half_life, before],
    ).fetchall()
    return {pid: (played + k * prior) / (total + k) for pid, played, total in rows}


def fantasy_pool(
    con,
    h: History,
    players: list[dict],
    t: float,
    season: int,
    p: Params,
    p_play: dict[int, float],
    roster_plays: bool = False,
) -> list:
    """The game's players for one matchday, projected by the model as of time t, with the expected price
    change the agent's Buy Low team uses."""
    from euroleague_lab.agent import expected_rise
    from euroleague_lab.squad import Player

    e = estimate(h, cut(h, t, season), p)
    ratings = Ratings(h, p).until(t)
    team_of = dict(con.execute("select fantasy_team, club_code from fantasy_team_map").fetchall())
    el = dict(
        con.execute(
            "select distinct player_id, el_player_id from fantasy_player_game where el_player_id is not null"
        ).fetchall()
    )
    pidx = {code: i for i, code in enumerate(h.players)}
    tidx = {code: i for i, code in enumerate(h.teams)}
    pool = []
    for pl in players:
        pos = POSITION[pl["position"]["name"]]
        team = tidx.get(team_of.get(pl["team"]["abbreviation"]))
        opp = tidx.get(team_of.get((pl.get("opponent") or {}).get("abbreviation")))
        home = 1 if pl["team"].get("position") == "home" else -1
        q = p_play.get(pl["id"], APPEARANCE_PRIOR[0])
        if team is None or opp is None:
            mu = xp = var = 0.0
        elif pos == "HC":
            xp, var = ratings.coach(team, opp, home)
            mu = xp
        elif el.get(pl["id"]) in pidx:
            mu, var = one_game(e, ratings, pidx[el[pl["id"]]], team, opp, home)
            if roster_plays:  # the game's availability knows nothing of the coach's choices (DNPs)
                q *= e.plays[pidx[el[pl["id"]]]]
            xp, var = q * mu, q * var + q * (1 - q) * mu**2
        else:
            mu = xp = var = 0.0  # never seen in a EuroLeague box score: not projected
        price = float(pl["quotation"])
        pool.append(
            Player(
                id=pl["id"],
                name=f"{pl['first_name']} {pl['last_name']}",
                pos=pos,
                club=pl["team"]["abbreviation"],
                price=price,
                xp=round(xp, 2),
                var=round(var, 2),
                own=float(pl.get("popularity") or 0.0),
                rise=round(expected_rise(pos, price, mu, q), 3),
                opp=(pl.get("opponent") or {}).get("abbreviation") or "",
            )
        )
    return pool


def live_pool(con, h: History, players: list[dict], now) -> list:
    """Today's pool: the model as of now. P(plays) is the game's own availability (0 if injured) times
    how often he plays when he is in the box score, so a healthy player out of the rotation stays low."""
    from euroleague_lab.agent import p_playing
    from euroleague_lab.fantasy import SEASON

    return fantasy_pool(
        con,
        h,
        players,
        now.timestamp(),
        int(SEASON[1:]),
        Params(),
        {pl["id"]: p_playing(pl) for pl in players},
        roster_plays=True,
    )


def squad_backtest(
    con, h: History, p: Params, season: int, matchdays: range, budget: float = 104.0
) -> list[dict]:
    """Measure 3: for each matchday, a fresh expected-points squad from each projection (the live baseline
    and the model), and what it really scored. P(playing) isn't served for past matchdays: the baseline gets
    1 for everyone (its form already counts missed games as 0), the model its appearance rate."""
    import gzip
    import json

    from euroleague_lab.agent import player_stats, pool_from
    from euroleague_lab.config import data_dir
    from euroleague_lab.squad import solve

    def real(s, pts):
        w = {x.id: 1.0 for x in (*s.starters, s.sixth, s.coach)} | {x.id: 0.5 for x in s.bench}
        w[s.captain.id] = 2.0
        return sum(w[x.id] * pts.get(x.id, 0.0) for x in s.players)

    mem = duckdb.connect()
    path = con.execute(
        "select path from duckdb_databases() where database_name = current_database()"
    ).fetchone()[0]
    mem.execute(f"attach '{path}' as wh (read_only)")
    out = []
    for md in matchdays:
        mem.execute(
            "create or replace table fantasy_points as select * from wh.fantasy_points where matchday < ?",
            [md],
        )
        md_id = con.execute(
            "select max(matchday_id) from fantasy_points where season = ? and matchday = ?",
            [f"E{season}", md],
        ).fetchone()[0]
        players = json.load(
            gzip.open(data_dir() / "raw" / "fantasy_players" / f"E{season}" / f"{md_id}.json.gz")
        )
        players = players["data"]
        for x in players:
            x["is_injured"], x["probability_of_playing"] = False, 1
        q = "select player_id, fantasy_pts from fantasy_points where matchday = ?"
        pts = dict(con.execute(q, [md]).fetchall())
        t = h.t[(h.season == season) & (h.round == md) & h.regular].min()
        base = solve(pool_from(players, player_stats(mem)), budget)
        p_play = appearance(mem, md, p.half_life_minutes)
        model = solve(fantasy_pool(con, h, players, t, season, p, p_play), budget)
        out.append(
            {
                "matchday": md,
                "baseline_xp": base.xp,
                "baseline_real": real(base, pts),
                "model_xp": model.xp,
                "model_real": real(model, pts),
            }
        )
    return out


def main(argv=None) -> int:
    from euroleague_lab.config import data_dir

    ap = argparse.ArgumentParser(prog="python -m euroleague_lab.projection")
    ap.add_argument("what", choices=("backtest", "sensitivity", "squads"))
    ap.add_argument("--seasons", default="2023,2024,2025", help="for backtest and sensitivity")
    a = ap.parse_args(argv)
    con = duckdb.connect(str(data_dir() / "warehouse.duckdb"), read_only=True)
    h, p = load(con), Params()
    if a.what == "squads":
        rows = squad_backtest(con, h, p, 2026, range(4, 17))
        for r in rows:
            print({k: round(v, 1) for k, v in r.items()})
        for k in ("baseline_xp", "baseline_real", "model_xp", "model_real"):
            print(k, round(float(np.mean([r[k] for r in rows])), 1))
        return 0
    rds = rounds(h, [int(s) for s in a.seasons.split(",")], p)
    if a.what == "backtest":
        print("baseline", score(h, rds, [baseline(h, rd) for rd in rds]))
        print("model   ", evaluate(h, rds, p))
        return 0
    for params, m in sorted(grid(h, rds, p), key=lambda x: x[1]["rmse"])[:20]:
        print(params, {k: round(v, 4) for k, v in m.items()})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
