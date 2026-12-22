"""The team agent, dry-run only (docs/technical-note.md, section 6).

    python -m euroleague_lab.agent                            # plan every team in EL_AGENT_TEAMS
    python -m euroleague_lab.agent --new heat --budget 104.8  # squad for a team not created yet

EL_AGENT_TEAMS lists the agent's teams and each one's objective, e.g. "123:xp,456:heat,789:value"
(technical note, section 4): xp = expected points, heat = round prize (Haugh & Singal mean-variance
relative to the field), value = expected points plus expected price rises.

Reads the game (GET only, through the fantasy fetcher), projects each player, and asks the optimiser
for the best squad reachable with the trades left this matchday. It writes a journal entry (what it
would do, the expected gain, the inputs) under <EL_DATA_DIR>/journal/agent/, and nothing to the game.

EL_AGENT_MODE in .env is the kill switch: "off" (default) does nothing, "dry-run" plans and journals.
Any other value is refused: nothing in this repository writes to the game.

EL_OUT names players to treat as out for one round, ahead of the game's own injury flag (the press is
often a day faster): "R19: Zacharie Perrin, Kenan Kamenjas". Full names or unique surnames, any case or
accents. It only applies in the round it names, so a forgotten entry expires on its own.
"""

import argparse
import json
import math
import os
import re
import sys
import unicodedata
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import duckdb
from dotenv import load_dotenv

from euroleague_lab.config import REPO, data_dir
from euroleague_lab.fantasy import (
    FantasyFetcher,
    TokenExpired,
    config_url,
    players_url,
    session,
    trend_url,
    url,
)
from euroleague_lab.fetch import RateLimited
from euroleague_lab.squad import (
    Infeasible,
    Player,
    Squad,
    Value,
    buy_low,
    expected_points,
    heat_check,
    solve,
    solve_heat,
)

MODES = ("off", "dry-run")
POSITION = {"Guard": "G", "Forward": "F", "Center": "C", "Head Coach": "HC"}
FORM_WINDOW = 5  # matchdays in the baseline projection
VAR_WINDOW = 10  # matchdays for each player's variance
VAR_PRIOR = 5  # pseudo-matchdays of his position's variance mixed in (shrinkage)
# heat: the round's winning score is taken as Z standard deviations above our own expected score; the
# first-order lambda follows from it (see objective()), and each round the planner tries shares of it
# (squad.RISK_SHARES), keeping the squad with the best odds of beating TARGET_SCORE.
Z_WIN = 3.5
# 25th place in the Global ranking, rounds 4-18 of 2026-27: median 230, sd 16 across rounds (observed
# 2026-12-22). The field's spread around it enters the odds.
TARGET_SCORE = 230.0
FIELD_SD = 16.0
VALUE_HORIZON = 10  # value: matchdays a credit gained now keeps buying points. Hand-set
OBJECTIVES = ("xp", "heat", "value")
PROJECTIONS = ("baseline", "model")
# Diversification (decided 2026-12-13): our teams share at most this many players with each other.
MAX_SHARED = 4
# Planning order (decided 2026-12-22, overlap study): each team plans against the squads already
# planned for the teams before it, so xP keeps its own optimum and the others diversify around it.
PLAN_ORDER = ("xp", "value", "heat")
# league_statuses in /games/7/config (observed 2026-12-13)
STATUS = {
    1: "trades_open",
    2: "matches_in_progress",
    3: "substitutions_open",
    4: "calculation_in_progress",
    5: "matchday_ended",
    6: "inactive",
}


class Refused(Exception):
    """A setting the agent won't run with."""


def team_url(team_id: int, matchday_id: int) -> str:
    return url(f"/fantasy-teams/{team_id}/matchdays/{matchday_id}")


def roster_url(team_id: int, matchday_id: int) -> str:
    return url(f"/fantasy-teams/{team_id}/matchdays/{matchday_id}/roster")


