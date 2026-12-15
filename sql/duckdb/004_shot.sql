-- needs: shots
-- One row per shot attempt with court coordinates (raw/shots/<season>/<game>.json.gz).
-- action is kept as served; codes differ by season (in E2008-E2014 made shots near the rim are DUNK
-- or LAYUPMD and misses LAYUPATT, besides 2FGM / 2FGA...). is_fg, made and is_three don't depend on them.
create or replace table shot as
with src as (
    select regexp_extract(filename, '(E\d{4})/(\d+)\.json\.gz$', ['season', 'game']) as k,
           unnest(Rows) as r
    from read_json('{raw}/shots/*/*.json.gz', filename = true, maximum_object_size = 67108864,
                   columns = {'Rows': 'STRUCT(NUM_ANOT BIGINT, TEAM VARCHAR, ID_PLAYER VARCHAR, PLAYER VARCHAR, ID_ACTION VARCHAR, "ACTION" VARCHAR, POINTS BIGINT, COORD_X BIGINT, COORD_Y BIGINT, "ZONE" VARCHAR, FASTBREAK VARCHAR, SECOND_CHANCE VARCHAR, POINTS_OFF_TURNOVER VARCHAR, "MINUTE" BIGINT, CONSOLE VARCHAR, POINTS_A BIGINT, POINTS_B BIGINT, UTC VARCHAR)[]'})
)
select
    k.season as season, k.game::int as game_code,
    r.NUM_ANOT::int                 as play_no,
    trim(r.TEAM)                    as team_code,
    trim(r.ID_PLAYER)               as player_id,
    r.PLAYER                        as player_name,
    trim(r.ID_ACTION)               as action,
    r.POINTS::int                   as points,
    not starts_with(trim(r.ID_ACTION), 'FT') as is_fg,
    r.POINTS > 0                    as made,
    starts_with(trim(r.ID_ACTION), '3') as is_three,
    r.COORD_X::int                  as x,
    r.COORD_Y::int                  as y,
    trim(r.ZONE)                    as zone,
    r.FASTBREAK::int = 1            as fastbreak,
    r.SECOND_CHANCE::int = 1        as second_chance,
    r.POINTS_OFF_TURNOVER::int = 1  as off_turnover,
    r.MINUTE::int                   as minute,
    r.CONSOLE                       as clock
from src;
