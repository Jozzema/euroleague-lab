# EuroLeague Fantasy Challenge — how the game works (2026-27)

The rules this project models, first collected from public sources (December 2026) and then checked
against the game itself. Each rule carries a confidence level:

- **confirmed**: observed in the game, or two independent sources agree, at least one current
- **likely**: one good source, or several that disagree on details
- **to verify**: conflicting, undated or single third-party source

**What we observe in the game wins over this page.** When something differs, the page is fixed and
the date noted. The scoring and price rules are rebuilt from data in
[Observed in the game](#observed-in-the-game-2026-12-12).

## Squad and budget

| Rule | Value | Confidence |
|---|---|---|
| Budget | 100 credits per team at season start; a team created at matchday 17 got **104.8** (observed 2026-12-12; see Credits under Transfers) | confirmed / observed |
| Squad | 10 players + 1 head coach | confirmed |
| Positions | 4 guards, 4 forwards, 2 centres | confirmed (builder slots, 2026-12-12) |
| Starting-five formations (G-F-C) | 2-2-1, 1-2-2, 2-1-2, 1-3-1, 3-1-1 | confirmed (the app offers all five, 2026-12-17) |
| Club limit | at most 6 players from one club | likely (FantaSheet, PIRScout) |
| Teams per account | up to 3 | confirmed (official, Fantaking); a team created mid-matchday has unlimited transfers in that matchday (observed 2026-12-13) |
| Ownership | not exclusive: any number of managers can own the same player | confirmed |

## Scoring

Players score their **PIR** (Performance Index Rating). It is calculated in regular time plus
overtime:

```
PIR = PTS + REB + AST + STL + BLK + fouls drawn
    − missed FG − missed FT − TOV − shots blocked − fouls committed
```

Fantaking's per-action table gives exactly this formula, and FantaSheet calls it "their real PIR":
**confirmed**. This matters because **we can rebuild every fantasy score from public box scores**,
including for past seasons.

| Slot | Share of score | Confidence |
|---|---|---|
| Starting five, sixth man, coach | 100% | confirmed |
| Remaining 4 bench players | 50% | confirmed |
| Captain (from the starting five) | ×2 | confirmed for now; an older official page said ×1.5 |

**Win bonus: to verify.** FantaSheet: a player gets "+10% of the absolute value [of his PIR] when his
team wins (20 → 22, −3 → −2.7)". Fantaking lists a "Team Win Bonus: +10% of fantasy score" but puts
it in the penalty column. The direction and the base must be checked against a real round score.

**Coach: likely** (FantaSheet only). By final margin:

| Margin | Win | Loss |
|---|---|---|
| 1–10 or OT | +10 | −5 |
| 11–20 | +20 | −10 |
| >20 | +25 | −20 |

The coach scores even if he is ejected or absent. Coach points are a function of the **game result
only**, so a win-probability / spread model gives them directly.

## Rounds and turns (in-round management)

- A round is split into **turns**: each turn is one day's block of games (e.g. T1 Tuesday, T2
  Wednesday… in a double round, Tuesday and Thursday/Friday). **confirmed**
- **Between turns** you can swap starters and bench, change the formation and change the captain,
  **but only to a player who hasn't played yet**. A starter who already played can be moved to the
  bench and his score halves. **confirmed** (Fantaking, official guidance)
- Consequence: a squad whose players are spread across turns carries **option value**. If an early
  captain scores badly, you can switch to a later one. If a starter does badly, you can bench him for a
  later player at the same position. See `objectives.md`.
- Between turns the agent reads each player's points so far from the game's points history; whether
  it fills in the current matchday between turns is to be checked after R17's turn 1 (15 Dec 2026).
  The config sets no automatic substitutions, so a benched starter who doesn't play is most likely not
  replaced. **to verify**
