"""Notices: the agent's latest plans as a short markdown message for a human to apply by hand.

    python -m euroleague_lab.notice --out notice.md     # writes the message, or an empty file
    python -m euroleague_lab.notice --record notice.md  # after posting: remember what was sent

A notice opens with one table comparing the three teams on what each objective is judged by (expected
points, spread, a good day, ownership, value rise, credits), then, for each team with something to
do, its squad now and with the plan side by side, every player with his position. It is sent only on a
day a turn locks, and only when its actions (transfers, a new captain, or a different set of the six
players who score in full; swapping the sixth man with a starter changes nothing) differ from the
last notice sent for the same matchday, so a quiet inbox means the last plan still holds. The
fingerprint of the actions rides along as a hidden comment and the sent notices are archived
(journal/notice), so a fresh cloud runner knows what was already said.
"""

import argparse
import hashlib
import json
import re
import shutil
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from euroleague_lab.config import data_dir
from euroleague_lab.live import latest_schedule, lock_day, turn_locks

MADRID = ZoneInfo("Europe/Madrid")
MAX_AGE = timedelta(hours=3)  # older plans are stale: the run that made them is not this one
LABEL = {"xp": "xP", "heat": "Heat Check", "value": "Buy Low"}
ORDER = ("xp", "value", "heat")  # the planning order (agent.PLAN_ORDER)
GOAL = {
    "xp": "most expected points",
    "heat": "best chance of a top round score",
    "value": "points plus squad value",
}
FORMATION = {27: "2-2-1", 28: "2-1-2", 29: "1-2-2", 30: "1-3-1", 31: "3-1-1"}  # the game's ids (squad.py)
GOOD_DAY = 1.2816  # standard deviations to the 90th percentile: a 1-in-10 good day
LEGEND = (
    "~~struck~~ leaves the squad · **bold** 🆕 joins · ↕ moves between court and bench · © captain · "
    "Points: the model's expected points this round, or what he already scored"
)
MARK = re.compile(r"<!-- notice (\d+) ([0-9a-f]+) -->")


def latest_entries(root: Path, now: datetime) -> list[dict]:
    """Each objective's newest plan for one of our teams, at most MAX_AGE old, all from the newest
    matchday among them."""
    newest: dict[str, dict] = {}
    for f in (root / "journal" / "agent").glob("*_agent_*.json"):
        e = json.loads(f.read_text())
        at = datetime.fromisoformat(e["at"])
        if now - at > MAX_AGE or at > now:
            continue
        key = e["objective"]
        if key not in newest or (e["matchday_id"], e["at"]) > (newest[key]["matchday_id"], newest[key]["at"]):
            newest[key] = e
    if not newest:
        return []
    md = max(e["matchday_id"] for e in newest.values())
    order = list(LABEL)
    return sorted(
        (e for e in newest.values() if e["matchday_id"] == md), key=lambda e: order.index(e["objective"])
    )


def actions(entry: dict) -> dict:
    """What a human would have to do to turn the team as set into the plan. Empty dict: nothing."""
    if "plan" not in entry:
        return {}
    pl, now = entry["plan"], entry.get("lineup") or {}
    out = {}
    if entry.get("trades"):
        out["trades"] = sorted((t["out"], t["in"]) for t in entry["trades"])
    if pl["captain"] != now.get("captain"):
        out["captain"] = pl["captain"]
    full = sorted([*pl["starters"], pl["sixth"]])
    if full != now.get("full"):
        out["full"] = full
    return out


def fingerprint(entries: list[dict]) -> str:
    acts = {e["objective"]: actions(e) for e in entries if "plan" in e}
    blob = (
        json.dumps([entries[0]["matchday_id"], entries[0].get("turn"), acts], sort_keys=True)
        if entries
        else ""
    )
    return hashlib.sha256(blob.encode()).hexdigest()[:12]


def last_fingerprint(root: Path, matchday_id: int) -> str | None:
    sent = sorted((root / "journal" / "notice").glob(f"{matchday_id}_*.md"))
    if not sent:
        return None
    m = MARK.search(sent[-1].read_text())
    return m.group(2) if m else None


def _when(ts: str) -> str:
    return datetime.fromisoformat(ts).astimezone(MADRID).strftime("%a %d %b %H:%M")


