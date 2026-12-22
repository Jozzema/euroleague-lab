# euroleague-lab: technical note

<p class="meta">December 2026 · Work in progress</p>

euroleague-lab builds teams for the official EuroLeague Fantasy Challenge. It archives every public
EuroLeague box score, play-by-play and shot since 2007-08, rebuilds the game's fantasy scores and price
changes from them exactly, and records the game's own state (prices, ownership, availability) before
each deadline. On top of that it is building player projections, a joint model of scores within a
round, and an optimiser that picks the squad, the starting five, the sixth man and the captain against
an explicit objective. Three teams, one per objective, are planned by an agent that runs unattended,
in dry-run.

Sections 1, 2 and the scoring rebuild in 3 and 5 describe what exists and has been checked. The rest
is the design for phases 3 to 6 of `roadmap.md`, marked as such.

## 1. Problem

The game (run on Dunkest's Fantaking platform) has these rules, as observed in the game on 12 December
2026 (`game-rules.md`):

- **Squad.** 10 players and 1 head coach: 4 guards, 4 forwards, 2 centres, at most 6 from one club,
  bought with a budget of 100 credits at the season start (a team created at matchday 17 got 104.8).
- **Line-up.** A starting five in one of five formations (G-F-C: 2-2-1, 2-1-2, 1-2-2, 1-3-1, 3-1-1), a
  sixth man and the coach count in full; the other 4 bench players count half. One starter is captain
  and scores double.
- **Rounds and turns.** Each EuroLeague round is one fantasy matchday (38 in the regular season). A
  matchday is split into turns, one per game day. Each turn locks one minute before its first tip-off.
  Between turns, starters, sixth man, formation and captain can be changed, **but only towards players
  who have not played yet**; a starter who has played can be benched and his score halves.
- **Transfers.** Up to 4 per matchday (the coach counts as one), unlimited in set windows.
- **Scoring.** For a player with Performance Index Rating $\text{PIR}_i$ in a game his club wins
  ($\text{won}_i = 1$) or loses:

  $$f_i = \text{PIR}_i + 0.1\,|\text{PIR}_i|\,\text{won}_i, \qquad f_i = 0 \text{ if he did not play.}$$

  The coach scores by his club's final margin $m$ (overtime included):

  $$c(m) = \begin{cases} 10, 20, 25 & m \in [1,10], [11,20], [21,\infty) \\ -5, -10, -20 & -m \in [1,10], [11,20], [21,\infty) \end{cases}$$

- **Prices.** After each matchday, for a player with price $p$ and score $f$:

  $$\Delta p = \operatorname{round}_{0.1}\!\left(\frac{f - 1.1\,p}{25}\right), \qquad \Delta p = -0.1 \text{ if he did not play}, \qquad p \ge 4.0,$$

  and $(f - p)/40$ for coaches. Prices are a deterministic function of scores, so a points forecast is
  also a price forecast, and team value can be planned.

**Matchday score.** With starters $S$ ($|S| = 5$), sixth man $x$, bench $B$ ($|B| = 4$), coach $h$ and
captain $k \in S$:

$$F = \sum_{i \in S} f_i + f_k + f_x + \tfrac{1}{2}\sum_{i \in B} f_i + c_h.$$

**Objective.** Different competitions reward different things (`objectives.md`). The engine is the
same; the objective is chosen per team:

| Competition | Objective |
|---|---|
| Classic league (season total) | maximise expected points over a horizon of matchdays, including the points that team value buys later |
| Round prize in a large field | maximise $P(F > \text{best score in the field})$: an upper-tail objective |
| Head-to-head | maximise $P(F > F_{\text{opp}})$ against one known opponent each matchday |

Over a season the total is a sum of about 38 matchday scores: its mean grows like $n$ and its spread
like $\sqrt n$, so **expected points dominate the season objective**. Chasing round wins costs expected
points, so the two are not the same problem.

## 2. Data layer

**Sources.**

- **EuroLeague public data** (no login): game list, box scores, play-by-play and shot charts for every
  game since 2007-08 (`data-sources.md`).
- **The fantasy game's data** (the same JSON the web app uses, behind a login): each matchday's
  players list (price, ownership, injury, probability of playing, turn), the schedule, injuries and each
  player's points trend. The token lives only in `.env`; the fetcher sends GET requests only and stops
  on HTTP 401.

**Storage.** Three layers:

1. **Raw archive.** Every response as received, gzipped, one file per call, with a call log. Never
   edited, kept outside the repository. 99 MB for E2007–E2026.
2. **Warehouse.** A DuckDB file rebuilt from scratch from the archive by numbered SQL files
   (`sql/duckdb/NNN_*.sql`), so every derived table can be recreated and every parser rerun. 50 MB.
   A SQL file whose raw inputs are missing is skipped (`-- needs:` header), so a checkout with only
   EuroLeague data still builds.
3. **Live** (planned): Supabase for what runs unattended, synced back into the archive.

| Table | Rows (13 Dec 2026) |
|---|---|
| `game` | 5,502 games, E2007–E2026 |
| `player_game` (box score) | 122,919 |
| `pbp_event` (play-by-play) | 2.70 M |
| `shot` | 781 k |
| `fantasy_player_matchday`, `fantasy_points`, `fantasy_snapshot` | 2026-27 so far |

**Fetching.** One call every 1.5 s, a call budget per run, resumable, and **no retry on HTTP 429**:
the run stops and is restarted later. The full backfill took about 14,000 calls with no errors.
Two source-data faults (E2017 round 14, E2018 round 21) are listed in `source_issue` and excluded from
the checks by name, not by loosening them.

**Snapshots and scheduling.** Ownership, probability of playing and injuries are only ever served as
of now, so they are recorded at 09:00 and 17:45 Madrid time and shortly before every turn locks; their
history is only what we record. The runs are GitHub Actions workflows on fresh machines:

- **Started on time by the database.** A `pg_cron` job in Supabase ticks every 5 minutes and starts the
  workflow for each daily slot (stored in Madrid time, so daylight saving needs no handling) and once
  per turn, up to 25 minutes before it locks. Each snapshot publishes the matchday's lock times (first
  tip-off minus one minute) for it. GitHub's own cron, which can start hours late, is only a fallback.
