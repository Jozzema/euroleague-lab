# Roadmap

Season 2026-27 is the testing ground; the target is a solid system for 2027-28. Status as of
December 2026.

| | Phase | Status |
|---|---|---|
| 0 | **Verify the game**: rules, deadlines, scoring and prices checked against the game itself | done |
| 1 | **Data**: EuroLeague box scores, play-by-play and shots since 2007-08; fantasy-game snapshots | done |
| 2 | **Rebuild the scores and prices** from box scores, checked against the game's own numbers | done |
| 3 | **Projection model**: availability × minutes × per-minute rate, priors from past seasons | next |
| 4 | **Opponent-aware layer**: score distributions, ownership, objectives per competition | in part |
| 5 | **Optimiser**: squad, line-up, captain, in-round switching, multi-round transfers | in part |
| 6 | **Live test**: three teams with different objectives, decisions journalled | running |
| 7 | **Write-up and dashboard**, with credits for what we reuse | planned |

## Where each phase stands

**0–2. Game and data.** Fantasy points rebuild exactly from the box score for 98.3% of player-games
and every coach-game; the price formula fits 95% of changes (`game-rules.md`). The warehouse holds
5,500 games since 2007-08 and is rebuilt from the raw archive with data checks that must come back
empty (`technical-note.md`, section 2).

**3. Projections.** In use: a five-matchday form baseline with availability from the game. Next: model
minutes and points per minute separately, start each player from his previous seasons and shrink
towards the current one as games come in, and backtest walk-forward against the baseline and the
community projections (`prior-art.md`). A player whose role changes mid-season (more minutes, a
higher rate per minute) is the case the baseline handles worst.

**4. Opponent-aware.** In use: a mean-variance objective relative to the field's ownership for round
prizes (Haugh & Singal), with per-player variances shrunk towards their position. Designed: correlated
scores within a game, an ownership forecast, and the head-to-head objective (`objectives.md`).

**5. Optimiser.** In use: one mixed-integer program for squad, formation, sixth man and captain under
budget, position and club limits, with three objectives (expected points, round-prize upside, expected
points plus price rises) and a cap on players shared across our teams. Between turns, it re-sets the
line-up with the scores already in. Designed: valuing a squad by its switching option before the first
turn, and transfer plans over several matchdays with the price formula.

**6. Live test.** Three teams, one per objective, since matchday 17 of 2026-27. The agent runs
unattended (GitHub Actions, started on time by a scheduler in Supabase), plans before every deadline
and journals what it would do. It does not write to the game: moves are applied by hand, and the
journal records whether they were.

**7. Write-up.** A results page once there is a track record, with `docs/credits.md`: what this
project adds and what it takes from others.

## Storage

- **Raw archive** (gzip files, outside the repo): every response as received, the permanent record.
  E2007 onwards is about 100 MB.
- **DuckDB warehouse**, rebuilt from the archive: analysis, model fitting and backtests.
- **Supabase** only for what runs unattended: the scheduler, lock times, and file storage the cloud
  runs sync through. Synced back, so the archive stays the complete history.
- Not all-Postgres: Postgres compresses JSON far less than gzip (play-by-play alone would be ~400 MB),
  and DuckDB is the better engine for the analysis.
