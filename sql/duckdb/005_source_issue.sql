-- Known problems in the source data, found by the checks and confirmed by hand against the other
-- endpoints (docs/data-sources.md). The raw archive keeps the payloads as served; the listed check skips
-- the game, so any new problem still fails the build. Models must treat these games as incomplete.
create or replace table source_issue (season varchar, game_code integer, check_name varchar, note varchar);
insert into source_issue values
    ('E2017', 14, 'check_box_score_vs_game',
     'KHI-ZAL: box score lacks Thomas Robinson (P008003, 19 pts); play-by-play has him and the 85-77 final'),
    ('E2018', 21, 'check_played_without_box_score',
     'KHI-IST (84-85): placeholder box score (N/D teams, no players), empty play-by-play and shots');