- **State in Storage.** A run pulls the fantasy files it needs (the latest points trend per player is
  enough) from Supabase Storage, fetches, builds the fantasy tables, plans, and pushes back what is
  new. With the projection model on (`EL_PROJECTION=model`) a planning run also pulls the box scores
  and game lists of the five most recent seasons (about 1,500 files, 6 MB: the four the model reads and
  one more, so the team ratings start where the full history puts them, within 0.1 points), and
  fetches the box scores of games played since. Files are immutable, so syncing only ever adds; the
  rest of the archive (older seasons, play-by-play, shots) and the warehouse stay local.

**Joining the two sources.** The game uses its own club codes (mapped in `fantasy_team_map`) and
player ids. A fantasy player is matched to a box-score row by normalised surname (accents, hyphens,
dots and suffixes like Jr or IV removed) within his club and game. Shirt numbers are reused and
sometimes outdated, so they are a fallback only for rows no name has claimed.

**Checks.** `check_*` views must be empty for the build to pass: PIR rebuilt from the box-score
components equals the published PIR; box-score points equal the game score; every player with minutes
has a box score; shots agree with the box score; fantasy matches agree with games; coach and player
fantasy points agree with the rebuild (Section 5).

## 3. Models

### 3.1 Scoring and prices (done)

The formulas in Section 1 are implemented as SQL macros (`fantasy_player_pts`, `fantasy_coach_pts`)
and checked against every 2026-27 fantasy score (Section 5). This turns 19 seasons of box scores into
fantasy scores, which is the training and backtest set for everything below.

### 3.2 Expected points (model v1 built and backtested; switch pending)

**Baseline.** The player's average over the last five matchdays times his probability of playing,
$\hat f_i = \bar f_i^{(5)} \cdot \pi_i$. It ignores the opponent, home court and minutes, and it is the
benchmark the model must beat.

