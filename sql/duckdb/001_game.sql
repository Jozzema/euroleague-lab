-- needs: games
-- One row per game, from each season's game list (raw/games/<season>.json.gz).
-- The API's `winner` field is not the game's winner (every 2025-26 game says OLY, the champion):
-- the winner comes from the scores (docs/data-sources.md).
create or replace table game as
with src as (
    select regexp_extract(filename, '(E\d{4})\.json\.gz$', 1) as season, unnest(data) as d
    from read_json('{raw}/games/*.json.gz', filename = true, union_by_name = true,
                   maximum_object_size = 67108864)
)
select
    season,
    d.gameCode::int                   as game_code,
    d.round::int                      as round,
    d.phaseType.code                  as phase,
    d.played::boolean                 as played,
    d.utcDate::timestamptz            as utc_date,
    d."local".club.code               as home_code,
    d."local".club.name               as home_name,
    d.road.club.code                  as away_code,
    d.road.club.name                  as away_name,
    d."local".score::int              as home_score,
    d.road.score::int                 as away_score,
    case when not d.played then null
         when d."local".score > d.road.score then d."local".club.code
         else d.road.club.code end    as winner_code,
    d.isNeutralVenue::boolean         as neutral_venue
from src;
