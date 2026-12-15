-- needs: fantasy_players, fantasy_trend, fantasy_schedule, games, boxscore
-- Fantasy-game checks (see 090_checks.sql for the conventions).

-- Every played fantasy match has a EuroLeague game with the mapped clubs and the same score.
create or replace view check_fantasy_match_vs_game as
select f.season, f.matchday, f.match_id, f.home_team, f.away_team, f.home_score, f.away_score
from fantasy_match f
left join fantasy_team_map h on h.season = f.season and h.fantasy_team = f.home_team
left join fantasy_team_map a on a.season = f.season and a.fantasy_team = f.away_team
where f.status = 'played'
  and f.season in (select distinct season from game)
  and not exists (select 1 from game g where g.season = f.season and g.home_code = h.club_code
                  and g.away_code = a.club_code and g.home_score = f.home_score
                  and g.away_score = f.away_score);

-- Head-coach points rebuild exactly from the game margin.
create or replace view check_fantasy_coach_pts as
select season, matchday, team, margin, fantasy_pts, fantasy_coach_pts(margin) as rebuilt
from fantasy_player_game
where position = 'Head Coach' and fantasy_pts <> fantasy_coach_pts(margin);

-- Player points rebuild from PIR and the win bonus. Some rows are 1-2 PIR off (2026-27: ~1.7% of
-- player-games, 25 of 236 in matchday 14, spread over every game: box-score corrections the game
-- doesn't pick up, as far as we can tell; fantasy_pts_drift counts them). So a row fails only if no PIR
-- within 2 of the box score's explains it with the same rule, which any change to the rule would break.
create or replace view check_fantasy_player_pts as
select season, matchday, team, last_name, pir, won, fantasy_pts, fantasy_player_pts(pir, won) as rebuilt
from fantasy_player_game
where position <> 'Head Coach' and pir is not null
  and not list_has_any([fantasy_pts], [fantasy_player_pts(pir + k, won) for k in range(-2, 3)]);

create or replace view fantasy_pts_drift as
select season, matchday, count(*) as matched,
       count(*) filter (where fantasy_pts <> fantasy_player_pts(pir, won)) as n_off
from fantasy_player_game
where position <> 'Head Coach' and pir is not null
group by all;