**Model v1** (`projection.py`). A player's score is split into availability, minutes and a per-minute
rate, each with its own memory:

$$E[f_i] = \pi_i \cdot E[\text{min}_i] \cdot r_i \cdot a_{\text{opp}} \cdot h_{\text{home}} \cdot \big(1 + 0.1\,P(\text{won})\big)$$

- **Recency weighting.** A game's weight is $0.5^{\text{age}/H} \cdot d^{\,k}$, with the age counted in
  the player's team's games and $k$ the season boundaries crossed. There is no separate prior: last
  season is older data with less weight.
- $E[\text{min}_i]$ uses the games he played, half-life $H_m$.
- $r_i$ is PIR per minute, half-life $H_r$, shrunk towards the league's rate by $K$ pseudo-minutes: a
  player with few minutes stays near the average, one with many is close to his own rate.
- $a_{\text{opp}}$ is the PIR the opponent allows per game relative to the league (discounted, shrunk);
  $h$ is the league's PIR per minute at home or away relative to all.
- **Spread.** The variance of his game PIR around his expected PIR (expected minutes, so the swings in
  minutes count), shrunk towards the league's. With $\pi_i$, the variance of $f_i$ is
  $\pi\sigma^2 + \pi(1-\pi)\mu^2$.
- $\pi_i$ is the game's own probability of playing (0 if injured) times how often he plays when he is
  in the box score (discounted like minutes), because the game's flag says nothing of a coach's choices:
  a healthy player who sits out every game stays near 0. In backtests of past matchdays, where the
  flag isn't served, $\pi_i$ is the discounted share of matchdays played.

**Team ratings and coaches.** A margin rating per team (Elo-like): the expected margin is
$R_{\text{home}} - R_{\text{away}} + \text{edge}$. After each game both ratings move by $k$ times the
surprise, and each summer they shrink towards 0 by a carry factor. The margin is
$m \sim N(\mu, \sigma^2)$, which gives $P(\text{won})$ for the win bonus and the coach's points over
the six margin buckets of Section 1:

$$E[c] = \sum_{b} c_b \,P(m \in b).$$

A coach is modelled as his team's result, not as a person with his own record.

**Parameters, by sensitivity analysis** on 2023-24 to 2025-26 (106 regular-season rounds, 21,493
player-games, walk-forward). A joint grid of the four main parameters (960 combinations), then
one-at-a-time sweeps. The error surface is flat near the optimum, and each value is the middle of its
plateau rather than the single best point:

| Parameter | Plateau (RMSE within 0.005 of best) | Value |
|---|---|---|
| Half-life, minutes $H_m$ | 5–8 games | 6 |
| Half-life, PIR per minute $H_r$ | 50–200 games | 80 |
| Season-boundary discount $d$ | 0.2–0.3 | 0.3 |
| Shrinkage $K$ | 25–100 minutes | 50 |
| Opponent: half-life, shrinkage | 20–80 games; 5–20 games | 40; 10 |
| Ratings: $k$, summer carry | 0.05–0.08; 0.5–0.7 | 0.06; 0.6 |
| Margin spread $\sigma$ | observed error of the ratings: 11.5 points | 11.5 |

Last season counts for about a third of the same games this season ($d = 0.3$). The per-minute rate
has a long memory, minutes a short one: roles change fast, and skill slowly.

**Per-component rates** (points, rebounds, turnovers… with their own opponent effects) are left for
later; v1 uses one rate.

### 3.3 Joint distribution (designed)

The per-round objectives depend on variance, not only means, and players in the same game are
correlated: team-mates share possessions (negative), pace and blowouts move a whole team's minutes
(positive or negative), and the margin links the coach to his players. The plan is to simulate each
game: draw the margin, then each player's minutes and components conditional on it, which gives
samples of the vector $f$ with these correlations built in.

### 3.4 Ownership (designed)

For round prizes the benchmark is the field's score $G$, so the relevant variance is relative to what
the field owns. Ownership $o_i$ (share of teams holding $i$) is recorded twice a day; the field's
expected score is approximately $\sum_i o_i f_i$ adjusted for line-up shares.

