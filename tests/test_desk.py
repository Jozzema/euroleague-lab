"""The desk: notices go to one issue per month, a round never splits between two, the old issue is
linked and closed, and nothing printed names the repository."""

import json
from datetime import datetime

import pytest

from euroleague_lab import desk
from euroleague_lab.notice import MADRID

REPO = "someone/private-desk"
DEC = datetime(2026, 12, 29, 12, tzinfo=MADRID)
URL = f"https://github.com/{REPO}/issues/1"
LOCKS = [  # R20 locks on 29 and 30 Dec, R21 on 6 Jan
    {"matchday_id": 1547, "matchday": 20, "turn": 1, "locks_at": "2026-12-29T17:44:00+00:00"},
    {"matchday_id": 1547, "matchday": 20, "turn": 2, "locks_at": "2026-12-30T17:29:00+00:00"},
    {"matchday_id": 1548, "matchday": 21, "turn": 1, "locks_at": "2027-01-06T17:44:00+00:00"},
]


class FakeGH:
    """gh against a repository of issues; `fail` makes the named subcommands fail."""

    def __init__(self, issues=(), fail=()):
        self.issues = {i["number"]: dict(i, state="open", comments=[]) for i in issues}
        self.fail, self.calls = set(fail), []

    def __call__(self, *args):
        self.calls.append(args)
        kind = " ".join(args[:2])
        if kind in self.fail:
            raise desk.DeskError(f"gh {kind} failed (1)")
        if args[0] == "api":
            assert args[1] == f"repos/{REPO}/issues?state=open&per_page=100"
            return json.dumps([i for i in self.issues.values() if i["state"] == "open"])
        if kind == "issue create":
            n = max(self.issues, default=0) + 1
            self.issues[n] = {
                "number": n,
                "title": args[args.index("--title") + 1],
                "state": "open",
                "created_at": "2027-01-02T08:00:00Z",
                "comments": [],
                "body": args[args.index("--body-file") + 1],
            }
            return f"https://github.com/{REPO}/issues/{n}\n"
        n = int(args[2])
        opt = dict(zip(args[3::2], args[4::2], strict=False))
        if kind == "issue comment":
            self.issues[n]["comments"].append(opt.get("--body-file") or opt["--body"])
        elif kind == "issue close":
            self.issues[n]["state"] = "closed"
        return ""


def first(title="Fantasy plans", created="2026-12-14T07:42:16Z", number=1):
    return {"number": number, "title": title, "created_at": created}


@pytest.fixture
def notice(tmp_path):
    def make(md_id=1548):
        f = tmp_path / "notice.md"
        f.write_text(f"### R\n\n<!-- notice {md_id} abcdef012345 -->\n")
        return f

    return make


def test_a_notice_in_the_same_month_goes_to_the_open_issue(notice):
    g = FakeGH([first()])
    f = notice(1547)
    assert desk.post(REPO, f, (2026, 12), g) == "posted to this month's issue"
    assert g.issues[1]["comments"] == [str(f)] and len(g.issues) == 1


def test_the_first_notice_of_a_new_month_opens_its_issue_and_closes_the_old(notice):
    g = FakeGH([first()])
    f = notice()
    assert "opened Fantasy plans: January 2027" in desk.post(REPO, f, (2027, 1), g)
    assert g.issues[2]["title"] == "Fantasy plans: January 2027" and g.issues[2]["body"] == str(f)
    assert g.issues[1]["comments"] == ["Continued in #2."] and g.issues[1]["state"] == "closed"


def test_then_the_new_issue_takes_the_month(notice):
    g = FakeGH([first()])
    desk.post(REPO, notice(), (2027, 1), g)
    desk.post(REPO, notice(), (2027, 1), g)
    assert len(g.issues) == 2 and len(g.issues[2]["comments"]) == 1


def test_a_month_in_the_title_beats_the_day_the_issue_was_opened(notice):
    g = FakeGH([first("Fantasy plans: January 2027", created="2026-12-31T22:00:00Z")])
    desk.post(REPO, notice(), (2027, 1), g)
    assert len(g.issues) == 1 and g.issues[1]["comments"]


