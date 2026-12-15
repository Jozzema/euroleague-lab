-- needs: fantasy_players, fantasy_trend, fantasy_schedule
-- Fantasy game tables (raw/fantasy_*/<season>/..., docs/data-sources.md).
-- History files are keyed by matchday id (<md>.json.gz); snapshots by matchday and UTC time
-- (<md>_<YYYYMMDDTHHMMSSZ>.json.gz).

-- One row per player per past matchday: the price and status the game shows for that matchday.
create or replace table fantasy_player_matchday as
with src as (
    select regexp_extract(filename, '(E\d{4})/(\d+)\.json\.gz$', ['season', 'md']) as k, unnest(data) as p
    from read_json('{raw}/fantasy_players/*/*.json.gz', filename = true, maximum_object_size = 67108864,
                   columns = {'data': 'STRUCT(id BIGINT, first_name VARCHAR, last_name VARCHAR, quotation DOUBLE, jersey VARCHAR, popularity DOUBLE, "position" STRUCT(id BIGINT, "name" VARCHAR), team STRUCT(id BIGINT, "name" VARCHAR, abbreviation VARCHAR, "position" VARCHAR), opponent STRUCT(id BIGINT, "name" VARCHAR, abbreviation VARCHAR), round STRUCT(id BIGINT, number BIGINT), is_injured BOOLEAN, probability_of_playing DOUBLE)[]'})
    where regexp_matches(filename, '/\d+\.json\.gz$')
)
select
    k.season as season,
    k.md::int as matchday_id,
    p.id::int as player_id,
    p.first_name, p.last_name,
    p.position.name as position,
    p.team.abbreviation as team,
    p.team.position = 'home' as is_home,
    p.opponent.abbreviation as opponent,
    p.round.number::int as turn,
    p.jersey,
    p.quotation as price,
    p.is_injured,
    p.probability_of_playing as p_play
from src;

-- Pre-deadline snapshots: ownership (share of teams holding the player), P(playing) and injuries as
-- the game showed them at taken_at. The API only serves today's values, so this is the only record.
create or replace table fantasy_snapshot as
with src as (
    select regexp_extract(filename, '(E\d{4})/(\d+)_(\d{8}T\d{6}Z)\.json\.gz$', ['season', 'md', 'ts']) as k,
           unnest(data) as p
    from read_json('{raw}/fantasy_players/*/*.json.gz', filename = true, maximum_object_size = 67108864,
                   columns = {'data': 'STRUCT(id BIGINT, quotation DOUBLE, popularity DOUBLE, is_injured BOOLEAN, probability_of_playing DOUBLE)[]'})
    where regexp_matches(filename, '/\d+_\d{8}T\d{6}Z\.json\.gz$')
)
select
    k.season as season,
    k.md::int as matchday_id,
    strptime(k.ts, '%Y%m%dT%H%M%SZ') as taken_at,
    p.id::int as player_id,
    p.quotation as price,
    p.popularity as ownership,
    p.is_injured,
    p.probability_of_playing as p_play
from src;

-- Fantasy points per player per matchday, from each player's latest trend file.
create or replace table fantasy_points as
with src as (
    select regexp_extract(filename, '(E\d{4})/(\d+)_md(\d+)\.json\.gz$', ['season', 'pid', 'as_of']) as k,
           unnest(data.trend) as t
    from read_json('{raw}/fantasy_trend/*/*.json.gz', filename = true,
                   columns = {'data': 'STRUCT(trend STRUCT(fantasy_pts DOUBLE, matchday STRUCT(id BIGINT, number BIGINT))[])'})
),
ranked as (
    select *, k.as_of::int as as_of_md, max(k.as_of::int) over (partition by k.season, k.pid) as latest_md from src
)
select
    k.season as season,
    t.matchday.id::int as matchday_id,
    t.matchday.number::int as matchday,
    k.pid::int as player_id,
    t.fantasy_pts as fantasy_pts
from ranked
where as_of_md = latest_md;

