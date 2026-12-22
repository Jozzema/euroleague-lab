"""The optimiser obeys every squad rule and values a line-up the way the game scores it."""

import itertools

import pytest

from euroleague_lab.squad import (
    Infeasible,
    Player,
    beat_odds,
    buy_low,
    coach_cov,
    coach_linked,
    heat_check,
    linked_var,
    slot_weights,
    solve,
    solve_heat,
)

_ids = itertools.count(1)


def p(pos, xp, price=5.0, club=None, **kw):
    i = next(_ids)
    return Player(id=i, name=f"P{i}", pos=pos, club=club or f"K{i}", price=price, xp=xp, **kw)


def filler():
    """A cheap, weak full squad's worth of players, so every pool is feasible."""
    return (
        [p("G", 1) for _ in range(4)]
        + [p("F", 1) for _ in range(4)]
        + [p("C", 1) for _ in range(2)]
        + [p("HC", 1)]
    )


def check_rules(s, budget):
    pos = [x.pos for x in s.players]
    assert (pos.count("G"), pos.count("F"), pos.count("C"), pos.count("HC")) == (4, 4, 2, 1)
    assert len({x.id for x in s.players}) == 11
    assert s.cost <= budget
    clubs = [x.club for x in s.players]
    assert max(clubs.count(c) for c in clubs) <= 6
    assert s.captain in s.starters
    assert s.roster_body()["formation_id"] in (27, 28, 29, 30, 31)


def test_best_lineup_and_score():
    stars = [p("C", 30), p("G", 20), p("F", 10)]
    s = solve(stars + filler(), budget=100)
    check_rules(s, 100)
    assert s.captain.xp == 30
    assert set(stars) <= {*s.starters, s.sixth}  # sixth man scores in full too
    # 5 starters + sixth + coach full, captain again, 4 bench at half: 30+20+10+1+1 +1 +1 +30 +0.5*4
    assert s.xp == pytest.approx(96)


def test_budget_binds():
    star = p("C", 50, price=60)
    s = solve([star] + filler(), budget=100)
    assert star not in s.players  # 60 + 10 * 5 = 110 > 100
    s = solve([star] + filler(), budget=110)
    assert star in s.players


def test_club_limit():
    club = [p(pos, 20, club="MAD") for pos in "GGGGFFFC"]
    s = solve(club + filler(), budget=200)
    check_rules(s, 200)
    assert sum(x.club == "MAD" for x in s.players) == 6


def test_at_most_two_centres_even_if_better():
    centres = [p("C", 40) for _ in range(4)]
    s = solve(centres + filler(), budget=200)
    check_rules(s, 200)
    assert sum(x in centres for x in s.players) == 2


def test_starters_need_a_forward_even_if_forwards_are_bad():
    """Four strong guards and two centres would be the best six, but no formation has zero forwards:
    one forward starts and a guard drops to sixth man."""
    best = [p("G", 30) for _ in range(4)] + [p("C", 30) for _ in range(2)]
    s = solve(best + filler(), budget=200)
    starter_pos = sorted(x.pos for x in s.starters)
    assert "F" in starter_pos
    assert s.sixth.pos == "G" and s.sixth.xp == 30
    assert sum(x.pos == "G" for x in s.starters) == 3


def test_transfer_limit():
    current = filler()
    better = [p("G", 20) for _ in range(4)]
    s = solve(current + better, budget=200, current=[x.id for x in current], max_changes=2)
    assert len({x.id for x in s.players} - {x.id for x in current}) == 2
    s = solve(current + better, budget=200, current=[x.id for x in current], max_changes=0)
    assert {x.id for x in s.players} == {x.id for x in current}


def test_infeasible():
    with pytest.raises(Infeasible):
        solve(filler(), budget=50)  # 11 x 5 = 55


def test_roster_body_court_order():
    """The layout the app saved on 2026-12-12: starters C, C, F, G, G; sixth; bench G, F, F, F; coach."""
    pool = [p("C", 33), p("C", 28), p("F", 14), p("G", 29), p("G", 21), p("G", 17)]
    pool += [p("G", 13), p("F", 12), p("F", 9), p("F", 10), p("HC", 14)]
    s = solve(pool, budget=200)
    body = s.roster_body()
    assert body["formation_id"] == 28
    order = [next(x for x in pool if x.id == r["id"]).pos for r in body["players"]]
    assert order == ["C", "C", "F", "G", "G", "G", "G", "F", "F", "F", "HC"]
    assert [r["court_position"] for r in body["players"]] == list(range(1, 12))
    assert [r["is_captain"] for r in body["players"]] == [True] + [False] * 10


def test_money_goes_to_full_weight_slots_not_the_bench():
    """10 credits to spare, sixth-man slot weak. One 17-point forward (sixth man, +16) beats two
    11-point forwards (one sixth, one bench: +10 + 5). With the bench weighted like the rest it flips."""
    five = [p(pos, 20) for pos in "GGFCC"]
    rest = [p("G", 1), p("G", 1), p("F", 1), p("F", 1), p("F", 1), p("HC", 1)]
    star = p("F", 17, price=15)
    pair = [p("F", 11, price=10), p("F", 11, price=10)]
    s = solve(five + rest + [star] + pair, budget=65)
    check_rules(s, 65)
    assert star in s.players
    assert not set(pair) & set(s.players)


def test_heat_check_captains_the_volatile_differential():
    """Safe, popular star vs a slightly weaker, swingy, rarely owned one. Expected points captain the
    safe one; the round-prize objective captains the differential."""
    safe = p("C", 30, var=20, own=0.4)
    swingy = p("C", 26, var=200, own=0.02)
    pool = [safe, swingy] + filler()
    assert solve(pool, budget=200).captain == safe
    assert solve(pool, budget=200, value=heat_check(0.01)).captain == swingy