def _get(fetcher, u: str) -> dict:
    http, content = fetcher.get(u)
    if http != 200:
        raise RuntimeError(f"HTTP {http} for {u}")
    body = json.loads(content)
    return body.get("data", body)


def player_stats(con) -> dict[int, dict]:
    """Per player, from the last finished matchdays: mean points over the last FORM_WINDOW (0 when he
    didn't play, as the game's trend counts it), mean when he played, and variance over VAR_WINDOW."""
    rows = con.execute(
        """
        with last as (select max(matchday) m from fantasy_points)
        select player_id,
               avg(fantasy_pts) filter (where matchday > last.m - ?),
               avg(fantasy_pts) filter (where matchday > last.m - ? and fantasy_pts <> 0),
               var_samp(fantasy_pts) filter (where matchday > last.m - ?),
               count(*) filter (where matchday > last.m - ?)
        from fantasy_points, last
        group by player_id
        """,
        [FORM_WINDOW, FORM_WINDOW, VAR_WINDOW, VAR_WINDOW],
    ).fetchall()
    return {
        pid: {"form": form or 0.0, "played": played, "var": var, "n": n} for pid, form, played, var, n in rows
    }


def recent_form(con) -> dict[int, float]:
    return {pid: s["form"] for pid, s in player_stats(con).items()}


def expected_rise(pos: str, price: float, mu_played: float, p_play: float) -> float:
    """The game's price rule in expectation (game-rules.md): (points - 1.1 price)/25 if he plays,
    -0.1 if not; coaches (points - price)/40. Rounding and the 4.0 floor ignored."""
    if pos == "HC":
        return (mu_played - price) / 40
    return p_play * (mu_played - 1.1 * price) / 25 - (1 - p_play) * 0.1


def p_playing(p: dict) -> float:
    """The game's probability of playing; 0 if injured, 1 if not given."""
    if p.get("is_injured"):
        return 0.0
    v = p.get("probability_of_playing")
    return 1.0 if v is None else float(v)


def chance_to_beat(p: Player, p_play: float, score: float) -> float:
    """P(he scores more than `score`): if he plays (p_play), normal around his form (xp / p_play) with
    his variance; if he doesn't, 0 points."""
    beat = 0.0
    if p_play > 0:
        mu, sd = p.xp / p_play, math.sqrt(p.var)
        beat = float(mu > score) if sd == 0 else 0.5 * math.erfc((score - mu) / (sd * math.sqrt(2)))
    return p_play * beat + (1 - p_play) * float(score < 0)


def pool_from(players: list[dict], stats: dict[int, dict]) -> list[Player]:
    """Baseline projection: recent form x probability of playing (technical note, 3.2), plus each
    player's variance (shrunk towards his position's), ownership and expected price change."""
    rows = [(p, POSITION[p["position"]["name"]], p_playing(p), stats.get(p["id"], {})) for p in players]

    by_pos: dict[str, list[float]] = {}
    for _, pos, _, s in rows:
        if s.get("var") is not None:
            by_pos.setdefault(pos, []).append(s["var"])
    pos_var = {pos: sum(v) / len(v) for pos, v in by_pos.items()}

    pool = []
    for p, pos, p_play, s in rows:
        n, var = s.get("n") or 0, s.get("var")
        prior = pos_var.get(pos, 0.0)
        var = prior if var is None else (n * var + VAR_PRIOR * prior) / (n + VAR_PRIOR)
        price = float(p["quotation"])
        form = s.get("form") or 0.0
        played = s.get("played")
        pool.append(
            Player(
                id=p["id"],
                name=f"{p['first_name']} {p['last_name']}",
                pos=pos,
                club=p["team"]["abbreviation"],
                price=price,
                xp=round(form * p_play, 2),
                var=round(var, 2),
                own=float(p.get("popularity") or 0.0),
                rise=round(expected_rise(pos, price, form if played is None else played, p_play), 3),
                opp=(p.get("opponent") or {}).get("abbreviation") or "",
            )
        )
    return pool


