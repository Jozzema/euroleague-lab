"""Post a notice to the desk: one issue per month, so no thread grows without end.

    python -m euroleague_lab.desk notice.md    # needs DESK_ISSUE (an issue URL) and GH_TOKEN

The notices go to the open issue titled "Fantasy plans" for the month of the notice's round. A round's
month is the month (Madrid) of its first lock, so every notice of a round lands in the same issue even
when its last turn falls in the next month. The first notice of a round in a new month opens
"Fantasy plans: <Month YYYY>" with the notice as its body, then links it from the old issue and closes
that one. An issue whose title names no month counts as the month it was opened.

DESK_ISSUE only tells which repository: the issue in it can be any of them. The repository is a
secret, so nothing printed here names it or an issue, and gh's own errors are not shown.
"""

import json
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from euroleague_lab.config import data_dir
from euroleague_lab.live import latest_schedule, turn_locks
from euroleague_lab.notice import MADRID, MARK

TITLE = "Fantasy plans"
MONTHS = ("January February March April May June July August September October November December").split()
ISSUE_URL = re.compile(r"github\.com/([^/\s]+/[^/\s]+)/issues/\d+")


class DeskError(RuntimeError):
    pass


def gh(*args: str) -> str:
    """Run gh; on failure say only which command failed (its output could name the repository)."""
    r = subprocess.run(["gh", *args], capture_output=True, text=True)
    if r.returncode:
        raise DeskError(f"gh {args[0]} {args[1] if len(args) > 1 else ''} failed ({r.returncode})")
    return r.stdout


def month_title(month: tuple[int, int]) -> str:
    return f"{TITLE}: {MONTHS[month[1] - 1]} {month[0]}"


def issue_month(issue: dict) -> tuple[int, int]:
    m = re.search(rf"({'|'.join(MONTHS)}) (\d{{4}})$", issue["title"])
    if m:
        return int(m.group(2)), MONTHS.index(m.group(1)) + 1
    opened = datetime.fromisoformat(issue["created_at"].replace("Z", "+00:00")).astimezone(MADRID)
    return opened.year, opened.month


def round_month(locks: list[dict], matchday_id: int | None, now: datetime) -> tuple[int, int]:
    """The month of the round's first lock (Madrid); the current month if the round isn't known."""
    times = [datetime.fromisoformat(r["locks_at"]) for r in locks if r["matchday_id"] == matchday_id]
    first = min(times) if times else now
    first = first.astimezone(MADRID)
    return first.year, first.month


def current_issue(repo: str, run=gh) -> dict | None:
    """The newest open notices issue (the newest wins if an earlier switch left two open)."""
    issues = json.loads(run("api", f"repos/{repo}/issues?state=open&per_page=100"))
    ours = [i for i in issues if "pull_request" not in i and i["title"].startswith(TITLE)]
    return max(ours, key=lambda i: i["number"], default=None)


def post(repo: str, notice: Path, month: tuple[int, int], run=gh) -> str:
    """Post the notice; returns what was done, in words that name no repository or issue."""
    issue = current_issue(repo, run)
    if issue and issue_month(issue) == month:
        run("issue", "comment", str(issue["number"]), "--repo", repo, "--body-file", str(notice))
        return "posted to this month's issue"
    url = run("issue", "create", "--repo", repo, "--title", month_title(month), "--body-file", str(notice))
    if not issue:
        return f"opened {month_title(month)}"
    new = url.strip().rsplit("/", 1)[-1]
    try:  # the notice is out: tidying the old issue must not fail the step and send it twice
        run("issue", "comment", str(issue["number"]), "--repo", repo, "--body", f"Continued in #{new}.")
        run("issue", "close", str(issue["number"]), "--repo", repo)
    except DeskError as e:
        return f"opened {month_title(month)}; the old issue is still open ({e})"
    return f"opened {month_title(month)} and closed last month's"


def main(argv=None, run=gh, now=None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("usage: python -m euroleague_lab.desk NOTICE.md", file=sys.stderr)
        return 2
    notice = Path(args[0])
    m = ISSUE_URL.search(os.environ.get("DESK_ISSUE", ""))
    if not m:
        print("desk: DESK_ISSUE is not an issue URL", file=sys.stderr)
        return 1
    repo = m.group(1)
    print(f"::add-mask::{repo}")  # GitHub masks the secret, not what is cut from it
    mark = MARK.search(notice.read_text())
    schedule = latest_schedule(data_dir())
    locks = turn_locks(schedule) if schedule else []
    month = round_month(locks, int(mark.group(1)) if mark else None, now or datetime.now(MADRID))
    try:
        print(f"desk: {post(repo, notice, month, run)}")
    except DeskError as e:
        print(f"desk: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