## 4. Decision layer

### 4.1 Squad and line-up (baseline in use)

Squads are picked by an integer program over binary variables $x_i$ (in the squad) and $s_i$
(scores in full: starter or sixth man), with $\hat f_i$ from Section 3.2:

$$\max \sum_{i \notin H} \hat f_i\left(\tfrac{1}{2}x_i + \tfrac{1}{2}s_i\right) + \sum_{i \in H} \hat f_i\, x_i$$

subject to

- $\sum_i p_i x_i \le$ budget;
- 4 guards, 4 forwards, 2 centres and 1 coach ($H$) among the $x_i$;
- at most 6 per club;
- $s_i \le x_i$, $\sum_{i \notin H} s_i = 6$, at least one of each position among the $s_i$ (so the
  five starters fit a formation and the sixth man is anyone);
- the captain is the starter with the highest $\hat f_i$.

Solved with SciPy's MILP (HiGHS) in under a second for ~365 players (`squad.py`). With the current
squad and $\tau$ trades left, one more constraint plans transfers: $\sum_{i \in \text{current}} x_i \ge 11 - \tau$.

### 4.2 Season objective (designed)

Over a horizon of $T$ matchdays with at most 4 transfers each, choose squads $X_1, \dots, X_T$ to
maximise

$$\sum_{t=1}^{T} E\big[F_t(X_t)\big] + \lambda\, V_T, \qquad |X_t \setminus X_{t-1}| \le 4,$$

where $V_T$ is the team value at the horizon (worth points because it buys better players later) and
$\lambda$ falls to 0 at season end. Because prices follow scores deterministically (Section 1), $V_T$
follows from the same projections. This is the FPL-solver structure (multi-period MILP with transfer
constraints), adapted to the price rule and the unlimited windows.

**One-matchday version in use (the Buy Low team).** Each squad member adds $\kappa\,E[\Delta p_i]$ with
$E[\Delta p_i] = \pi_i(\mu_i^{\text{played}} - 1.1p_i)/25 - (1-\pi_i)\,0.1$, and $\kappa$ is the
budget's shadow price (points per extra credit per matchday, from re-solving 4.1 with 5 more credits,
0.94 at matchday 17) times a 10-matchday horizon (hand-set).

### 4.3 Per-round objectives (designed)

Haugh and Singal (2021, `prior-art.md`) reduce $P(\text{beat a benchmark})$ to a series of
mean–variance problems over the squad vector $w$:

- **Round prize:** $\max_w\; \mu'w + \lambda\big(w'\Sigma w - 2\,w'\operatorname{Cov}(f, G)\big)$:
  add variance, measured relative to what the field owns.
- **Head-to-head:** favourite $\mu'w - \lambda\, \operatorname{Var}(F - F_{\text{opp}})$, underdog
  $+\lambda$: a favourite copies the opponent's players, an underdog differs.
- $\lambda$ is chosen by the simulated win probability. Until that simulation exists, it comes from
  the normal approximation: winning means $F > b$, so $P = \Phi((\mu_F - b)/\sigma_F)$, and at the
  expected-points squad maximising it is to first order maximising $\mu_F + \lambda\sigma_F^2$ with
  $\lambda = (b - \mu_F)/(2\sigma_F^2)$. Taking $b = \mu_F + z\,\sigma_F$ gives $\lambda = z/(2\sigma_F)$;
  $z = 3.5$. Calibrated on the 2026-27 round rankings (rounds 4–16, walk-forward): the winner lands
  1.9 standard deviations above the baseline's expected score, but 3.7 above what its squad really
  scores, because the baseline overstates its squad (Section 5). Against an honest projection $z$ is
  about 3.5–3.7, so it stays. It is recalibrated when the model replaces the baseline
  ($\lambda \approx 0.05$ at matchday 17).
- With independent players and $\operatorname{Cov}(f_i, G) \approx o_i\sigma_i^2$ ($o_i$ the share of
  teams owning $i$), each player is worth $s\mu_i + \lambda\sigma_i^2(s^2 - 2so_i)$ in a slot of weight
  $s$, which the squad program of 4.1 takes directly (the Heat Check team).