def projection_from_env() -> str:
    v = os.environ.get("EL_PROJECTION", "baseline").strip().lower()
    if v not in PROJECTIONS:
        raise Refused(f"EL_PROJECTION={v!r}: one of {PROJECTIONS}")
    return v


def projected_pool(con, players: list[dict], now: datetime) -> tuple[list[Player], str]:
    """The pool under the projection EL_PROJECTION names, and that name for the journal. The model needs
    the EuroLeague box scores in the warehouse; without them it falls back to the baseline and says so."""
    if projection_from_env() == "model":
        from euroleague_lab import projection

        try:
            h = projection.load(con)
        except duckdb.Error:
            h = None
        if h is not None and len(h.t):
            return projection.live_pool(con, h, players, now), f"model {projection.VERSION}"
        return pool_from(players, player_stats(con)), "baseline (model asked for, no box scores)"
    return pool_from(players, player_stats(con)), "baseline"


def squad_var(s: Squad) -> float:
    """Variance of the matchday score with independent players: slot weight squared times variance."""
    w = {p.id: 1.0 for p in (*s.starters, s.sixth, s.coach)} | {p.id: 0.25 for p in s.bench}
    w[s.captain.id] = 4.0
    return sum(w[p.id] * p.var for p in s.players)


def objective(name: str, pool: list[Player], budget: float) -> tuple[Value, dict]:
    """The team's value function, and its parameters for the journal."""
    if name == "xp":
        return expected_points, {}
    if name == "heat":
        # Win if F > b. P = Phi((mu - b) / sigma); at the expected-points squad, maximising it is to
        # first order maximising mu + lambda * sigma^2 with lambda = (b - mu) / (2 sigma^2) = z / (2 sigma).
        base = solve(pool, budget)
        sigma = squad_var(base) ** 0.5
        lam = round(Z_WIN / (2 * sigma), 4)
        params = {"lambda": lam, "z": Z_WIN, "sigma_xp_squad": round(sigma, 1)}
        return heat_check(lam), params | {"target": TARGET_SCORE, "field_sd": FIELD_SD}
    if name == "value":
        # kappa: points a credit buys per matchday (the budget's shadow price, over 5 credits) times the
        # matchdays it keeps buying them.
        step = 5.0
        per_md = (solve(pool, budget + step).xp - solve(pool, budget).xp) / step
        kappa = round(per_md * VALUE_HORIZON, 3)
        return buy_low(kappa), {"kappa": kappa, "points_per_credit": round(per_md, 3)}
    raise Refused(f"unknown objective {name!r}: one of {OBJECTIVES}")


def solver(name: str, value: Value, params: dict):
    """solve() for this team: Heat Check tries each coach and risk level (squad.solve_heat) and reports
    what it chose and its odds; the others solve once with their value."""

    def run(pool, budget, **kw) -> tuple[Squad, dict]:
        if name == "heat":
            return solve_heat(pool, budget, params["lambda"], params["target"], params["field_sd"], **kw)
        return solve(pool, budget, value=value, **kw), {}

    return run


def _describe(s: Squad) -> dict:
    """The squad for the journal; `detail` carries each player's position and numbers for the notice."""
    return {
        "formation_id": s.formation_id,
        "captain": s.captain.name,
        "starters": [p.name for p in s.starters],
        "sixth": s.sixth.name,
        "bench": [p.name for p in s.bench],
        "coach": s.coach.name,
        "cost": s.cost,
        "xp": round(s.xp, 2),
        "sd": round(squad_var(s) ** 0.5, 1),
        "own_mean": round(sum(p.own for p in s.players) / 11, 3),
        "rise": round(sum(p.rise for p in s.players), 2),
        "roster_body": s.roster_body(),
        "detail": {
            p.name: {"pos": p.pos, "xp": round(p.xp, 1), "price": p.price, "rise": round(p.rise, 2)}
            for p in s.players
        },
    }


