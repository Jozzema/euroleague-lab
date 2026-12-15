"""Squad and line-up optimiser (docs/technical-note.md, section 4.1).

One integer program picks the 11 (10 players + coach), the starting five in a legal formation, the
sixth man and the captain, maximising projected points under the game's rules (docs/game-rules.md):

    starters, sixth man, coach: 100%    captain: x2    other 4 bench players: 50%
    4 G / 4 F / 2 C / 1 coach, at most 6 per club, total price <= budget
    formations (G-F-C): 2-2-1, 2-1-2, 1-2-2, 1-3-1, 3-1-1

With `current` and `max_changes` it plans transfers: at most `max_changes` of the current 11 leave
(the coach counts as one, as in the game).

The objective is a value per player and slot weight s (0.5 bench, 1 full, 2 captain), so each team's
objective (technical note, section 4) is one function: `expected_points`, `heat_check`, `buy_low`.
"""

from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp

POSITIONS = ("G", "F", "C")
COACH = "HC"
SQUAD = {"G": 4, "F": 4, "C": 2, COACH: 1}
# Starters per position, (min, max): exactly the five formations when they sum to 5.
STARTERS = {"G": (1, 3), "F": (1, 3), "C": (1, 2)}
# The game's formation ids, by (G, F, C) starters (games/7/config).
FORMATION_ID = {(2, 2, 1): 27, (2, 1, 2): 28, (1, 2, 2): 29, (1, 3, 1): 30, (3, 1, 1): 31}
MAX_PER_CLUB = 6
# Court order observed in the app's roster read-back (2026-12-12): starters centre -> forward -> guard,
# then the sixth man, the bench guard -> forward -> centre, the coach last.
STARTER_ORDER = ("C", "F", "G")
BENCH_ORDER = ("G", "F", "C")


@dataclass(frozen=True)
class Player:
    id: int
    name: str
    pos: str  # "G", "F", "C" or "HC"
    club: str
    price: float
    xp: float  # projected fantasy points for the matchday
    var: float = 0.0  # variance of his fantasy points
    own: float = 0.0  # share of all teams that own him (0-1)
    rise: float = 0.0  # expected price change after the matchday


Value = Callable[[Player, float], float]


def expected_points(p: Player, s: float) -> float:
    """xP: expected points."""
    return s * p.xp


def heat_check(lam: float) -> Value:
    """Round prize (Haugh & Singal 2021): mean plus lambda times the variance relative to the field,
    with independent players and Cov(f_i, G) = own_i * var_i: s*mu + lam*var*(s^2 - 2*s*own)."""
    return lambda p, s: s * p.xp + lam * p.var * (s * s - 2 * s * p.own)


def buy_low(kappa: float) -> Value:
    """Team value: expected points plus kappa points per credit of expected price rise."""
    return lambda p, s: s * p.xp + kappa * p.rise


@dataclass(frozen=True)
class Squad:
    starters: tuple[Player, ...]  # in court order
    sixth: Player
    bench: tuple[Player, ...]  # in court order
    coach: Player
    captain: Player

    @property
    def players(self) -> tuple[Player, ...]:
        return (*self.starters, self.sixth, *self.bench, self.coach)

    @property
    def cost(self) -> float:
        return round(sum(p.price for p in self.players), 1)

    @property
    def xp(self) -> float:
        full = sum(p.xp for p in self.starters) + self.sixth.xp + self.coach.xp
        return full + self.captain.xp + 0.5 * sum(p.xp for p in self.bench)

    @property
    def formation_id(self) -> int:
        n = Counter(p.pos for p in self.starters)
        return FORMATION_ID[(n["G"], n["F"], n["C"])]

    def roster_body(self) -> dict:
        """The body of the game's roster save, as the app builds it."""
        return {
            "formation_id": self.formation_id,
            "players": [
                {"id": p.id, "court_position": i, "is_captain": p.id == self.captain.id}
                for i, p in enumerate(self.players, start=1)
            ],
        }


class Infeasible(Exception):
    """No squad satisfies the rules with this pool, budget and transfer limit."""


