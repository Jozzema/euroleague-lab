"""The optimiser obeys every squad rule and values a line-up the way the game scores it."""

import itertools

import pytest

from euroleague_lab.squad import Infeasible, Player, buy_low, heat_check, solve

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