def _lineup(roster_players: list[dict], by_id: dict[int, Player]) -> dict:
    """The line-up as set in the game: captain and the six who score in full (court positions 1-6)."""
    name = lambda i: by_id[i].name if i in by_id else str(i)  # noqa: E731
    return {
        "captain": next((name(p["id"]) for p in roster_players if p.get("is_captain")), None),
        "full": sorted(name(p["id"]) for p in roster_players if 1 <= int(p.get("court_position") or 0) <= 6),
        # court positions 1-5 start, 6 is the sixth man, 7-10 the bench, 11 the coach
        "slots": {name(p["id"]): int(p.get("court_position") or 0) for p in roster_players},
        "pos": {by_id[p["id"]].name: by_id[p["id"]].pos for p in roster_players if p["id"] in by_id},
    }


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", s).split())


def ruled_out(players: list[dict], matchday: int, raw: str | None = None) -> tuple[list[dict], dict]:
    """EL_OUT applied: the named players marked injured, if the round it names is this one. Returns the
    players and what was done, for the journal."""
    raw = os.environ.get("EL_OUT", "") if raw is None else raw
    if not raw.strip():
        return players, {}
    m = re.fullmatch(r"\s*R(\d+)\s*:(.*)", raw, flags=re.S | re.I)
    if not m:
        return players, {"ignored": f"EL_OUT not understood (expected 'R19: Name, Name'): {raw!r}"}
    if int(m.group(1)) != matchday:
        return players, {"ignored": f"EL_OUT is for R{m.group(1)}, this is R{matchday}"}
    full = {_norm(f"{p['first_name']} {p['last_name']}"): p["id"] for p in players}
    surname: dict[str, list[int]] = {}
    for p in players:
        surname.setdefault(_norm(p["last_name"]), []).append(p["id"])
    out, names, unknown = set(), [], []
    for name in (n.strip() for n in m.group(2).split(",")):
        if not name:
            continue
        key = _norm(name)
        pid = full.get(key) or (surname[key][0] if len(surname.get(key, [])) == 1 else None)
        if pid is None:
            unknown.append(name)
        else:
            out.add(pid)
            names.append(next(f"{p['first_name']} {p['last_name']}" for p in players if p["id"] == pid))
    marked = [p | {"is_injured": True} if p["id"] in out else p for p in players]
    return marked, {"out": names, **({"unknown": unknown} if unknown else {})}


