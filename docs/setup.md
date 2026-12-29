# Setup: running it yourself

Three levels, each building on the previous one. You need Python 3.12 and
[uv](https://docs.astral.sh/uv/); level 3 also needs a GitHub fork and a free Supabase project.

| Level | What you get | Needs |
|---|---|---|
| 1. Local research | The EuroLeague archive, the warehouse, the tests | nothing but this repo |
| 2. Fantasy data and dry-run plans | Prices, ownership, projections, plans for your teams | a fantasy-game account |
| 3. Always on | Unattended runs before every deadline, notices by email | GitHub Actions, Supabase |

## 1. Local research

```sh
git clone https://github.com/Jozzema/euroleague-lab && cd euroleague-lab
uv venv -p 3.12 .venv && uv pip install -p .venv -e '.[dev]'
cp .env.example .env            # set EL_DATA_DIR: a folder outside the repo
.venv/bin/pytest -q

python -m euroleague_lab.backfill --season E2025 --max-calls 1300   # ~30 min a season, resumable
python -m euroleague_lab.build                                     # exit 1 if a data check has rows
```

The backfill pauses between calls and stops on HTTP 429; run it again later to resume. Please keep it
gentle: these are public APIs without published limits.

## 2. Fantasy data and dry-run plans

1. Log in to the EuroLeague Fantasy Challenge in a browser and put your own session token in `.env` as
   `EL_FANTASY_TOKEN` (quote it). It gives access to your account: never commit or share it.
2. Fetch the season so far, then the current state:
   ```sh
   python -m euroleague_lab.fantasy history     # ~400 calls the first time, only what's new after
   python -m euroleague_lab.fantasy snapshot
   python -m euroleague_lab.build
   ```
3. Plan. For a team you haven't created yet: `python -m euroleague_lab.agent --new xp --budget 100`
   (objectives `xp`, `heat`, `value`). For existing teams, list them with their objectives in `.env`:
   ```sh
   EL_AGENT_TEAMS=<team id>:xp,<team id>:heat,<team id>:value
   EL_AGENT_MODE=dry-run
   ```
   and run `python -m euroleague_lab.agent`. Your team ids appear in the web app's requests for your
   team (browser developer tools, Network tab). Plans are journalled under `EL_DATA_DIR/journal/agent/`; nothing is written to the game.

## 3. Always on

The cloud runs are described in the technical note, [6.1](technical-note.md#61-a-matchday-end-to-end).
To set them up on your fork:

**Supabase** (a new free project):

1. In the SQL editor, run [`sql/supabase/001_scheduler.sql`](../sql/supabase/001_scheduler.sql) after
   changing the owner/repo in `dispatch()` to your fork. It enables `pg_cron` and `pg_net`, creates the
   scheduler's tables and schedules `tick()` every five minutes. Daily times are in the `slot` table.
2. Create a GitHub fine-grained token with access to your fork only and the permission
   **Actions: read and write**, then store it in Vault from the SQL editor:
   ```sql
   select vault.create_secret('<the token>', 'github_dispatch_token');
   ```
3. In Storage, create a **private** bucket named `archive`.
4. Note the project URL and a secret (service) API key for the next step.

**GitHub** (your fork, Settings → Secrets and variables → Actions):

| Secret | Value |
|---|---|
| `EL_FANTASY_TOKEN` | your fantasy session token |
| `EL_AGENT_TEAMS` | `<team id>:xp,…` as in level 2 |
| `SUPABASE_URL`, `SUPABASE_SERVICE_KEY` | from the Supabase project |

| Variable | Value |
|---|---|
| `EL_LIVE` | `on`: the master switch; unset or anything else, nothing runs |
| `EL_AGENT_MODE` | `dry-run` (`off` skips planning) |
| `EL_PROJECTION` | `baseline` (default) or `model` (technical note 3.2; needs the EuroLeague box scores in the warehouse, falls back to the baseline without them). In the scheduled runs it is a repository variable; `model` also makes planning runs pull the recent box scores and fetch new ones |
| `EL_OUT` | optional: players to treat as out for one round, ahead of the game's injury flag, e.g. `R19: Zacharie Perrin, Kenan Kamenjas` (full names or unique surnames). Ignored in any other round, so it expires on its own; the notice names who it applied to and flags a name it can't find |

Then start a first run by hand: `gh workflow run fantasy.yml -f job=daily`. With an empty bucket it
fetches the season's history itself and uploads it. Check that the `turn_lock` table now lists the
current matchday's locks: from then on the scheduler starts the pre-lock runs on its own.

**Notices by email (optional).** Create a private repository with an issue titled "Fantasy plans", and
a fine-grained token with access to that repository only and **Issues: read and write**. Add the issue's
URL as the secret `EL_DESK_ISSUE` and the token as the secret `EL_DESK_TOKEN`, then watch the
repository (Watch → All activity) to get each notice by email. The notices start a new issue each
month ("Fantasy plans: January 2027"), opened by the month's first round, and the old one is linked
and closed; the secret only names the repository, so it never needs changing. Without them, the step is skipped.
Both are secrets because a public repository's run logs are public: the plans go only to the issue,
and the logs show one line per team.

**Fantasy tokens expire.** When a run fails with HTTP 401, log in again and update
`EL_FANTASY_TOKEN` (GitHub emails you about failed runs). To pause everything, set `EL_LIVE` to `off`.