- **The coach link** (measured 2026-12-22 on the EuroLeague box scores 2007–2026, regulars only).
  Teammates' scores barely move together (correlation 0.015): a big night for the club lifts all of
  them, but they share the shots, and the two cancel. What does move with the club's night is its
  coach, whose points come from the margin: each player's score correlates 0.27 with his own coach's
  and −0.27 with the opposing coach's (0.27 in the last five seasons too). Four players and their
  coach have 1.56 times the variance of the same five from different games; players of one club
  without the coach, 1.04 times. Tails are close to normal (2.7% of games beyond two standard
  deviations, against 2.3%). With the coach fixed the link is linear in the players
  ($2\lambda s\,\rho\,\sigma_i\sigma_c$ for a player of his club, minus that for one of the opponents),
  so Heat Check solves once per coach.
- **Choosing $\lambda$.** The planner tries 0, ¼, ½, ¾ and all of the first-order $\lambda$, each with
  every coach, and keeps the squad with the best odds of beating $b$ against the field:
  $\Phi\big((\mu - b)/\sqrt{\sigma^2_{\text{linked}} - 2\sum s_i o_i\sigma_i^2 + \sigma_G^2}\big)$, with
  $b = 230$ and $\sigma_G = 16$ (25th place in the Global ranking over rounds 4–18 of 2026-27: median
  and spread across rounds). In a walk-forward over those rounds (fresh squads, budget 104), today's
  first-order $\lambda$ gave up 7.7 expected points against xP for odds of 0.60% a round (xP: 0.48%).
  Half of it, with the coach link, gave 0.74% for 4.4 points; no variant reached 25th place in those
  15 rounds, as expected at those odds. Budget is the bigger lever: about one expected point per
  credit, so 12 credits more would multiply the odds by about 2.5.

### 4.4 In-round switching (partly built)

Because players can be swapped only towards those who have not played, a squad spread across turns
carries option value. The captain is an optimal stopping problem: captain an early-turn player and keep
him if his score $f_1$ beats the value of switching,

$$\text{keep if } f_1 \ge \tau = E\big[\max_{j \in \text{later}} f_j\big],$$

so the captain is worth $E[\max(f_1, \tau)]$, more than $E[f_1]$. Starters work the same way at half
weight. The squad is valued by its expected score under this policy, not the sum of expected scores.

**Built so far (December 2026): the switch itself.** When the game opens substitutions between turns,
the agent re-solves the line-up of its own 11 with the same optimiser and the team's objective. Who has
played is valued at his actual score with no variance left, and is constrained as the game rules say:
he can be benched but not promoted, and can stay captain but not become one. Scores come from the
game's points history. A player whose score is not there yet stays exactly where he is (in or out of
the six, captain or not), and the rest are still re-planned, so an injured starter who has yet to play is
benched all the same. Since a benched player keeps half his score, swapping a starter who scored $s$ for a
bench player $B$ still to play gains $\tfrac12(B - s)$: by expected points the swap pays when
$E[B] > s$. The decision stays with each team's objective (Heat Check's variance term makes it take
the long shots the other two pass on). The notice also prints $P(B > s)$ for each starter who has played,
with $B$ normal around his form if he plays and 0 if he doesn't. Valuing a squad by its switching option
before turn 1 (the threshold $\tau$ above) is not built yet.

## 5. Validation

**Scoring rebuild** (2026-27 matchdays 1–16, all matched player-games):

- **Players:** 3,718 of 3,784 (98.3%) rebuild exactly. The rest are within 2 PIR, most likely box-score
  corrections the game did not pick up (25 of them in matchday 14). `check_fantasy_player_pts` fails
  only when no PIR within ±2 explains the game's score.
- **Coaches:** 320 of 320 exact.
- **Prices:** "did not play" −0.1 in 1,018 of 1,018 cases; the formula for players who played is exact
  in 95.3% of changes and every miss is 0.1 low (cause not yet found); coaches 94%.