def plan(
    fetcher,
    con,
    team_id: int | None,
    now: datetime,
    objective_name: str = "xp",
    budget: float | None = None,
    others: dict[str, set[int]] | None = None,
    scores: dict[int, float | None] | None = None,
    later: dict[str, set[int]] | None = None,
) -> dict:
    """One planning pass for one team. Returns the journal entry. With team_id None, plans a new team
    with `budget` (no team calls). Between turns it re-sets the line-up instead (`scores` caches the
    points already scored, shared across teams).

    Diversification (shared_caps): `others` are the squads already planned for our teams before this
    one; the plan shares at most MAX_SHARED players with each, coming down to it as fast as this team's
    transfers allow. `later` are the current squads of the teams planned after it: with those it may
    not share more than it does now (they come down to the cap themselves when their turn comes)."""
    config = _get(fetcher, config_url())
    md = config["current_matchday"]
    entry = {
        "at": now.astimezone(UTC).isoformat(timespec="seconds"),
        "mode": "dry-run",
        "team": "new" if team_id is None else "agent",
        "objective": objective_name,
        "matchday_id": md["id"],
        "matchday": md["number"],
        "status": STATUS.get(config.get("status_id"), config.get("status_id")),
    }
    if entry["status"] == "substitutions_open" and team_id is not None:
        cache = {} if scores is None else scores
        return _between_turns(fetcher, con, team_id, config, entry, objective_name, cache)
    if entry["status"] != "trades_open":
        entry["decision"] = "none: trades are not open"
        return entry

    if team_id is None:
        current, trades_left = [], None
    else:
        team = _get(fetcher, team_url(team_id, md["id"]))
        roster = _get(fetcher, roster_url(team_id, md["id"]))
        current = [p["id"] for p in roster.get("players") or []]
        lineup = roster.get("players") or []
        max_trades = int(team["max_num_trades_per_matchday"])
        trades_left = max_trades - int(team.get("trades") or 0)
        budget = float(team["credits"])
        start = window_start(fetcher, team_id, md["id"])
    players, out = ruled_out(_get(fetcher, players_url(md["id"])), md["number"])
    if out:
        entry["ruled_out"] = out
    pool, entry["projection"] = projected_pool(con, players, now)
    by_id = {p.id: p for p in pool}
    value, params = objective(objective_name, pool, budget)
    run = solver(objective_name, value, params)
    if team_id is not None:
        entry["last_round"] = last_round(fetcher, team_id, md["id"])
    entry |= {
        "params": params,
        "budget": budget,
        "trades_left": trades_left,
        "current": [by_id[i].name if i in by_id else i for i in current],
        "current_cost": round(sum(by_id[i].price for i in current if i in by_id), 1),
    }
    if team_id is not None:
        entry["lineup"] = _lineup(lineup, by_id)

    # The game counts a window's transfers against the squad it started with (game-rules.md): players
    # bought this window can be swapped again for free, and buying back a player sold is no transfer.
    windowed = team_id is not None and start is not None and len(start) == len(current)
    reach = trades_left
    if windowed:
        reach = trades_left + len(set(current) - start)
    caps, relaxed = shared_caps(set(current), reach, others or {}, later or {})
    entry["shared_cap"] = caps
    groups = {**(others or {}), **(later or {})}
    try:
        keep = None
        if current:
            keep, info = run([by_id[i] for i in current if i in by_id], 1e9)
            entry["keep"] = _describe(keep) | info
        moves = {"current": current, "max_changes": trades_left} if current else {}
        if windowed:
            moves = {"current": sorted(start), "max_changes": max_trades}
        try:
            best, info = run(pool, budget, overlap=[(groups[k], c) for k, c in caps.items()], **moves)
        except Infeasible:
            # Budget or positions don't allow coming down that fast: at least don't share more.
            entry["shared_cap"] = relaxed
            best, info = run(pool, budget, overlap=[(groups[k], c) for k, c in relaxed.items()], **moves)
    except Infeasible as e:
        entry["decision"] = f"none: infeasible ({e})"
        return entry

    out = [i for i in current if i not in {p.id for p in best.players}]
    inc = [p for p in best.players if p.id not in set(current)]
    entry["plan"] = _describe(best) | info
    if windowed:
        entry["window"] = {"changes": len(start - {p.id for p in best.players}), "max": max_trades}
    entry["shared"] = {k: len(o & {p.id for p in best.players}) for k, o in groups.items()}
    entry["trades"] = [
        {
            "out": by_id[o].name,
            "out_id": o,
            "out_price": by_id[o].price,
            "in": i.name,
            "in_id": i.id,
            "in_price": i.price,
        }
        for o, i in zip(out, inc, strict=False)
    ]
    entry["gain_xp"] = round(best.xp - (keep.xp if keep else 0.0), 2)
    entry["decision"] = (
        "would save the plan" if (out or keep is None) else "would keep the squad, set line-up"
    )
    return entry