def _between(e: dict) -> list[str]:
    """Between turns: players left in place for lack of a score, and the odds behind each call."""
    lines = []
    if e.get("unscored"):
        lines.append(f"- no score yet for {', '.join(e['unscored'])}: left where they are")
    for o in e.get("odds", []):
        head, pct = f"- {o['player']} scored {o['scored']:g}", f"{o['chance']:.0%}"
        if o["benched"]:
            lines.append(f"{head}, to the bench: {o['vs']} {pct} to beat that")
        else:
            lines.append(f"{head}, stays: best bench option {o['vs']} {pct}")
    return lines


def _positions(e: dict) -> dict[str, str]:
    pos = dict((e.get("lineup") or {}).get("pos") or {})
    for key in ("keep", "plan"):
        pos |= {n: d["pos"] for n, d in ((e.get(key) or {}).get("detail") or {}).items()}
    return pos


def _formation(names: list[str], pos: dict[str, str]) -> str | None:
    if len(names) != 5 or any(n not in pos for n in names):
        return None
    return "-".join(str(sum(pos[n] == k for n in names)) for k in "GFC")


def _now_sections(e: dict) -> list[tuple[str, list[str]]]:
    """The squad as set in the game, by part: from the court positions when the journal has them."""
    lu, cur = e.get("lineup") or {}, [n for n in e.get("current") or [] if isinstance(n, str)]
    slots = lu.get("slots")
    if slots:
        part = lambda lo, hi: [n for n, cp in slots.items() if lo <= cp <= hi]  # noqa: E731
        return [
            ("Starters", part(1, 5)),
            ("Sixth man", part(6, 6)),
            ("Bench", part(7, 10)),
            ("Coach", part(11, 11)),
        ]
    pos = _positions(e)
    coach = [n for n in cur if pos.get(n) == "HC"] or cur[-1:]
    six = lu.get("full") or []
    return [
        ("On court", six),
        ("Bench", [n for n in cur if n not in six and n not in coach]),
        ("Coach", coach),
    ]


def _plan_sections(e: dict, grouped: bool) -> list[tuple[str, list[str]]]:
    pl = e["plan"]
    court = (
        [("On court", [*pl["starters"], pl["sixth"]])]
        if grouped
        else [
            ("Starters", list(pl["starters"])),
            ("Sixth man", [pl["sixth"]]),
        ]
    )
    return [*court, ("Bench", list(pl["bench"])), ("Coach", [pl["coach"]])]


def _roster_table(e: dict) -> list[str]:
    """Now and plan side by side, part by part: players in both first, then the rest paired up."""
    pl, pos = e["plan"], _positions(e)
    now = _now_sections(e)
    plan = dict(_plan_sections(e, grouped=now[0][0] == "On court"))
    now_part = {n: part for part, names in now for n in names}
    plan_part = {n: part for part, names in plan.items() for n in names}
    detail, scores = pl.get("detail") or {}, e.get("scores") or {}
    order = lambda n: ({"G": 0, "F": 1, "C": 2, "HC": 3}.get(pos.get(n), 4), n)  # noqa: E731
    tag = lambda n: f"{n} ({pos[n]})" if n in pos else n  # noqa: E731

    def left(n):
        if n not in plan_part:
            return f"~~{tag(n)}~~"
        return tag(n) + (" ↕" if plan_part[n] != now_part[n] else "")

    def right(n):
        if n not in now_part:
            cell = f"**{tag(n)}** 🆕"
        else:
            cell = tag(n) + (" ↕" if plan_part[n] != now_part[n] else "")
        return cell + (" ©" if n == pl["captain"] else "")

    def points(n):
        if n in scores:
            return f"{scores[n]:g} scored"
        return f"{detail[n]['xp']:.1f}" if n in detail else ""

    lines = ["| | Now | Plan | Points |", "|---|---|---|---|"]
    for part, names in now:
        mine, theirs = set(names), set(plan.get(part, []))
        both = sorted(mine & theirs, key=order)
        a, b = sorted(mine - theirs, key=order), sorted(theirs - mine, key=order)
        rows = [(n, n) for n in both] + [
            (a[i] if i < len(a) else None, b[i] if i < len(b) else None) for i in range(max(len(a), len(b)))
        ]
        for i, (x, y) in enumerate(rows):
            cells = [
                part if i == 0 else "",
                left(x) if x else "",
                right(y) if y else "",
                points(y) if y else "",
            ]
            lines.append(_row(cells))
    return lines


def _row(cells: list[str]) -> str:
    return "|" + "|".join(f" {c} " if c else " " for c in cells) + "|"


def _arrow(now, plan, fmt) -> str:
    if plan is None:
        return ""
    if now is None or fmt(now) == fmt(plan):
        return f"**{fmt(plan)}**"
    return f"{fmt(now)} → **{fmt(plan)}**"


