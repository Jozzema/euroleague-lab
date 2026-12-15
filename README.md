# euroleague-lab

[![ci](https://github.com/Jozzema/euroleague-lab/actions/workflows/ci.yml/badge.svg)](https://github.com/Jozzema/euroleague-lab/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)
![DuckDB](https://img.shields.io/badge/warehouse-DuckDB-FFF000?logo=duckdb&logoColor=black)
![HiGHS MILP](https://img.shields.io/badge/optimiser-MILP%20(HiGHS)-4B8BBE)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![MIT](https://img.shields.io/badge/licence-MIT-green)](LICENSE)

**Data, models and an optimiser for the
[EuroLeague Fantasy Challenge](https://www.euroleaguebasketball.net/en/euroleague/news/euroleague-fantasy-challenge-returns-for-2026-27/).**

Most fantasy tools project points and pick the highest-scoring squad. This project asks a different
question first: *what is this team trying to win?* A season-long league, a prize for the best score of
the round and a head-to-head match each call for a different squad. So every team gets an explicit
objective, and the same engine (data, projections, one optimiser) serves all of them.

> **Status:** research, December 2026. Season 2026-27 is the testing ground: three teams, one per
> objective, are planned unattended before every deadline, in dry-run. The target is 2027-28.

## Highlights

| | |
|---|---|
| **Complete history** | Every EuroLeague box score, play-by-play and shot since 2007-08: 5,500 games, 2.7 M play-by-play events, 780 k shots, in a DuckDB warehouse rebuilt from a raw archive. |
| **The game, rebuilt** | Fantasy points rebuild *exactly* from the box score for 98.3% of player-games and 100% of coach-games; the price formula fits 95% of price changes. Data checks fail loudly if the game changes its rules. |
| **One optimiser, three objectives** | A mixed-integer program picks squad, formation, sixth man and captain under budget, position and club limits, for expected points, round-prize upside (Haugh & Singal's mean-variance against the field) or points plus price rises. |
| **In-round switching** | Between a matchday's turns, players who already played count at their real score and can only be kept or benched; the line-up is re-solved for the rest. |
| **Runs on its own** | GitHub Actions plans before every deadline, started on time by `pg_cron` in Supabase; each plan is journalled, and a notice lists the moves when they change ([a matchday, end to end](docs/technical-note.md#61-a-matchday-end-to-end)). |

## The three teams

| Team | Objective | What it does |
|---|---|---|
| **xP** | Expected points | Maximises projected points for the matchday: the season-long benchmark. |
| **Heat Check** | Win a round prize | Mean-variance relative to the field: rewards variance in players few others own, penalises it in popular ones. |
| **Buy Low** | Points plus team value | Adds expected price rises, priced at the budget's shadow value: credits gained now buy points later. |

The three squads share at most four players with each other, so the objectives are compared on
genuinely different teams. The reasoning, from "is winning each round the way to win the league?" to
the formulas, is in the [technical note](docs/technical-note.md) and [objectives](docs/objectives.md).

## How it fits together

```mermaid
flowchart LR
    EL["EuroLeague data API<br/>box scores · play-by-play · shots"] --> RAW[("Raw archive<br/>gzip, as received")]
    FG["Fantasy game<br/>prices · ownership · availability"] --> RAW
    RAW --> WH[("DuckDB warehouse<br/>rebuilt from scratch,<br/>checks must be empty")]
    WH --> PROJ["Projections<br/>mean · variance · price rise"]
    PROJ --> OPT["MILP optimiser<br/>one objective per team"]
    OPT --> J["Decision journal"]
    J --> N["Notice<br/>moves to apply"]
    CRON["pg_cron in Supabase"] -. starts on time .-> GA["GitHub Actions"]
    GA -. fetches .-> FG
    GA -. runs .-> OPT
```

## Quick start

```sh
uv venv -p 3.12 .venv && uv pip install -p .venv -e '.[dev]'
cp .env.example .env                                               # set EL_DATA_DIR (outside the repo)

python -m euroleague_lab.backfill --season E2025 --max-calls 1300   # resumable; stops on HTTP 429
python -m euroleague_lab.build                                     # warehouse; exit 1 if a check has rows
pytest -q
```

A season is ~400 games × 3 calls, 1.5 s apart: about 30 minutes. Data exists from E2007.

With your own fantasy-game session token in `.env` (the full walk-through, including the unattended
cloud runs, is in [docs/setup.md](docs/setup.md)):

```sh
python -m euroleague_lab.fantasy history     # past matchdays: prices, scores (GET only)
python -m euroleague_lab.fantasy snapshot    # ownership, availability, injuries as of now
python -m euroleague_lab.agent               # dry-run plans for the teams in EL_AGENT_TEAMS
python -m euroleague_lab.notice --out n.md   # the plans' moves as a message, if they changed
```

## Repository

```
src/euroleague_lab/
  fetch.py, backfill.py, archive.py   EuroLeague API client and raw archive (call budget, no retry on 429)
  fantasy.py                          fantasy-game reader (GET only)
  build.py, pir.py                    warehouse build; PIR from the box score
  squad.py                            the MILP: squad, line-up, captain, objectives, turn switching
  agent.py, notice.py                 dry-run planner, decision journal, notices
  sync.py, live.py                    cloud runs: Storage sync, turn locks
sql/duckdb/                           warehouse, one numbered idempotent file per table, plus checks
sql/supabase/                         the pg_cron scheduler
.github/workflows/                    CI, and the unattended fantasy runs
docs/                                 technical note, rules, objectives, data sources, prior art, roadmap
```

## Documentation

- [Setup](docs/setup.md): run it yourself, from the local archive to the always-on pipeline
- [Technical note](docs/technical-note.md): problem, data, models, decisions, validation, guardrails
- [Game rules](docs/game-rules.md): how the game works, each rule with its source and confidence
- [Objectives](docs/objectives.md): season total, round prizes and head-to-head, and why they differ
- [Data sources](docs/data-sources.md): the EuroLeague API as observed, and what's read from the game
- [Prior art](docs/prior-art.md): Haugh & Singal (2021) and the community projects
- [Roadmap](docs/roadmap.md): phases and where each one stands

## Principles

- **Observed beats documented.** Rules are claims until checked in the game; every check is dated.
- **Raw first.** Every response is archived as received; everything else is rebuilt from it.
- **Gentle with the APIs.** Pauses between calls, a call budget, never a retry on HTTP 429.
- **Tests test behaviour**, and new logic is mutation-checked: a test that can't fail doesn't count.
- **No raw data in the repo**, and no write access to the game in the code.

## Licence

MIT for the code. Third-party sources are cited where they are used (see [prior art](docs/prior-art.md)).

Not affiliated with, or endorsed by, EuroLeague Basketball or Dunkest.
