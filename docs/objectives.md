# What we maximise

Which objective each team optimises, and why. Rules are from `game-rules.md`; the maths is in the
technical note, section 4.

## One engine, several objectives

Every decision (squad, transfers, starting five, sixth man, captain, in-round switches) is made against
a **joint distribution of player scores** for the coming rounds. The objective changes with the
competition we enter. The engine stays the same:

| Competition | Objective | Behaviour it creates |
|---|---|---|
| Classic league, season total | P(finish 1st) ≈ max expected points, plus some variance when behind late | Steady; team value matters early |
| Round prize (global or a public league) | P(top score of the round among N teams) | Seeks variance: low-owned players, a risky captain |
| Head-to-head | P(my round score > my opponent's) | Favourite: cut variance and copy their picks. Underdog: add variance and pick differently |

Up to 3 teams per account means we can run **three objectives side by side** and compare them.

## Is "win each round" the way to win the league?

The intuition: with ~4 of 11 slots changeable each round, rounds are nearly independent, so maximising
each round's win probability should also maximise the league. That holds in one case: **H2H**, where
the league table literally counts rounds won. For **Classic** and **round prizes** it fails, for three
reasons:

1. **Winning a round ≠ scoring a lot.** In a large field, the round winner comes from the upper tail.
   Maximising P(round win) means taking risk (low-ownership players, high-variance captains) at a cost in
   expected points. Over ~38 rounds the season total is a sum: its standard deviation grows like √n,
   its mean like n, so **expected points dominate the season**. A team chasing round wins would
   lose points to a team built for the season.
2. **Rounds are linked through prices.** Price changes follow the score against 1.1 × price. Buying
   players before they rise grows team value, which buys more points later. The same asset logic as in
   Biwenger, with a formula behind it instead of a market. It matters most early in the season and is
   worth nothing at the end.
3. **4 transfers isn't a full reset.** 6–7 slots carry over, and the unlimited windows and double rounds
   are scheduled. Planning several rounds ahead (move order, saving moves for a double round) beats
   round-by-round greed. This is the core of FPL solvers.

So: **Classic → expected points over a horizon, with team value, and variance only as a late-season
lever. Round prizes → upper-tail objective, best run on a separate team. H2H → per-round win
probability against one known opponent.**

The size of the gap between the objectives is an empirical question: answer it with a backtest on past
seasons, not by argument.

## How the per-round objectives are solved

Haugh & Singal (2021, notes in `prior-art.md`) give the method for the per-round objectives.
P(beat a random benchmark) reduces to a series of mean–variance problems:

- **Round prize in a large field** (we can't expect to beat the top score): maximise
  `μ + λ·(w'Σw − 2·w'Cov(δ, G))`. Add variance, **measured relative to what the field owns**.
  Low-owned players raise it.
- **H2H** (the benchmark is one opponent's score): favourite → `μ − λσ²`, cut variance (pick the same
  players as the opponent); underdog → `μ + λσ²`.
- Pick λ by Monte-Carlo win probability.
- For round prizes, our 3 teams should be **diversified**, not copies. Their framework doesn't cover
  the season objective (multi-round, transfers, prices) or the in-round switches: those are ours.

This needs **ownership data** and a **covariance of player scores**, not only means.

## The in-round option (specific to this game)

Because a captain or starter can be switched between turns to a player who **hasn't played yet**:

- Score a squad by its **expected score under the best switching policy**, not the sum of expected
  scores. Players in later turns are worth more on the bench than their expected points suggest.
- The captain decision becomes an optimal stopping problem: captain an early player, and after his
  turn keep him if he scored above a threshold, otherwise switch to the best player still to play.
  The threshold falls out of the later players' score distributions.
- Benching a starter who already played is the same idea: his score halves, a later player's counts in
  full.

Akareps' optimizer already simulates this with correlated game margins (`prior-art.md`). For us
it's a feature to reuse or match, not the novelty.

## Assumptions to check

- Sponsored prize leagues, if any are open: their size and format change the objective (round prize
  in an N-team field, or a classic league).
- The joint distribution needs correlations: team-mates share possessions (negative correlation for
  usage, positive for pace and blowout minutes), and a blowout cuts starters' minutes. Treating players
  as independent misstates variance, which is exactly what the round-prize and H2H objectives depend
  on.
