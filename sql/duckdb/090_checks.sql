-- needs: games, boxscore, shots
-- Consistency checks: each view should be empty. build.py reports any rows. Games listed in
-- source_issue for a check are skipped by that check.
create or replace macro known_issue(s, g, c) as
    exists (select 1 from source_issue i where i.season = s and i.game_code = g and i.check_name = c);

create or replace view check_pir_mismatch as
select season, game_code, player_name, pir, pir_rebuilt from player_game
where pir <> pir_rebuilt and not known_issue(season, game_code, 'check_pir_mismatch');

create or replace view check_box_score_vs_game as
select g.season, g.game_code, g.home_score, g.away_score, b.home_pts, b.away_pts
from game g
join (select season, game_code,
             sum(pts) filter (where is_home) as home_pts,
             sum(pts) filter (where not is_home) as away_pts
      from player_game group by all) b using (season, game_code)
where (g.home_score <> b.home_pts or g.away_score <> b.away_pts)
  and not known_issue(g.season, g.game_code, 'check_box_score_vs_game');

create or replace view check_played_without_box_score as
select g.season, g.game_code from game g
where g.played
  and g.season in (select distinct season from player_game)
  and not exists (select 1 from player_game p where p.season = g.season and p.game_code = g.game_code)
  and not known_issue(g.season, g.game_code, 'check_played_without_box_score');

-- Points from shots (field goals only) against the box score's field-goal points, per player.
create or replace view check_shots_vs_box_score as
select b.season, b.game_code, b.player_id, b.fg_pts, coalesce(s.shot_pts, 0) as shot_pts
from (select season, game_code, player_id, 2 * fg2m + 3 * fg3m as fg_pts from player_game) b
left join (select season, game_code, player_id, sum(points) as shot_pts from shot
           where is_fg and made group by all) s
  using (season, game_code, player_id)
where b.season in (select distinct season from shot)
  and (b.season, b.game_code) in (select distinct season, game_code from shot)
  and b.fg_pts <> coalesce(s.shot_pts, 0)
  and not known_issue(b.season, b.game_code, 'check_shots_vs_box_score');