def test_heat_check_variance_only_helps_when_the_field_lacks_it():
    """Same swing, different ownership: only the low-owned one is worth a point of mean."""
    common = p("G", 20, price=9, var=200, own=0.6)
    rare = p("G", 19, price=9, var=200, own=0.05)
    pool = [common, rare] + filler()
    s = solve(pool, budget=59, value=heat_check(0.01))  # 55 of filler: room for one swap
    assert rare in s.players and common not in s.players


def test_buy_low_takes_the_riser():
    riser = p("F", 10, price=9, rise=1.0)
    faller = p("F", 11, price=9, rise=-0.5)
    pool = [riser, faller] + filler()
    assert faller in solve(pool, budget=59).players
    s = solve(pool, budget=59, value=buy_low(5))
    assert riser in s.players and faller not in s.players


def test_between_turns_who_played_can_be_benched_but_not_promoted_or_made_captain():
    played_poorly, played_bench_star, captain_done = p("G", 2), p("F", 50), p("F", 5)
    later_guard, later_star, played_well = p("G", 15), p("F", 20), p("G", 25)
    squad = [played_poorly, played_well, p("G", 8), later_guard]
    squad += [captain_done, later_star, played_bench_star, p("F", 1)]
    squad += [p("C", 6), p("C", 1), p("HC", 1)]
    played = {
        played_poorly.id: (True, False),
        captain_done.id: (True, True),
        played_bench_star.id: (False, False),
        played_well.id: (True, False),
    }

    s = solve(squad, budget=1e9, played=played)
    six = {*s.starters, s.sixth}
    assert later_guard in six and played_poorly not in six  # 2 already scored < 15 still to come
    assert played_bench_star in s.bench  # 50 is in, but he can't be promoted after playing
    assert s.captain == later_star  # captaincy moves on to someone still to play, never to a played one
    assert played_well in six  # his 25 is kept in full, but it's too late to captain him
    # Without the rule the 50 would start and captain: the constraint is what stops it.
    assert solve(squad, budget=1e9).captain == played_bench_star


def stack_pool():
    """Club A's four stars all play club B. Three coaches: A's, B's and an unrelated one, X, who has a
    point more expected, so xP alone would pick him."""
    stars = [p(pos, 20, club="A", var=100.0, opp="B") for pos in ("G", "G", "F", "F")]
    coaches = {
        k: p("HC", x, club=k, var=150.0, opp=o)
        for k, o, x in (("A", "B", 10), ("B", "A", 10), ("X", "Y", 11))
    }
    return stars + filler() + list(coaches.values()), coaches


def test_a_coach_moves_with_his_own_players_and_against_his_opponents():
    pool, c = stack_pool()
    star = pool[0]
    assert coach_cov(star, c["A"]) == pytest.approx(0.27 * (100 * 150) ** 0.5)
    assert coach_cov(star, c["B"]) == -coach_cov(star, c["A"])
    assert coach_cov(star, c["X"]) == 0


def test_heat_check_links_the_coach_to_his_stars_only_when_it_needs_upside():
    pool, c = stack_pool()
    # Far below the target, more spread is the way up: A's coach, whose margin moves with the four stars.
    assert solve(pool, 200).coach == c["X"]
    s, info = solve_heat(pool, 200, lam=0.01, target=400, field_sd=16)
    assert s.coach == c["A"] and set(pool[:4]) <= set(s.players) and info["share"] > 0
    independent = sum(slot_weights(s)[x.id] ** 2 * x.var for x in s.players)
    assert linked_var(s) > independent and info["sd_linked"] == pytest.approx(linked_var(s) ** 0.5, abs=0.05)
    # Comfortably above it, less spread is safer: the opponents' coach hedges the stars.
    s, info = solve_heat(pool, 200, lam=0.01, target=50, field_sd=16)
    assert s.coach == c["B"]
    assert 0 < beat_odds(s, 50, 16) == pytest.approx(info["odds"], abs=1e-5)


def test_owning_what_the_field_owns_cuts_the_odds_of_beating_it():
    pool, _ = stack_pool()
    s = solve(pool, 200)
    owned = solve([Player(**{**x.__dict__, "own": 0.6}) for x in pool], 200)
    assert {x.id for x in owned.players} == {x.id for x in s.players}
    assert beat_odds(owned, 400, 16) < beat_odds(s, 400, 16)


def test_heat_check_keeps_the_transfer_limit():
    pool, c = stack_pool()
    current = solve([x for x in pool if x.pos != "HC" or x == c["X"]], 200)
    s, _ = solve_heat(
        pool, 200, lam=0.01, target=400, field_sd=16, current=[x.id for x in current.players], max_changes=0
    )
    assert s.coach == c["X"]
    with pytest.raises(Infeasible):
        solve_heat([x for x in pool if x.pos != "HC"], 200, lam=0.01, target=400, field_sd=16)


def test_with_a_coach_set_heat_check_prefers_his_own_players():
    coach = p("HC", 30, club="A", var=150.0, price=1.0)
    own, other = p("F", 25, club="A", var=100.0, price=20.0), p("F", 26, var=100.0, price=20.0)
    pool = [coach, own, other] + filler()  # budget for only one of the two
    assert other in solve(pool, 70, value=heat_check(0.05)).players
    assert own in solve(pool, 70, value=coach_linked(0.05, coach)).players
