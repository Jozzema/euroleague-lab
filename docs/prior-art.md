# Prior art

## Haugh & Singal (2021), *How to Play Fantasy Sports Strategically (and Win)*

Management Science 67(1):72–92, [doi:10.1287/mnsc.2019.3528](https://doi.org/10.1287/mnsc.2019.3528);
accepted manuscript on [Imperial's Spiral](https://spiral.imperial.ac.uk/entities/publication/b0515e1a-ac54-43e5-a9ed-2dfd04e55b71).
© the owners, no open licence: cite it, don't copy it into the repo. Notes from 2026-12-11.

**Setting:** daily fantasy (DFS) NFL contests in 2017. One round, a budget and position constraints,
choose a team `w`. No transfers, no carry-over. Payoffs are either **double-up** (the top half each
win the same) or **top-heavy** (prizes concentrated at the top).

**Main ideas:**

1. **Your score is compared with your opponents', and their scores are random too.** The objective is
   P(my score > the r-th best opponent score), where the opponents' scores depend on the players'
   performances and on **which players the opponents picked**. So the opponents' picks have to be
   modelled.
2. **Beating a random benchmark comes down to mean–variance** (after Morton et al. 2003). With
   `Y = my score − benchmark`:
   - if I can be ahead on average (`μ_Y > 0`): maximise `μ − λσ²`, i.e. cut variance (double-up);
   - if I can't (`μ_Y < 0` for every feasible team): maximise `μ + λσ²`, i.e. add variance (top-heavy,
     winning a big field).

   Each λ gives a binary quadratic program. Scan a grid of λ and keep the one with the best
   Monte-Carlo win probability.
3. **The variance that counts is relative to the field:**
   `σ²_Y = w'Σw + σ²_G − 2·w'Cov(δ, G)`. Owning popular players makes you move *with* the benchmark.
   Owning low-owned players makes you move *against* it, which is the variance a top-heavy contest
   rewards. Hence differentials, made precise.
4. **Opponents' picks:** Dirichlet-multinomial ownership per position, estimated by Dirichlet regression
   on features (price, expected points, recent form…), plus a copula for "stacking" (QB with his WR).
5. **Several entries:** for top-heavy, **diversify**: a greedy algorithm, justified because the
   objective is submodular, and by parimutuel betting results. For double-up, replicate the best team.
6. They note that basketball's lower variance should suit the approach better than NFL's. They also
   note that injury and lineup news arriving just before the deadline left value on the table:
   re-optimise late.

**What it means here:**

| Our case | Their framework |
|---|---|
| Round prize in the global or a big public league | Top-heavy / winner-takes-all, `μ_Y < 0` → add variance, against the field's ownership |
| Head-to-head, one opponent per round | Beating a single random benchmark: favourite → cut variance, underdog → add it |
| Small classic league, late season | Same logic with the leader's season total as the benchmark |
| Classic league, season total | **Not covered**: multi-round, transfers, prices. This needs the FPL-solver literature (multi-period MILP) |
| In-round captain and bench switches | **Not covered**: our own option-value model (`objectives.md`) |
| 3 teams per account | Multiple entries: diversify them for round prizes ("one prize per participant" makes overlap worthless) |

**Data it requires from us:**

- **Ownership per player** (the game likely shows a % picked): the `Cov(δ, G)` term and the
  opponent model depend on it. Phase 0 item.
- **A covariance matrix of player scores**, not just means: team-mates and opponents in the same game,
  blowouts. Also needed for H2H.
- **Late news:** injury reports and starting lineups before each turn. The turns give us more chances to
  use it than DFS had.

**Other references to read:** Hunter, Vielma & Zaman (2016), *Picking winners using integer
programming* (top-heavy DFS, variance constraints); Becker & Sun (2016) and Fry et al. (2007) on
season-long fantasy; FPL solver write-ups for multi-period transfer planning.

## Community projects (surveyed 2026-12-11)

We reuse code from these where it helps, **with credit**: a comment at the reuse site naming the
project, file and licence, and a line in `docs/credits.md` (to be written with the first MVP, together
with a short note on what this project adds and what it takes from others). Only from repos whose
licence allows it; for the others, read and learn, don't copy.

| Project | Licence | What it does | What we take / learn |
|---|---|---|---|
| [Akareps/euroleague-fantasy-optimizer](https://github.com/Akareps/euroleague-fantasy-optimizer) | MIT | E[PIR] = P(play) × minutes × per-minute rate by PIR component × context (rest, opponent vs position, pace), with empirical-Bayes shrinkage, usage shifts when team-mates are out, a return ramp after injury; blended with de-vigged bookmaker props; multi-round discounted value; transfer / full-rebuild MILP; mean-variance risk knob (independent players); **in-round turn simulation with correlated game margins** (~+8 pts in R1) | Reusable (MIT): rule encoding, component model structure, de-vig, turn simulator as a baseline. The in-round option is theirs first |
| [theopalios/el-fantasy-predictor](https://github.com/theopalios/el-fantasy-predictor) | none | Game model (margin, win prob, coach points), availability model, points model; MILP over the full rules; walk-forward backtests and a 4-season squad simulation; rules verified against the app's scores | Read only. Key facts: the fantasy game's useful endpoints are public (no login); the pre-deadline state (P(plays), projected lineups, ownership) is gone once the round starts, so snapshot it (they do it twice a day) |
| [Takfes/indie-euroleague](https://github.com/Takfes/indie-euroleague) | MIT | Pyomo + HiGHS single-round optimiser (squad, five, sixth man, bench, captain, trades) from a CSV of projections | Reusable: a reference MILP formulation |
| [SrdjanCoric/eurofantasyhoops](https://github.com/SrdjanCoric/eurofantasyhoops) | none | PIR per minute × projected minutes | Baseline to beat |
| [aleksasimic1/euroleague-pir-projections](https://github.com/aleksasimic1/euroleague-pir-projections) | not checked | Linear regression on season average, opponent, form, minutes | Baseline to beat |
| [Malteras/euroleague-fantasy](https://github.com/Malteras/euroleague-fantasy) | none | Personal round planner on FantaSheet data; keeps pre-deadline inputs and actuals per round to test its weights; run daily by a scheduled Claude task | The per-round record of inputs vs results (same idea as our decision journal) |
| [doulgeo/euroleague_fantasy_strategist](https://github.com/doulgeo/euroleague_fantasy_strategist), [papgeokon1/euroleague_fantasy_assistant](https://github.com/papgeokon1/euroleague_fantasy_assistant), [ioannidis-22/EuroleagueFantasy](https://github.com/ioannidis-22/EuroleagueFantasy) | none | Heuristic draft tool; AI squad assistant; advanced stats and price BUY/HOLD/SELL | — |
| [solioanalytics/open-fpl-solver](https://github.com/solioanalytics/open-fpl-solver) (ex sertalpbilal/FPL-Optimization-Tools) | Apache-2.0 | FPL multi-period MILP: transfers over a horizon, bench weights, penalties on unused money and free transfers | Reusable (with its NOTICE): multi-period transfer formulation |
| Websites: FantaSheet, PIRScout, Eurohoops tool, Dunkest, Rotowire, Basketball Sphere | — | Projections, prices, price-change estimates, picks | Sources for rules; projections to compare against |

**Where this leaves us.** Projections plus a single- or multi-round optimiser, and in-round turn
simulation, already exist (Akareps, theopalios). Not found anywhere:

1. **Opponent-aware objectives** (Haugh & Singal): variance relative to the field's ownership; separate
   objectives for round prizes, H2H and the season total; diversified teams across the 3 allowed.
2. **Explicit multi-round transfer planning with the price formula**, i.e. team value as a planned
   resource, not just a discount on future points.
3. **History depth**: box scores, play-by-play and shots since 2007-08; on-court lineups from
   play-by-play for minutes and team-mate correlations.
4. **Evidence**: behaviour-tested pipeline with data checks, a decision journal and shadow teams with a
   real track record.