- **Double rounds** (two EuroLeague games in one week): the EuroLeague calendar lists them as **two
  separate rounds** in one week (R17 Dec 14–16, R18 Dec 17–20; `data-sources.md`). The unlimited-window
  dates above fall right after the second round of a double week (R6, R13, R18). So most likely each
  game is its own fantasy round, with a short transfer window between them. **confirmed** (each
  round is its own matchday, see below)

## Transfers

| Rule | Value | Confidence |
|---|---|---|
| Transfers per round | up to 4, coach counts as one | confirmed 2026-12-17: 3 players + the coach accepted in one window, a fifth refused outside an unlimited window |
| Window | between the end of a round and the first game of the next | confirmed |
| Changing your mind | saved transfers can be changed or undone again until the window locks | confirmed 2026-12-17; whether a reversed transfer still counts is to verify (open question 9) |
| Unlimited windows | set windows during the regular season; all of Play-in, Playoffs, Final Four | confirmed |
| Unlimited window dates | Fantaking (undated): after R6, R13, **R18 (Dec 19–22)**, R23, R28, R34 | likely 2026-27: R18 ends Dec 20 in the 2026-27 calendar |
| Chips, boosters, wildcards | none found | likely none |
| Credits | the team's credits are its unspent credits plus its squad's value at the current prices: players are sold and bought at their current price, and a price rise raises the credits | confirmed 2026-12-17: across the R17→R18 price update, two teams with unchanged squads gained exactly their squads' rise in value (+1.0, +1.1), unspent credits unchanged; and after real transfers in the R18 window, each team's credits left were exactly its credits minus the new squad's cost at current prices (0.7, 0.1, 0.5) |

## Prices

The official text only says prices update after each round based on performance against the
starting value. FantaSheet gives this formula. **Checked 2026-12-12** against 2026-27 price changes:
it holds for 94–95% of changes and the "didn't play" rule for all of them (see "Observed in the game"):

```
Δprice = (fantasy points − 1.1 × price) / 25        rounded to 0.1, halves up
         −0.1 if his team played and he didn't
         floor 4.0, no stated ceiling
coach:   Δprice = (points − price) / 40
```

- To hold his price, a player must score **1.1 × his price**: a 20-credit player needs 22.
- If the formula holds, **price changes are a deterministic function of the score**. A points model
  gives a price-change forecast for free, and team value becomes something we can plan.
- Fantaking's example: Vezenkov 20.5 → 22.0 (+1.5) needs ≈ 60 points, which fits the formula.

## Leagues and prizes

- **Global league:** prizes for the season's top 5 (top prize: a trip to the Final Four), a **prize
  for each round winner** (EuroLeague TV subscription + Final Four ticket draw), and a separate ranking
  for Play-in / Playoffs / Final Four. One prize per participant per competition. **confirmed** (2025-26
  winner articles; Fantaking's prizes page is dated 2027-28, probably updated ahead)
- **Private leagues:** by invitation code. **Public leagues:** open. Both use either **Classic** (total
  points) or **Head-to-Head** (H2H: at most 20 teams per the game config, observed 2026-12-12; older sources say 18; each round you play one opponent, round points
  decide; ties go to overall ranking, then starting-five points, then sign-up date; H2H schedule set 1 h
  before the first round; no joining after the start). **confirmed** (Fantaking)
- **Sponsored leagues with round prizes (e.g. Movistar):** none found in searches so far. **to verify**:
  look in the game's public league list.

## Observed in the game (2026-12-12)

From the game's public configuration and the app (`data-sources.md`):

- Classic squad: 11 = 5 starters + 5 bench + 1 head coach; 4 G / 4 F / 2 C; max 6 per club; captain
  ×2; up to 3 teams per user; no paid trades or extra credits. Draft leagues are a separate mode
  (13 players, no coach).
- **Each EuroLeague round is its own fantasy matchday** (38 matchdays). A matchday has `num_rounds`
  turns: R17 shows "T 1/2", turn 1 starting 2026-12-15 16:59 UTC, one minute before the first game
  (17:00). So the deadline is the first tip-off of the turn, minus a minute. Double-round weeks are
  two matchdays.

**Scoring, rebuilt from the box scores** (2026-27 matchdays 1–16, `sql/duckdb/010_fantasy.sql`, guarded
by `check_fantasy_*`):

- **Player = PIR, plus 10% of |PIR| if his team wins.** So a win turns 20 into 22 and −3 into −2.7 (not
  −3.3). 3,718 of 3,784 matched player-games (98.3%) rebuild exactly. The rest are 1–2 PIR off,
  probably box-score corrections the game doesn't pick up (25 of them in matchday 14, spread over all
  ten games). Players who don't play score 0.
