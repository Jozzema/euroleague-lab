-- needs: pbp
-- One row per play-by-play event (raw/pbp/<season>/<game>.json.gz). period: 1-4, 5 = all extra time
-- (the live API puts every overtime in one list). Team/player codes are space-padded upstream: trimmed.
-- The schema is explicit: an empty ExtraTime list can't be inferred and breaks the union.
create or replace table pbp_event as
with src as (
    select regexp_extract(filename, '(E\d{4})/(\d+)\.json\.gz$', ['season', 'game']) as k,
           FirstQuarter, SecondQuarter, ThirdQuarter, ForthQuarter, ExtraTime
    from read_json('{raw}/pbp/*/*.json.gz', filename = true, maximum_object_size = 67108864,
                   columns = {'FirstQuarter': 'STRUCT("TYPE" BIGINT, NUMBEROFPLAY BIGINT, CODETEAM VARCHAR, PLAYER_ID VARCHAR, PLAYTYPE VARCHAR, PLAYER VARCHAR, TEAM VARCHAR, DORSAL VARCHAR, "MINUTE" BIGINT, MARKERTIME VARCHAR, POINTS_A BIGINT, POINTS_B BIGINT, "COMMENT" VARCHAR, PLAYINFO VARCHAR)[]', 'SecondQuarter': 'STRUCT("TYPE" BIGINT, NUMBEROFPLAY BIGINT, CODETEAM VARCHAR, PLAYER_ID VARCHAR, PLAYTYPE VARCHAR, PLAYER VARCHAR, TEAM VARCHAR, DORSAL VARCHAR, "MINUTE" BIGINT, MARKERTIME VARCHAR, POINTS_A BIGINT, POINTS_B BIGINT, "COMMENT" VARCHAR, PLAYINFO VARCHAR)[]', 'ThirdQuarter': 'STRUCT("TYPE" BIGINT, NUMBEROFPLAY BIGINT, CODETEAM VARCHAR, PLAYER_ID VARCHAR, PLAYTYPE VARCHAR, PLAYER VARCHAR, TEAM VARCHAR, DORSAL VARCHAR, "MINUTE" BIGINT, MARKERTIME VARCHAR, POINTS_A BIGINT, POINTS_B BIGINT, "COMMENT" VARCHAR, PLAYINFO VARCHAR)[]', 'ForthQuarter': 'STRUCT("TYPE" BIGINT, NUMBEROFPLAY BIGINT, CODETEAM VARCHAR, PLAYER_ID VARCHAR, PLAYTYPE VARCHAR, PLAYER VARCHAR, TEAM VARCHAR, DORSAL VARCHAR, "MINUTE" BIGINT, MARKERTIME VARCHAR, POINTS_A BIGINT, POINTS_B BIGINT, "COMMENT" VARCHAR, PLAYINFO VARCHAR)[]', 'ExtraTime': 'STRUCT("TYPE" BIGINT, NUMBEROFPLAY BIGINT, CODETEAM VARCHAR, PLAYER_ID VARCHAR, PLAYTYPE VARCHAR, PLAYER VARCHAR, TEAM VARCHAR, DORSAL VARCHAR, "MINUTE" BIGINT, MARKERTIME VARCHAR, POINTS_A BIGINT, POINTS_B BIGINT, "COMMENT" VARCHAR, PLAYINFO VARCHAR)[]'})
), ev as (
              select k, 1 as period, unnest(FirstQuarter) as e from src
    union all select k, 2, unnest(SecondQuarter) from src
    union all select k, 3, unnest(ThirdQuarter) from src
    union all select k, 4, unnest(ForthQuarter) from src
    union all select k, 5, unnest(ExtraTime) from src
)
select
    k.season as season, k.game::int as game_code, period,
    e.NUMBEROFPLAY::int                 as play_no,
    nullif(trim(e.CODETEAM), '')        as team_code,
    nullif(trim(e.PLAYER_ID), '')       as player_id,
    e.PLAYER                            as player_name,
    trim(e.PLAYTYPE)                    as play_type,
    e.PLAYINFO                          as play_info,
    e.MINUTE::int                       as minute,
    nullif(e.MARKERTIME, '')            as clock,
    e.POINTS_A::int                     as score_home,
    e.POINTS_B::int                     as score_away
from ev;
