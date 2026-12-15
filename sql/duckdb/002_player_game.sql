-- needs: boxscore
-- One row per player per game, from the live box score (raw/boxscore/<season>/<game>.json.gz).
-- Includes players listed but not used (minutes 'DNP' -> 0 seconds).
create or replace table player_game as
with src as (
    select regexp_extract(filename, '(E\d{4})/(\d+)\.json\.gz$', ['season', 'game']) as k, Stats
    from read_json('{raw}/boxscore/*/*.json.gz', filename = true, union_by_name = true,
                   maximum_object_size = 67108864)
), team as (
    select k.season as season, k.game::int as game_code, generate_subscripts(Stats, 1) as team_idx,
           unnest(Stats) as t
    from src
), player as (
    select season, game_code, team_idx, t.Team as team_name, t.Coach as coach,
           unnest(t.PlayersStats) as p
    from team
)
select
    season, game_code,
    trim(p.Team)                 as team_code,
    team_name,
    team_idx = 1                 as is_home,
    coach,
    trim(p.Player_ID)            as player_id,
    p.Player                     as player_name,
    p.Dorsal                     as dorsal,
    p.IsStarter::int = 1         as is_starter,
    case when p.Minutes like '%:%'
         then split_part(p.Minutes, ':', 1)::int * 60 + split_part(p.Minutes, ':', 2)::int
         else 0 end              as seconds,
    p.Points::int                as pts,
    p.FieldGoalsMade2::int       as fg2m,  p.FieldGoalsAttempted2::int as fg2a,
    p.FieldGoalsMade3::int       as fg3m,  p.FieldGoalsAttempted3::int as fg3a,
    p.FreeThrowsMade::int        as ftm,   p.FreeThrowsAttempted::int  as fta,
    p.OffensiveRebounds::int     as oreb,  p.DefensiveRebounds::int    as dreb,
    p.TotalRebounds::int         as reb,
    p.Assistances::int           as ast,   p.Steals::int               as stl,
    p.Turnovers::int             as tov,
    p.BlocksFavour::int          as blk,   p.BlocksAgainst::int        as blk_against,
    p.FoulsCommited::int         as pf,    p.FoulsReceived::int        as fd,
    p.Plusminus::int             as plus_minus,
    p.Valuation::int             as pir,
    -- PIR rebuilt from the counting stats (src/euroleague_lab/pir.py); checked in 090_checks.sql
    (p.Points + p.TotalRebounds + p.Assistances + p.Steals + p.BlocksFavour + p.FoulsReceived
     - (p.FieldGoalsAttempted2 - p.FieldGoalsMade2) - (p.FieldGoalsAttempted3 - p.FieldGoalsMade3)
     - (p.FreeThrowsAttempted - p.FreeThrowsMade)
     - p.Turnovers - p.BlocksAgainst - p.FoulsCommited)::int as pir_rebuilt
from player;