def _shared(e: dict) -> str:
    """Players in common with each of our other teams' plans (older entries: a bare list)."""
    if e.get("shared_with"):
        return " · ".join(
            f"{LABEL.get(o, o)} {n}"
            for o, n in sorted(
                e["shared_with"].items(), key=lambda x: ORDER.index(x[0]) if x[0] in ORDER else 9
            )
        )
    shared = e.get("shared")
    return ", ".join(map(str, shared.values() if isinstance(shared, dict) else shared)) if shared else ""


def _summary(entries: list[dict]) -> list[str]:
    """One column per team: the numbers each objective is judged by, now and with the plan."""
    es = [e for e in entries if "plan" in e]

    def keep(e, k):
        return (e.get("keep") or {}).get(k)

    def sd(d):  # Heat Check's spread counts the coach link
        return None if d is None else d.get("sd_linked", d.get("sd"))

    def last(e):
        r = e.get("last_round")
        if not r:
            return ""
        pts = f"{r['pts']:g} pts, " if r.get("pts") is not None else ""
        return f"{pts}#{r['position']:,} of {r['of']:,} (top {r['position'] / r['of']:.1%})"

    def captain(e):
        pos, now = _positions(e), (e.get("lineup") or {}).get("captain")
        tag = lambda n: f"{n} ({pos[n]})" if n and n in pos else n  # noqa: E731
        return _arrow(tag(now), tag(e["plan"]["captain"]), str)

    def formation(e):
        pos, slots = _positions(e), (e.get("lineup") or {}).get("slots") or {}
        now = _formation([n for n, cp in slots.items() if 1 <= cp <= 5], pos) if slots else None
        if now is None and e.get("keep"):
            now = FORMATION.get(e["keep"].get("formation_id"))
        if now is not None and "full" not in actions(e):
            return f"**{now}**"  # the same six score in full: how the solver splits them changes nothing
        return _arrow(
            now, FORMATION.get(e["plan"].get("formation_id")) or _formation(e["plan"]["starters"], pos), str
        )

    def xp(e):
        plan, gain = e["plan"].get("xp"), e.get("gain_xp")
        if plan is None:
            return ""
        now = None if gain is None else plan - gain
        return _arrow(now, plan, lambda v: f"{v:.1f}") + (f" ({gain:+.1f})" if gain else "")

    def good_day(e):
        if e["plan"].get("xp") is None or e["plan"].get("sd") is None:
            return ""
        k = e.get("keep") or {}
        now = k["xp"] + GOOD_DAY * sd(k) if k.get("xp") is not None and sd(k) is not None else None
        return _arrow(now, e["plan"]["xp"] + GOOD_DAY * sd(e["plan"]), lambda v: f"{v:.0f}")

    def credits(e):
        if e.get("turn") or e.get("budget") is None or e["plan"].get("cost") is None:
            return ""
        cost, budget = e["plan"]["cost"], e["budget"]
        return f"{cost:.1f} of {budget:.1f} ({budget - cost:.1f} left)"

    def transfers(e):
        if e.get("turn"):
            return f"none (turn {e['turn']}: line-up only)"
        n = len(e.get("trades") or [])
        if e.get("window"):  # counted against the window's starting squad: swaps can undo earlier ones
            w = e["window"]
            return f"{n} swap{'s' if n != 1 else ''}; window {w['changes']} of {w['max']} after them"
        return f"{n} of {e.get('trades_left', '?')}"

    rows = [
        ("Goal", lambda e: GOAL.get(e["objective"], "")),
        ("Last round", last),
        ("Transfers", transfers),
        ("Formation", formation),
        ("Captain", captain),
        ("Expected points", xp),
        ("Spread (sd)", lambda e: _arrow(sd(e.get("keep")), sd(e["plan"]), lambda v: f"{v:.1f}")),
        ("Good day (1 in 10)", good_day),
        (
            "Odds of a top-25 score",
            lambda e: _arrow(keep(e, "odds"), e["plan"].get("odds"), lambda v: f"{v:.2%}"),
        ),
        (
            "Owned by (average)",
            lambda e: _arrow(keep(e, "own_mean"), e["plan"].get("own_mean"), lambda v: f"{v:.0%}"),
        ),
        (
            "Expected value rise",
            lambda e: _arrow(keep(e, "rise"), e["plan"].get("rise"), lambda v: f"{v:+.1f}"),
        ),
        ("Credits", credits),
        ("Shared with the others", _shared),
    ]
    out = [_row(["", *(f"**{LABEL.get(e['objective'], e['objective'])}**" for e in es)])]
    out.append("|---|" + "---|" * len(es))
    for label, f in rows:
        cells = [f(e) for e in es]
        if any(cells):
            out.append(_row([label, *cells]))
    return out


