-- needs: fantasy_players, fantasy_trend, fantasy_schedule, games, boxscore
-- Fantasy points joined to the EuroLeague box score (needs both archives; skipped without them).

-- A player's fantasy points next to his box score for the same game. The two sources share no player
-- id: within the player's club and round (= the fantasy matchday number), match on surname_key, else
-- on shirt number, but only to a box-score row no fantasy player of that club matches by surname (a
-- number is reused when players come and go). match_by says which; null when neither found a row.
create or replace view fantasy_player_game as
with fp as (
    select f.season, f.matchday, f.player_id, f.fantasy_pts, pm.first_name, pm.last_name, pm.position,
           pm.team, pm.jersey, surname_key(pm.last_name) as skey, tm.club_code, g.game_code, g.home_code,
           g.home_score, g.away_score, g.winner_code
    from fantasy_points f
    join fantasy_player_matchday pm using (season, matchday_id, player_id)
    join fantasy_team_map tm on tm.season = f.season and tm.fantasy_team = pm.team
    join game g on g.season = f.season and g.round = f.matchday and g.phase = 'RS'
               and tm.club_code in (g.home_code, g.away_code)
),
el as (
    select pg.*, surname_key(split_part(pg.player_name, ',', 1)) as skey,
           exists (select 1 from fp where fp.season = pg.season and fp.game_code = pg.game_code
                   and fp.club_code = pg.team_code
                   and fp.skey = surname_key(split_part(pg.player_name, ',', 1))) as name_taken
    from player_game pg
    where pg.season in (select distinct season from fp)
),
cand as (
    select fp.*, el.player_id as el_player_id, el.player_name, el.seconds, el.pir,
           case when el.skey = fp.skey then 'name' when el.player_id is not null then 'jersey' end as match_by
    from fp
    left join el on el.season = fp.season and el.game_code = fp.game_code and el.team_code = fp.club_code
                and (el.skey = fp.skey or (el.dorsal = fp.jersey and not el.name_taken))
    qualify row_number() over (partition by fp.season, fp.matchday, fp.player_id
                               order by match_by = 'name' desc nulls last) = 1
)
select
    season, matchday, player_id, first_name, last_name, position, team, game_code,
    el_player_id, player_name, match_by, seconds, pir, fantasy_pts,
    winner_code = club_code as won,
    case when club_code = home_code then home_score - away_score else away_score - home_score end as margin
from cand;