- **Head coach by the final margin (overtime included):** win by 1–10 / 11–20 / 21+ = +10 / +20 / +25;
  loss by 1–10 / 11–20 / 21+ = −5 / −10 / −20. 320 of 320 coach-games exact.

**Prices** (from each matchday's players list, 15 changes per player):

- A player who didn't play: **−0.1** (1,018 of 1,018).
- A player who played: **Δ = (points − 1.1 × price) / 25, rounded half up to 0.1**: 95.3% exact; every
  miss is 0.1 lower than the real change (cause not found yet).
- Coach: **Δ = (points − price) / 40**, same rounding: 94% exact, misses also 0.1 low.
- Floor 4.0 (650 of 650 zero-point players at 4.0 stayed there).

**Ownership:** `popularity` in the players list is the share of all teams holding the player (sums
over the list to 4 G, 4 F, 2 C, 1 coach). The API serves only the current value, so the history is
only what our snapshots record.

## Open questions

0. ~~Ownership~~: global share per player, current value only (answered 2026-12-12). Per league:
   not yet seen.
1. ~~Win bonus~~: +10% of |PIR| (answered).
2. ~~Double rounds~~: each round is its own matchday (answered); window length between them not checked.
3. Price formula: 95% fits; the occasional 0.1 gap is open.
4. ~~Turn deadlines~~: one minute before the turn's first tip-off (answered).
5. League standings and other managers' teams: not read yet.
6. Unlimited windows for 2026-27, and what's coming up after R18.
7. Public leagues with prizes, and their entry rules.
8. The game's terms: automated access, and whether running 3 teams with different strategies is fine
   (it is allowed by the rules: "up to 3 teams").
9. Transfers: does the limit count every move, or only how the final squad differs from the one the
   window started with? (Sell A for B, save, then sell B for A: 2 used, or 0?)

## Sources

- Official: [Fantasy Challenge returns for 2026-27](https://www.euroleaguebasketball.net/en/euroleague/news/euroleague-fantasy-challenge-returns-for-2026-27/),
  [Rules, deadlines and tips](https://www.euroleaguebasketball.net/en/euroleague/news/euroleague-fantasy-challenge-rules-deadlines-tips/),
  [Prizes and rules (older)](https://www.euroleaguebasketball.net/euroleague/news/euroleague-fantasy-prizes-and-rules-en/),
  [Round 27 winner (2025-26)](https://www.euroleaguebasketball.net/es/euroleague/news/euroleague-fantasy-challenge-el2526-round-27-winner/)
- Rules site: [Fantaking gitbook](https://fantaking.gitbook.io/euroleague-fantasy-challenge-rules)
  (classic mode, scoring, prices, leagues, prizes)
- Third party: [FantaSheet rules](https://euroleague.fantasheet.com/guides/euroleague-fantasy-rules),
  [PIRScout rules](https://www.pirscout.com/en/guides/rules),
  [Dunkest 2026-27](https://www.dunkest.com/en/euroleague/news/fantasy-basketball/244469/euroleague-fantasy-2026-27-minutes-roles-and-schedule),
  [Basketball Sphere prices](https://basketballsphere.com/en/euroleague-fantasy-player-prices/)