def test_with_no_open_issue_one_is_opened(notice):
    g = FakeGH([first("Something else"), {**first(number=2), "pull_request": {}}])
    assert desk.post(REPO, notice(), (2027, 1), g) == "opened Fantasy plans: January 2027"
    assert g.issues[3]["title"] == "Fantasy plans: January 2027"


def test_the_newest_open_issue_wins(notice):
    g = FakeGH([first(), first("Fantasy plans: January 2027", number=5)])
    desk.post(REPO, notice(), (2027, 1), g)
    assert g.issues[5]["comments"] and not g.issues[1]["comments"] and len(g.issues) == 2


def test_failing_to_close_the_old_issue_does_not_fail_the_post(notice):
    g = FakeGH([first()], fail={"issue close"})
    assert "still open" in desk.post(REPO, notice(), (2027, 1), g)


def test_failing_to_post_fails(notice):
    with pytest.raises(desk.DeskError):
        desk.post(REPO, notice(), (2026, 12), FakeGH([first()], fail={"issue comment"}))
    with pytest.raises(desk.DeskError):
        desk.post(REPO, notice(), (2027, 1), FakeGH([first()], fail={"issue create"}))


def test_a_round_belongs_to_the_month_of_its_first_lock():
    jan = datetime(2027, 1, 2, tzinfo=MADRID)
    assert desk.round_month(LOCKS, 1547, jan) == (2026, 12)  # R20's last turn could run into January
    assert desk.round_month(LOCKS, 1548, jan) == (2027, 1)
    assert desk.round_month(LOCKS, 9999, jan) == (2027, 1)
    split = [
        {"matchday_id": 2, "locks_at": "2027-01-02T17:00:00+00:00"},
        {"matchday_id": 2, "locks_at": "2026-12-30T17:00:00+00:00"},
    ]
    assert desk.round_month(split, 2, jan) == (2026, 12)  # turn 2 in January stays with turn 1
    late = [{"matchday_id": 1, "locks_at": "2026-12-31T23:30:00+00:00"}]  # already January in Madrid
    assert desk.round_month(late, 1, jan) == (2027, 1)


def test_an_untitled_issue_counts_as_the_month_it_was_opened_in_madrid():
    assert desk.issue_month(first()) == (2026, 12)
    assert desk.issue_month(first(created="2026-12-31T23:30:00Z")) == (2027, 1)


def test_main_picks_the_month_from_the_round_and_names_no_repository(notice, monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("DESK_ISSUE", URL)
    monkeypatch.setenv("EL_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(desk, "latest_schedule", lambda root: {"stub": True})
    monkeypatch.setattr(desk, "turn_locks", lambda s: LOCKS)
    g = FakeGH([first()])
    assert desk.main([str(notice(1547))], run=g, now=datetime(2027, 1, 2, tzinfo=MADRID)) == 0
    assert len(g.issues) == 1  # R20, though it's January now
    assert desk.main([str(notice(1548))], run=g, now=datetime(2027, 1, 2, tzinfo=MADRID)) == 0
    assert len(g.issues) == 2
    out = capsys.readouterr()
    lines = [x for x in (out.out + out.err).splitlines() if not x.startswith("::add-mask::")]
    assert lines and not any(REPO in x or "private-desk" in x for x in lines)
    assert f"::add-mask::{REPO}" in out.out


def test_main_fails_on_a_post_error_without_naming_the_repository(notice, monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("DESK_ISSUE", URL)
    monkeypatch.setenv("EL_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(desk, "latest_schedule", lambda root: None)
    assert desk.main([str(notice())], run=FakeGH([first()], fail={"issue comment"}), now=DEC) == 1
    err = capsys.readouterr().err
    assert "failed" in err and REPO not in err


def test_main_needs_an_issue_url(notice, monkeypatch):
    monkeypatch.setenv("DESK_ISSUE", "not a url")
    assert desk.main([str(notice())], run=FakeGH()) == 1


def test_gh_errors_are_not_echoed(monkeypatch):
    class R:
        returncode, stdout, stderr = 1, "", f"HTTP 404 https://github.com/{REPO}"

    monkeypatch.setattr(desk.subprocess, "run", lambda *a, **k: R())
    with pytest.raises(desk.DeskError) as e:
        desk.gh("issue", "comment", "1", "--repo", REPO)
    assert REPO not in str(e.value)