**Software.** Tests check behaviour: each run-level test feeds a fake API or synthetic raw files and
checks the warehouse or archive that results (for example: a 401 in the middle of a run stops it and
writes nothing; a re-run fetches only what is new; the fetcher never calls a write method). New logic
is mutation-checked: each deliberate bug in the fetcher (7) and the fantasy SQL (9) makes a test fail.

**Expected points (Section 3.2).** Walk-forward: for each round, parameters as of the round's first
tip-off, scored on every player who played.

| | RMSE | MAE | Spearman | bias | 80% interval |
|---|---|---|---|---|---|
| Tuning, 2023-24 to 2025-26: baseline | 8.38 | 6.32 | 0.45 | −1.5 | |
| Tuning, 2023-24 to 2025-26: model | **7.51** | **5.91** | **0.50** | +0.1 | 81% |
| Held out, 2026-27 rounds 6–16: baseline | 8.23 | 6.33 | 0.36 | −0.9 | |
| Held out, 2026-27 rounds 6–16: model | **7.65** | **6.08** | **0.40** | +0.2 | 81% |

The held-out set was used once, after the parameters were frozen. The ship rule was set before: better
on error and on the points the optimiser's squad really scores.

**Squads.** For each 2026-27 matchday from 4 to 16, a fresh expected-points squad (104 credits) from each
projection, and what it really scored:

| | expected | real |
|---|---|---|
| Baseline | 189.4 | 135.6 |
| Model | 143.8 | **138.1** |

The model's squads score 2.5 points more per matchday. The difference is noisy (standard deviation 30;
better in 6 of 13 matchdays), so the decisions are at least as good. The clearer gain is that the model
is **honest about its own squad**: the baseline overstates the squad it picks by 54 points a matchday,
because the optimiser picks hot five-game streaks and they regress. The model, with shrinkage and
long-memory rates, is off by 6. That matters for every decision that compares a plan with a threshold:
transfer gains, Heat Check's distance to the round winner (Section 4.3), and the between-turns odds.

**Planned.** CRPS and calibration by position; community projections as a second benchmark; the
per-round objectives judged by simulated against realised win rates.

## 6. Agents and guardrails

The agent (`agent.py`) plans three teams of its own, created for matchday 17 of 2026-27, one per
objective: expected points (xP), round-prize upside (Heat Check) and expected points plus price rises
(Buy Low). Before each deadline it reads the game, projects, optimises within the trades left and
writes a decision journal (inputs, chosen move, expected gain). Between turns it re-sets the line-up
with the scores already in. It does not write to the game: this repository contains no write path.

Guardrails:

- **Dry-run first.** It only journals what it would do; a human applies the moves by hand, prompted
  by a notice (6.1). The next run reads the team back, so the journal shows whether the plan was
  applied: a record of the model against the human's own calls before the agent writes anything.
- **Diversified.** Each team shares at most four players with each of the others, so the three
  objectives are tested on genuinely different squads. The teams are planned one after the other,
  xP, then Buy Low, then Heat Check, each against the squads already planned for the teams before
  it: xP keeps its own optimum, and a team that shares more than four comes down as fast as its
  transfers allow (each transfer can drop one shared player). If budget or positions don't allow
  that, it may at least not share more than now. In an unlimited window, the transfers count against
  the squad the window started with (the previous matchday's roster), so players bought earlier in
  the window can be swapped again for free. A backtest over rounds 4 to 18 of 2026-27 (2026-12-22)
  chose this: planned independently, xP and Buy Low shared 9.5 players on average; in this order,
  four, at a cost of about 4 expected points a round across the three teams, all of it outside xP.
- **Limits.** Within the game's rules only; a kill switch (`EL_AGENT_MODE`, and `EL_LIVE` for the
  cloud runs); the fetcher's call budget, pauses between calls and no retry on HTTP 429.

### 6.1 A matchday, end to end

Nothing runs on a laptop. A `pg_cron` job in Supabase ticks every five minutes and starts the GitHub
Actions workflow (`fantasy.yml`) at fixed times and before every lock; each run starts from an empty
machine, pulls the archive it needs from Supabase Storage and pushes back what it adds.