def solve(
    pool: Sequence[Player],
    budget: float,
    current: Iterable[int] = (),
    max_changes: int | None = None,
    value: Value = expected_points,
    overlap: Iterable[tuple[Iterable[int], int]] = (),
    played: Mapping[int, tuple[bool, bool]] | None = None,
    fixed: Iterable[int] = (),
) -> Squad:
    """The best squad and line-up. Variables per player: in the squad (x), starter (t), sixth man (y),
    captain (k). A player is worth value(p, 0.5) on the bench; starting or sixth adds the step to
    value(p, 1), captaincy the step to value(p, 2). The coach is worth value(p, 1).

    Between turns, `played` maps each player who has already played to (in the six now, captain now):
    he can be benched but not promoted, and can stay captain but not become one (game-rules.md).
    Those in `fixed` (played, score not known yet) stay exactly where they are: in or out of the six,
    captain or not."""
    pool = list(pool)
    n = len(pool)
    coach = np.array([p.pos == COACH for p in pool])
    player = ~coach
    half, full, double = (np.array([value(p, s) for p in pool], dtype=float) for s in (0.5, 1.0, 2.0))

    X, T, Y, K = (slice(i * n, (i + 1) * n) for i in range(4))
    c = np.zeros(4 * n)
    c[X] = np.where(coach, full, half)
    c[T] = np.where(player, full - half, 0)
    c[Y] = np.where(player, full - half, 0)
    c[K] = np.where(player, double - full, 0)

    rows, lo, hi = [], [], []

    def add(block: slice, coef, low, high):
        r = np.zeros(4 * n)
        r[block] = coef
        rows.append(r)
        lo.append(low)
        hi.append(high)

    pos = np.array([p.pos for p in pool])
    for code, k in SQUAD.items():
        add(X, (pos == code).astype(float), k, k)
    add(X, np.array([p.price for p in pool]), 0, budget + 1e-6)
    clubs = np.array([p.club for p in pool])
    for club in set(clubs):
        add(X, (clubs == club).astype(float), 0, MAX_PER_CLUB)
    add(T, player.astype(float), 5, 5)
    add(Y, player.astype(float), 1, 1)
    add(K, player.astype(float), 1, 1)
    for code, (low, high) in STARTERS.items():
        add(T, (pos == code).astype(float), low, high)
    # Nothing but players can start, be sixth or captain.
    add(T, coach.astype(float), 0, 0)
    add(Y, coach.astype(float), 0, 0)
    add(K, coach.astype(float), 0, 0)

    current = set(current)
    if max_changes is not None and current:
        keep = np.array([p.id in current for p in pool], dtype=float)
        add(X, keep, len(current) - max_changes, len(current))

    # Diversification across our own teams: share at most k players with each given squad.
    for other, k in overlap:
        other = set(other)
        add(X, np.array([p.id in other for p in pool], dtype=float), 0, k)

    fixed = set(fixed)
    for i, p in enumerate(pool):
        if played and p.id in played:
            in_six, is_captain = played[p.id]
            r = np.zeros(4 * n)
            r[T.start + i] = r[Y.start + i] = 1
            rows.append(r)
            lo.append(int(in_six) if p.id in fixed else 0)
            hi.append(int(in_six))
            r = np.zeros(4 * n)
            r[K.start + i] = 1
            rows.append(r)
            lo.append(int(is_captain) if p.id in fixed else 0)
            hi.append(int(is_captain))

    A = np.array(rows)
    link = []  # t + y <= x, k <= t
    for i in range(n):
        r = np.zeros(4 * n)
        r[T.start + i] = r[Y.start + i] = 1
        r[X.start + i] = -1
        link.append(r)
        r = np.zeros(4 * n)
        r[K.start + i] = 1
        r[T.start + i] = -1
        link.append(r)
    constraints = [
        LinearConstraint(A, lo, hi),
        LinearConstraint(np.array(link), -np.inf, 0),
    ]
    res = milp(-c, constraints=constraints, integrality=np.ones(4 * n), bounds=Bounds(0, 1))
    if res.status != 0 or res.x is None:
        raise Infeasible(res.message)

    v = np.round(res.x).astype(bool)
    chosen = lambda s: [pool[i] for i in np.flatnonzero(v[s])]  # noqa: E731
    starters = chosen(T)
    (sixth,) = chosen(Y)
    (captain,) = chosen(K)
    (head_coach,) = [p for p in chosen(X) if p.pos == COACH]
    taken = {p.id for p in starters} | {sixth.id, head_coach.id}
    bench = [p for p in chosen(X) if p.id not in taken]

    def order(ps, seq):
        return tuple(sorted(ps, key=lambda p: (seq.index(p.pos), -p.xp, p.id)))

    return Squad(order(starters, STARTER_ORDER), sixth, order(bench, BENCH_ORDER), head_coach, captain)
