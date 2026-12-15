# Data sources

What we've **observed** from the data we read, with dates. What's observed here wins over any wrapper
or blog post. Raw data is never committed: every response is archived as received, outside the repo.

## EuroLeague data API (public, no login)

Observed 2026-12-11: 14 calls, 1.5 s apart, all HTTP 200, no rate-limit headers seen.

Two hosts. Season codes are `E<start year>` (2026-27 = `E2026`); game codes are 1..N within a season.

| Name | URL | Size | Contents |
|---|---|---|---|
| game (not archived; see game list) | `https://api-live.euroleague.net/v2/competitions/E/seasons/{season}/games/{game}` | ~2.5 KB | round, phase (`RS`…), dates (local and UTC), clubs, venue, referees, status, winner |
| game_stats | `…/games/{game}/stats` | ~45 KB | `local` / `road`: `coach`, `players[].stats` (camelCase box score incl. `valuation`, `timePlayed`, `startFive`), `team`, `total` |
| rounds | `…/seasons/{season}/rounds` | ~7 KB | `data[]`: round, phase, `minGameStartDate`, `maxGameStartDate` |
| boxscore | `https://live.euroleague.net/api/Boxscore?gamecode={game}&seasoncode={season}` | ~13 KB | `Stats[]` per team: `Coach`, `PlayersStats[]` (below), `tmr`, `totr`; `ByQuarter`, `EndOfQuarter`, `Referees`, `Attendance` |
| play_by_play | `…/api/PlaybyPlay?…` | ~145 KB | `FirstQuarter`…`ForthQuarter`, `ExtraTime`: events with `PLAYTYPE`, `PLAYER_ID`, `CODETEAM`, `MINUTE`, `MARKERTIME`, running score |
| shots | `…/api/Points?…` | ~50 KB | `Rows[]`: `ID_ACTION` (`2FGA`, `3FGM`…), `COORD_X`/`COORD_Y`, `ZONE`, `FASTBREAK`, `SECOND_CHANCE`, `POINTS_OFF_TURNOVER`, `CONSOLE` (clock) |

**Box-score player row** (`PlayersStats[]`): `Player_ID` (padded with spaces: strip it), `IsStarter`,
`IsPlaying`, `Team`, `Dorsal`, `Player` ("SURNAME, NAME"), `Minutes` ("33:21", or "DNP"), `Points`,
`FieldGoalsMade2/Attempted2`, `…3`, `FreeThrowsMade/Attempted`, `Offensive/Defensive/TotalRebounds`,
`Assistances`, `Steals`, `Turnovers`, `BlocksFavour`, `BlocksAgainst`, `FoulsCommited` (sic),
`FoulsReceived`, `Valuation` (= PIR), `Plusminus`.

**PIR rebuilds exactly** from the counting stats (`src/euroleague_lab/pir.py`): 24/24 players in
E2025 game 1, 23/23 in E2015 game 100.

**Missing data is HTTP 200 with an empty body**, not a 404 (live API). The archive logs it as
"empty" and doesn't refetch it (`--retry-empty` does).

**History (2026-12-11):** box scores, play-by-play and shots start in **E2007** (2007-08). E2000,
E2003, E2005 and E2006 answer empty. The seasons list (`/v2/competitions/E/seasons`) goes back to E2000.

**Game list** (`/v2/competitions/E/seasons/{season}/games`, ~600 KB raw / ~90 KB gzipped): every game
of the season with the same fields as the single-game endpoint, `played` and `phaseType` (`RS`, `TS`
top 16 in older seasons, `PI`, `PO`, `FF`). E2025: 402 games (380 RS, 3 PI, 16 PO, 3 FF). We archive the
list instead of calling the single-game endpoint per game.

**`winner` is not the game's winner:** in the E2025 list every game says `OLY` (the champion), even
games Olympiacos didn't play. `sql/duckdb/001_game.sql` takes the winner from the scores.

**Box-score home/away:** `Stats[0]` is the home team. Checked: box-score points add up to the game
list's scores in all 10 games archived so far.

**Backfill E2007–E2025 (2026-12-11/12):** about 15,100 calls, no errors, no empty answers, no 429.
Each season was checked after loading:

- PIR rebuilds exactly on every one of the 119,090 player rows (19 seasons, 5,122 games).
- Box-score points match the game list's scores in every game except one, listed below.
- Shot points match the box score in every game.

Shot codes vary by season. In E2008–E2014, made shots near the rim are `DUNK` or `LAYUPMD` and misses
`LAYUPATT`, besides `2FGM`/`2FGA`/`3FGM`… E2007 and E2015 onwards use only the `2FG`/`3FG`/`FT`
codes. The `shot` table keeps `action` as served and adds `is_fg`, `made` and `is_three`, which work
for every season.

Format changes:
- E2007: 24 teams in three groups of eight (168 regular-season games), a Top 16 in four groups of four
  (`TS`, 48 games), best-of-three playoffs (11 games);
- E2008–E2011: 24 teams in four groups (120 games), Top 16 in four groups of four (48 games);
- E2012–E2015: same regular season, Top 16 in two groups of eight (112 games);
- E2016–E2018: a 16-team regular season (240 games);
- E2019–E2024: 18 teams (306 games);
- E2025: 20 teams (380 games);
- the play-in starts in E2023.

Season gaps (`played = false`, no box score):
- **E2019:** COVID stopped the season after round 28. 252 games were played and 54 cancelled, with no
  playoffs or Final Four.
- **E2021:** the Russian clubs were removed mid-season, leaving 28 regular-season games unplayed.

**Known source problems** (`sql/duckdb/005_source_issue.sql`): games the checks flagged, confirmed by
hand against the other endpoints. The archive keeps the payloads as served; only the named check skips
these games, so a new problem still fails the build.

- **E2017 game 14 (KHI–ZAL, 85–77):** the box score is missing Thomas Robinson's row. He scored 19
  points and has 48 play-by-play events, so the box score adds up to 66, not 85.
- **E2018 game 21 (KHI–IST, 84–85):** the box score is an empty placeholder (teams "N/D", no players),
  and play-by-play and shots are empty too.

Models must treat both games as incomplete, not as zero points.

**Calendar 2026-27** (`rounds`, E2026): 38 regular-season rounds, Sep 2026 – Apr 18 2027. Double-round
weeks show up as **two separate rounds** in the same week (e.g. R17 Dec 14–16 and R18 Dec 17–20):
2–3, 5–6, 8–9, 12–13, 17–18, 22–23, 26–27, 30–31, 33–34, 36–37. R1 is listed as Sep 1–27 and R28 as
Feb 8–28 (around the international break): placeholders or real windows, not checked.

**Wrappers (reference only, not dependencies):** `py-euroleague` 0.2.1 is MIT, and gave us the
host names. `euroleague-api` (giasemidis) is **GPLv3**: don't copy from it.

**Terms:** no published terms of use found for these APIs (searched 2026-12-11). Treat as: personal,
non-commercial analysis; be gentle; don't republish raw data.

## Fantasy game data

The game runs on Dunkest's Fantaking platform and its web app reads JSON from it. Most of what we need
needs a logged-in session, so `python -m euroleague_lab.fantasy` reads it with **your own** session
token (`EL_FANTASY_TOKEN`), GET only, and stops on HTTP 401 and 429. Endpoint details, authentication
and anything that writes to the game are deliberately not documented here.

- **`snapshot`**: the game's config, the current matchday's players list and schedule, and injuries,
  keyed by UTC time. Ownership, P(playing) and injuries are only ever served as of now, so the
  snapshot runs before every deadline (`fantasy.yml`).
- **`history`**: each past matchday's players list and schedule, and every player's points trend. About
  400 calls for the first 16 matchdays of 2026-27; reruns only fetch what's new.

**Players list** (all ~365 players): id, names, price, average points, ownership (share of teams
holding him), position, club, opponent, the turn he plays in, injury flag and P(playing) (0, 0.5 or
1). For a past matchday the price is that matchday's, but ownership, injury and P(playing) are today's.

**Points trend:** fantasy points for every matchday so far (0 when he didn't play).

**Joining to the EuroLeague data:** the fantasy game uses its own club codes (`fantasy_team_map`:
EFS = IST, KBA = BAS, RMB = MAD, …) and player ids. Players match the box score by surname within club
and game (accents, hyphens and suffixes like Jr / IV ignored); shirt numbers are unreliable (reused,
sometimes outdated) and are only a fallback.