-- Matches per matchday and turn, with results once played.
create or replace table fantasy_match as
with src as (
    select regexp_extract(filename, '(E\d{4})/(\d+)\.json\.gz$', ['season', 'md']) as k, data
    from read_json('{raw}/fantasy_schedule/*/*.json.gz', filename = true,
                   columns = {'data': 'STRUCT(id BIGINT, number BIGINT, rounds STRUCT(id BIGINT, number BIGINT, matches STRUCT(id BIGINT, status VARCHAR, ot BOOLEAN, started_at VARCHAR, home_team STRUCT(abbreviation VARCHAR, score BIGINT), away_team STRUCT(abbreviation VARCHAR, score BIGINT))[])[])'})
    where regexp_matches(filename, '/\d+\.json\.gz$')
),
r as (select k, data.number as matchday, unnest(data.rounds) as rd from src),
m as (select k, matchday, rd.number as turn, unnest(rd.matches) as mt from r)
select
    k.season as season,
    k.md::int as matchday_id,
    matchday::int as matchday,
    turn::int as turn,
    mt.id::int as match_id,
    mt.status,
    mt.ot,
    mt.started_at::timestamptz as started_at,
    mt.home_team.abbreviation as home_team,
    mt.away_team.abbreviation as away_team,
    mt.home_team.score::int as home_score,
    mt.away_team.score::int as away_score
from m;

-- Fantasy team abbreviations against EuroLeague club codes (2026-27), read off matching fixtures and
-- scores; check_fantasy_match_vs_game guards it.
create or replace table fantasy_team_map (season varchar, fantasy_team varchar, club_code varchar);
insert into fantasy_team_map values
    ('E2026', 'ASV', 'ASV'), ('E2026', 'BAR', 'BAR'), ('E2026', 'BAY', 'MUN'), ('E2026', 'BJK', 'BES'),
    ('E2026', 'CZV', 'RED'), ('E2026', 'DUB', 'DUB'), ('E2026', 'EFS', 'IST'), ('E2026', 'FBT', 'ULK'),
    ('E2026', 'HTA', 'HTA'), ('E2026', 'KBA', 'BAS'), ('E2026', 'MIL', 'MIL'), ('E2026', 'MTA', 'TEL'),
    ('E2026', 'OLY', 'OLY'), ('E2026', 'PAO', 'PAN'), ('E2026', 'PAR', 'PAR'), ('E2026', 'PBB', 'PRS'),
    ('E2026', 'RMB', 'MAD'), ('E2026', 'VBC', 'PAM'), ('E2026', 'VIR', 'VIR'), ('E2026', 'ZAL', 'ZAL');

-- Surname key for matching across sources: accents, case, hyphens, dots and suffixes (Jr, II, IV...)
-- ignored. "HORTON TUCKER" = "Horton-Tucker", "BACOT JR." = "Bacot", "BALDWIN IV" = "Baldwin".
create or replace macro surname_key(s) as
    trim(regexp_replace(regexp_replace(upper(strip_accents(coalesce(s, ''))), '[-.]', ' ', 'g'),
                        '\s+(JR|SR|II|III|IV)\b|\s+', ' ', 'g'));

-- Fantasy scoring, rebuilt from the box score (docs/game-rules.md; verified on 2026-27 matchdays 1-16).
-- Player: PIR, plus 10% of |PIR| when his team wins (so a win turns -3 into -2.7, not -3.3).
create or replace macro fantasy_player_pts(pir, won) as
    round(case when won then pir + 0.1 * abs(pir) else pir end, 1)::double;
-- Head coach: by the final margin (overtime included), +10/+20/+25 for a win by 1-10/11-20/21+,
-- -5/-10/-20 for a loss by the same.
create or replace macro fantasy_coach_pts(margin) as
    case when margin > 20 then 25 when margin > 10 then 20 when margin > 0 then 10
         when margin >= -10 then -5 when margin >= -20 then -10 else -20 end;