def _team(e: dict) -> list[str]:
    label = LABEL.get(e["objective"], e["objective"])
    if "plan" not in e:
        return [f"**{label}**: no plan ({e.get('decision', 'unknown')})", ""]
    acts = actions(e)
    extra = [*_between(e)]
    out = e.get("ruled_out") or {}
    if out.get("unknown"):
        extra.append(f"- EL_OUT: no player found for {', '.join(out['unknown'])}")
    if out.get("ignored"):
        extra.append(f"- {out['ignored']}")
    if not acts:
        return [
            f"#### {label}: nothing to do. The team as set is the plan.",
            "",
            *extra,
            *([""] if extra else []),
        ]
    n = len(acts.get("trades", []))
    head = f"#### {label}: " + (f"{n} transfer{'s' * (n != 1)}" if n else "line-up changes")
    head += f", {e['gain_xp']:+.1f} expected points" if e.get("gain_xp") is not None else ""
    return [head, "", *_roster_table(e), "", *extra, *([""] if extra else [])]


def render(entries: list[dict], locks: list[dict], previous: str | None) -> str:
    """The notice, or "" when there is no plan or its actions match the last notice."""
    if not any("plan" in e for e in entries):
        return ""
    fp = fingerprint(entries)
    if fp == previous:
        return ""
    md, md_id = entries[0]["matchday"], entries[0]["matchday_id"]
    title = f"### R{md}"
    turns = sorted((r for r in locks if r["matchday_id"] == md_id), key=lambda r: r["turn"])
    turn = entries[0].get("turn")
    if turn:
        title += f", turn {turn}: line-up changes only"
        lock = next((r for r in turns if r["turn"] == turn), None)
        title += f", lock {_when(lock['locks_at'])} (Madrid)" if lock else ""
    elif turns:
        title += f": transfers lock {_when(turns[0]['locks_at'])} (Madrid)"
    newest = max(e["at"] for e in entries)
    lines = [
        title,
        "",
        f"Plans from {_when(newest)}." + (" **Changed since the last notice.**" if previous else ""),
        "",
    ]
    ruled = sorted({n for e in entries for n in (e.get("ruled_out") or {}).get("out", [])})
    if ruled:
        lines += [f"Treated as out (EL_OUT): {', '.join(ruled)}.", ""]
    lines += [*_summary(entries), ""]
    for e in entries:
        lines += _team(e)
    if any("plan" in e and actions(e) for e in entries):
        lines += [LEGEND, ""]
    if len(turns) > 1:
        lines.append("Turn locks: " + "; ".join(f"turn {r['turn']} {_when(r['locks_at'])}" for r in turns))
        lines.append("")
    lines.append(f"<!-- notice {md_id} {fp} -->")
    return "\n".join(lines) + "\n"


def record(root: Path, notice: Path, now: datetime) -> Path | None:
    m = MARK.search(notice.read_text()) if notice.exists() else None
    if not m:
        return None
    dest = root / "journal" / "notice" / f"{m.group(1)}_{now.astimezone(UTC):%Y%m%dT%H%M%SZ}.md"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(notice, dest)
    return dest


def notice_text(root: Path, now: datetime) -> tuple[str, str]:
    """The notice to send now, and why it is (or isn't) one. Only on a day a turn locks: between rounds
    there's no market to follow, so the plans can wait for the window's last day."""
    entries = latest_entries(root, now)
    schedule = latest_schedule(root)
    locks = turn_locks(schedule) if schedule else []
    if entries and not lock_day([r for r in locks if r["matchday_id"] == entries[0]["matchday_id"]], now):
        return "", "not a lock day"
    text = render(entries, locks, last_fingerprint(root, entries[0]["matchday_id"]) if entries else None)
    return text, f"{'written' if text else 'nothing new'} ({len(entries)} plans)"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--out", type=Path, help="write the notice (empty file: nothing to send)")
    g.add_argument("--record", type=Path, help="archive a notice that was sent")
    args = ap.parse_args(argv)
    root, now = data_dir(), datetime.now(UTC)
    if args.record:
        dest = record(root, args.record, now)
        print(f"notice: recorded {dest.name}" if dest else "notice: nothing to record")
        return 0
    text, why = notice_text(root, now)
    args.out.write_text(text)
    print(f"notice: {why}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