def last_round(fetcher, team_id: int, matchday_id: int) -> dict | None:
    """The team's points and rank in the Global ranking last matchday: the tournament with the most
    teams among the team's own (observed 2026-12-22), so no id is kept. None if it isn't served."""
    try:
        tournaments = _get(fetcher, url(f"/fantasy-teams/{team_id}/tournaments"))
        top = max(tournaments, key=lambda t: t.get("num_fantasy_teams") or 0)
        r = _get(
            fetcher,
            url(f"/tournaments/{top['id']}/fantasy-teams/{team_id}/position", matchday=matchday_id - 1),
        )
    except (RuntimeError, ValueError, TypeError, KeyError):
        return None
    if not r.get("position") or not r.get("num_fantasy_teams"):
        return None
    return {"pts": r.get("pts"), "position": int(r["position"]), "of": int(r["num_fantasy_teams"])}


def window_start(fetcher, team_id: int, matchday_id: int) -> set[int] | None:
    """The squad this transfer window started from: the team's roster in the previous matchday
    (matchday ids run consecutively, 1528 for R1 to 1546 for R19). None if it isn't served."""
    try:
        players = _get(fetcher, roster_url(team_id, matchday_id - 1)).get("players") or []
    except RuntimeError:
        return None
    return {p["id"] for p in players} or None


def shared_caps(
    current: set[int], trades_left: int | None, others: dict[str, set[int]], later: dict[str, set[int]]
) -> tuple[dict[str, int], dict[str, int]]:
    """How many players the plan may share with each of our other teams, and the fallback when that's
    infeasible (no more than now). Against a squad already planned: MAX_SHARED, or as close to it as
    this team's transfers get (each one can drop a shared player). Against a later team's current
    squad: no more than now."""
    now = {k: len(o & current) for k, o in {**others, **later}.items()}
    relaxed = {k: max(MAX_SHARED, n) for k, n in now.items()}
    reach = len(current) if trades_left is None else trades_left
    caps = {k: max(MAX_SHARED, now[k] - reach) for k in others} | {k: relaxed[k] for k in later}
    return caps, relaxed


def turn_score(fetcher, player_id: int, matchday_id: int) -> float | None:
    """His points so far this matchday from the game's points history; None if not there yet."""
    for row in _get(fetcher, trend_url(player_id)).get("trend") or []:
        if (row.get("matchday") or {}).get("id") == matchday_id:
            return float(row["fantasy_pts"])
    return None


def _lineup_xp(roster_players: list[dict], by_id: dict[int, Player]) -> float:
    """The line-up as set, valued like Squad.xp: the six and the coach in full, the captain twice, the
    bench at half."""
    total = 0.0
    for r in roster_players:
        p, cp = by_id[r["id"]], int(r.get("court_position") or 0)
        total += p.xp * (0.5 if 7 <= cp <= 10 else 1.0) + (p.xp if r.get("is_captain") else 0.0)
    return total


