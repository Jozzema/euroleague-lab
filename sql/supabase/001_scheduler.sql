-- Scheduler: pg_cron in the database starts the GitHub Actions workflow on time (GitHub's own cron
-- can run hours late). Every 5 minutes tick() dispatches
--   * each daily slot once per Madrid day (slots are Madrid local times: no daylight-saving handling),
--   * a pre-lock run once per turn, PRELOCK_LEAD before the turn locks (locks published by the
--     snapshot job, euroleague_lab.live).
-- The GitHub token lives in Vault as 'github_dispatch_token' (fine-grained: this repo, Actions r/w).
-- Reproducing this elsewhere: change the owner/repo in dispatch() below (docs/setup.md).
-- Idempotent: safe to run again.

create extension if not exists pg_cron;
create extension if not exists pg_net;

create table if not exists turn_lock (
    matchday_id   int not null,
    matchday      int not null,
    turn          int not null,
    locks_at      timestamptz not null,
    dispatched_at timestamptz,
    primary key (matchday_id, turn)
);

create table if not exists slot (
    name     text primary key,
    job      text not null,         -- workflow input: snapshot | daily | prelock
    at_local time not null          -- Europe/Madrid
);

create table if not exists dispatch_log (
    at       timestamptz not null default now(),
    job      text not null,
    reason   text not null,
    request  bigint                 -- pg_net request id (net._http_response)
);

-- Daily slot runs, one row per slot per Madrid day.
create table if not exists slot_run (
    name text not null references slot (name),
    day  date not null,
    primary key (name, day)
);

-- Only the service role (the runners, this scheduler) touches these: RLS on, no policies.
alter table turn_lock enable row level security;
alter table slot enable row level security;
alter table dispatch_log enable row level security;
alter table slot_run enable row level security;
-- New projects don't expose tables to the Data API by default: the runners publish locks through it.
grant select, insert, update on turn_lock to service_role;

insert into slot (name, job, at_local) values
    ('morning', 'daily', '09:00'),
    ('evening', 'snapshot', '17:45')
on conflict (name) do update set job = excluded.job, at_local = excluded.at_local;

create or replace function dispatch(job text, reason text) returns void
language plpgsql security definer set search_path = public, extensions as $$
declare
    token text;
    req bigint;
begin
    select decrypted_secret into token from vault.decrypted_secrets where name = 'github_dispatch_token';
    if token is null then
        raise exception 'vault secret github_dispatch_token is missing';
    end if;
    select net.http_post(
        url := 'https://api.github.com/repos/Jozzema/euroleague-lab/actions/workflows/fantasy.yml/dispatches',
        headers := jsonb_build_object(
            'Authorization', 'Bearer ' || token,
            'Accept', 'application/vnd.github+json',
            'X-GitHub-Api-Version', '2022-11-28',
            'User-Agent', 'euroleague-lab-scheduler'),
        body := jsonb_build_object('ref', 'main', 'inputs', jsonb_build_object('job', job))
    ) into req;
    insert into dispatch_log (job, reason, request) values (job, reason, req);
end $$;

create or replace function tick() returns void
language plpgsql security definer set search_path = public, extensions as $$
declare
    madrid timestamp := now() at time zone 'Europe/Madrid';
    s record;
    l record;
begin
    -- Daily slots: due once the local time passes, within a 2-hour window (a late tick still runs).
    for s in
        select * from slot
        where madrid::time >= at_local and madrid::time < at_local + interval '2 hours'
          and not exists (select 1 from slot_run r where r.name = slot.name and r.day = madrid::date)
    loop
        insert into slot_run (name, day) values (s.name, madrid::date);
        perform dispatch(s.job, 'slot ' || s.name);
    end loop;

    -- Pre-lock: 25 to 0 minutes before each lock, once (a run takes about 5 minutes).
    for l in
        select * from turn_lock
        where dispatched_at is null
          and locks_at > now() and locks_at <= now() + interval '25 minutes'
        for update
    loop
        update turn_lock set dispatched_at = now()
        where matchday_id = l.matchday_id and turn = l.turn;
        perform dispatch('prelock', format('lock md %s turn %s at %s', l.matchday, l.turn, l.locks_at));
    end loop;
end $$;

-- Replace any previous schedule of the same name.
select cron.unschedule(jobid) from cron.job where jobname = 'euroleague-lab-tick';
select cron.schedule('euroleague-lab-tick', '*/5 * * * *', 'select public.tick()');