| When (Madrid time) | Run | What happens |
|---|---|---|
| 09:00 every day | `daily` | points history and snapshot; on a day a turn locks, also a plan for each team and a notice if the moves changed |
| 17:45 every day | `snapshot` | ownership, availability and injuries recorded; lock times refreshed |
| ~25 min before each turn locks | `prelock` | fresh snapshot and plans: the last chance to catch a late injury |
| between turns | `daily` / `prelock` | the line-up re-solved with the scores already in (4.4) |

```mermaid
sequenceDiagram
    participant Cron as pg_cron (Supabase)
    participant GA as GitHub Actions
    participant Game as Fantasy game
    participant Issue as Private issue
    participant Human
    Cron->>GA: start the workflow (daily slot or pre-lock)
    GA->>Game: read config, players, our teams (GET only)
    GA->>GA: build, project, optimise, journal
    GA->>Issue: comment, only if the moves changed
    Issue-->>Human: email and phone notification
    Human->>Game: apply the moves in the app
    GA->>Game: next run reads the teams back
```

**Only on lock days.** Plans and notices matter on the days a turn locks: a transfer window's last
day (the morning run and the pre-lock run) and the days between turns. On the other days the runs only
record points and snapshots: unlike a daily market, nothing between rounds needs a decision.

**The notice** (`notice.py`) opens with one table comparing the three teams on what each objective is
judged by, the squad as set against the plan: last round's points and rank in the Global ranking,
expected points, spread (Heat Check's with the coach link), a good day (the 90th percentile), Heat
Check's odds of a top-25 score (what it plays for), average ownership, expected value rise (what Buy Low plays
for), credits, formation and captain. Then, for each team with something to do, its squad now and
with the plan side by side, part by part, every player with his position and expected points:

```markdown
| | **xP** | **Heat Check** |
|---|---|---|
| Formation | 1-2-2 → **1-3-1** | **2-1-2** |
| Expected points | 133.1 → **156.4** (+23.4) | 141.6 → **146.5** (+4.9) |
| Spread (sd) | 32.8 → **30.2** | 33.5 → **33.3** |
| Good day (1 in 10) | 175 → **195** | 184 → **189** |

#### xP: 10 transfers, +23.4 expected points

| | Now | Plan | Points |
|---|---|---|---|
| Starters | Moses Wright (C) | Moses Wright (C) | 22.2 |
| | ~~Evan Fournier (G)~~ | **Justin Robinson (G)** 🆕 | 15.6 |
| Sixth man | ~~Kenan Kamenjas (C)~~ | **Aliou Diarra (C)** 🆕 | 18.3 |
```

Only what changes points counts as an action: transfers, a new captain, or a different set of the six
who score in full. Swapping the sixth man with a starter is not an action, since both score in full.
Between turns the table shows what each player already scored, and the odds behind each bench call.

**Silence means the plan holds.** Each notice carries a fingerprint of its actions (matchday, turn,
and each team's moves) and is archived once posted. A run posts only when the fingerprint differs from
the last one sent: the first plan of a matchday, a change (an injury, a new projection, the moves
having been applied) or a new turn. A failed post fails the step, so GitHub reports it, and is not
recorded, so the next run tries again.

**Why a GitHub issue.** It needs no mail server and no credential beyond a token that can only comment
on one private issue; GitHub delivers each comment by email and to its phone app; and the issue keeps
every notice in order, next to the run that produced it.

## 7. Limitations and future work

| Limitation | Proposed step |
|---|---|
| **Price formula 95%.** Misses are all 0.1 low. | Test rounding on unrounded prices and on the price before the previous change. |
| **Ownership history is short.** The game serves only today's value. | Keep the twice-daily snapshots; model ownership from price, form and past ownership. |
| **Independence.** The baseline treats players as independent. | Game-level simulation (Section 3.3). |
| **One season of fantasy data.** Rules can change between seasons. | Re-check the rebuild at the start of 2027-28; the checks fail loudly if anything moves. |