def _between_turns(fetcher, con, team_id, config, entry, objective_name, scores) -> dict:
    """After a turn: the best line-up of our own 11 for what's left. Who already played is valued at
    his actual score (no variance left) and can only be kept or benched (game-rules.md)."""
    md = config["current_matchday"]
    turn = int((config.get("current_round") or {}).get("number") or 0)
    entry["turn"] = turn
    team = _get(fetcher, team_url(team_id, md["id"]))
    roster = _get(fetcher, roster_url(team_id, md["id"])).get("players") or []
    players, out = ruled_out(_get(fetcher, players_url(md["id"])), md["number"])
    if out:
        entry["ruled_out"] = out
    turn_of = {p["id"]: (p.get("round") or {}).get("number") for p in players}
    pool, entry["projection"] = projected_pool(con, players, datetime.fromisoformat(entry["at"]))
    by_id = {p.id: p for p in pool}
    value, params = objective(objective_name, pool, float(team["credits"]))
    run = solver(objective_name, value, params)
    entry |= {"params": params, "budget": float(team["credits"]), "trades_left": 0}
    entry["current"] = [by_id[r["id"]].name if r["id"] in by_id else r["id"] for r in roster]
    entry["lineup"] = _lineup(roster, by_id)
    if any(r["id"] not in by_id for r in roster):
        entry["decision"] = "none: a player of ours is missing from the players list"
        return entry

    played, done, fixed = {}, {}, []
    for r in roster:
        p = by_id[r["id"]]
        if p.pos == "HC" or not turn_of.get(p.id) or turn_of[p.id] >= turn:
            continue
        if p.id not in scores:
            scores[p.id] = turn_score(fetcher, p.id, md["id"])
        cp = int(r.get("court_position") or 0)
        played[p.id] = (1 <= cp <= 6, bool(r.get("is_captain")))
        if scores[p.id] is None:
            fixed.append(p.id)  # no score yet: he stays where he is
        else:
            done[p.id] = replace(p, xp=scores[p.id], var=0.0)
    ours = {r["id"]: done.get(r["id"], by_id[r["id"]]) for r in roster}
    entry["scores"] = {ours[i].name: ours[i].xp for i in done}
    if fixed:
        entry["unscored"] = [ours[i].name for i in fixed]
    try:
        best, info = run(list(ours.values()), 1e9, played=played, fixed=fixed)
    except Infeasible as e:
        entry["decision"] = f"none: infeasible ({e})"
        return entry
    entry["plan"] = _describe(best) | info
    entry["trades"] = []
    entry["gain_xp"] = round(best.xp - _lineup_xp(roster, ours), 2)
    entry["odds"] = _odds(roster, ours, done, {p["id"]: p_playing(p) for p in players}, best)
    entry["decision"] = f"would set the line-up for turn {turn}"
    if fixed:
        entry["decision"] += f" (turn {turn - 1} scores missing for {len(fixed)}: left in place)"
    return entry


def _odds(roster: list[dict], ours: dict[int, Player], done: dict[int, Player], p_play: dict, best) -> list:
    """For each of our six who has played: the chance that a bench player still to play beats his
    score. If the plan benches him, against those it promotes; otherwise against the whole bench."""
    cp = {r["id"]: int(r.get("court_position") or 0) for r in roster}
    six = {p.id for p in (*best.starters, best.sixth)}
    waiting = [p for i, p in ours.items() if 7 <= cp[i] <= 10 and i not in done]
    out = []
    for i, p in done.items():
        if not 1 <= cp[i] <= 6:
            continue
        benched = i not in six
        rivals = [q for q in waiting if q.id in six] if benched else waiting
        if not rivals:
            continue
        chance = {q.id: chance_to_beat(q, p_play.get(q.id, 1.0), p.xp) for q in rivals}
        q = max(rivals, key=lambda q: chance[q.id])
        odds = round(chance[q.id], 2)
        out.append({"player": p.name, "scored": p.xp, "benched": benched, "vs": q.name, "chance": odds})
    return out


def journal(root: Path, entry: dict) -> Path:
    stamp = entry["at"].replace(":", "").replace("-", "").replace("+0000", "Z")
    name = f"{entry['matchday_id']}_{entry['team']}_{entry['objective']}_{stamp}.json"
    path = root / "journal" / "agent" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(entry, indent=1, ensure_ascii=False))
    return path


def mode_from_env() -> str:
    mode = os.environ.get("EL_AGENT_MODE", "off")
    if mode not in MODES:
        raise Refused(f"EL_AGENT_MODE={mode!r}: only {MODES} are allowed until the write path is confirmed")
    return mode


def teams_from_env() -> list[tuple[int, str]]:
    """EL_AGENT_TEAMS="id:objective,..."; EL_AGENT_TEAM_ID alone means one expected-points team."""
    raw = os.environ.get("EL_AGENT_TEAMS")
    if not raw:
        tid = os.environ.get("EL_AGENT_TEAM_ID")
        return [(int(tid), "xp")] if tid else []
    teams = []
    for item in raw.split(","):
        tid, _, obj = item.strip().partition(":")
        if obj not in OBJECTIVES:
            raise Refused(f"EL_AGENT_TEAMS: unknown objective {obj!r} (one of {OBJECTIVES})")
        teams.append((int(tid), obj))
    return teams


def _report(entry: dict, path: Path, brief: bool = False):
    head = f"[{entry['objective']}] matchday {entry['matchday']}: {entry['decision']}"
    if brief:
        n = len(entry.get("trades", []))
        print(head + (f" ({n} transfers, {entry['gain_xp']:+.1f})" if "plan" in entry else ""))
        return
    print(head)
    for t in entry.get("trades", []):
        print(f"  out {t['out']:<24} in {t['in']}")
    if "plan" in entry:
        pl = entry["plan"]
        print(
            f"  xp {pl['xp']:.1f}, gain {entry['gain_xp']:+.1f}; captain {pl['captain']}; cost {pl['cost']}"
        )
        print(f"  starters {', '.join(pl['starters'])}; sixth {pl['sixth']}")
        print(f"  bench {', '.join(pl['bench'])}; coach {pl['coach']}")
        print(f"  shared with our other teams: {entry.get('shared_with', entry.get('shared'))}")
    print(f"  journal: {path}")


def _planned_ids(entry: dict, current: set[int]) -> set[int]:
    """The squad a team will have if its plan is applied (its current squad if there is no plan)."""
    if "plan" not in entry:
        return current
    return {p["id"] for p in entry["plan"]["roster_body"]["players"]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--new", choices=OBJECTIVES, help="plan a squad for a team not created yet")
    ap.add_argument("--budget", type=float, help="budget for --new")
    ap.add_argument("--brief", action="store_true", help="one line per team, no players (for public logs)")
    args = ap.parse_args(argv)

    load_dotenv(REPO / ".env")
    try:
        mode = mode_from_env()
        teams = teams_from_env()
    except Refused as e:
        print(e, file=sys.stderr)
        return 4
    if mode == "off":
        print("agent is off (EL_AGENT_MODE)")
        return 0
    if args.new and args.budget is None:
        print("--new needs --budget", file=sys.stderr)
        return 4
    token = os.environ.get("EL_FANTASY_TOKEN")
    if not token or not (teams or args.new):
        print("EL_FANTASY_TOKEN and EL_AGENT_TEAMS must be set in .env", file=sys.stderr)
        return 3
    root = data_dir()
    fetcher = FantasyFetcher(session=session(token), max_calls=60)
    con = duckdb.connect(str(root / "warehouse.duckdb"), read_only=True)
    runs = [(None, args.new)] if args.new else teams
    try:
        md = _get(fetcher, config_url())["current_matchday"]["id"]
        squads = {
            tid: {p["id"] for p in _get(fetcher, roster_url(tid, md)).get("players") or []}
            for tid, _ in teams
        }
        scores: dict[int, float | None] = {}
        planned: dict[str, set[int]] = {}
        entries = []
        runs = sorted(runs, key=lambda r: PLAN_ORDER.index(r[1]))
        for n, (team_id, obj) in enumerate(runs):
            later = {o: squads[t] for t, o in runs[n + 1 :] if squads.get(t)}
            others = {o: s for o, s in planned.items()}
            if team_id is None:  # a new team: against all our teams as they are
                others = {o: squads[t] for t, o in teams if squads.get(t)}
            entry = plan(fetcher, con, team_id, datetime.now(UTC), obj, args.budget, others, scores, later)
            planned[obj] = _planned_ids(entry, squads.get(team_id, set()))
            entries.append(entry)
        for entry in entries:  # shares among the final plans, for the notice
            if "plan" in entry:
                mine = planned.get(entry["objective"], set())
                entry["shared_with"] = {
                    o: len(mine & s) for o, s in planned.items() if o != entry["objective"]
                }
            _report(entry, journal(root, entry), brief=args.brief)
    except TokenExpired:
        print("HTTP 401: the token in .env is missing or expired.", file=sys.stderr)
        return 3
    except RateLimited:
        print("HTTP 429: stopped. Don't rerun for a while.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
