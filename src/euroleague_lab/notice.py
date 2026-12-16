"""Notices: the agent's latest plans as a short markdown message for a human to apply by hand.

    python -m euroleague_lab.notice --out notice.md     # writes the message, or an empty file
    python -m euroleague_lab.notice --record notice.md  # after posting: remember what was sent

A notice lists only actions that move points: transfers, a new captain, or a different set of the six
players who score in full (swapping the sixth man with a starter changes nothing). It is written only
when those actions differ from the last notice sent for the same matchday, so a quiet inbox means the
last plan still holds. The fingerprint of the actions rides along as a hidden comment and the sent
notices are archived (journal/notice), so a fresh cloud runner knows what was already said.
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
from euroleague_lab.live import latest_schedule, turn_locks

MADRID = ZoneInfo("Europe/Madrid")
MAX_AGE = timedelta(hours=3)  # older plans are stale: the run that made them is not this one
LABEL = {"xp": "xP", "heat": "Heat Check", "value": "Buy Low"}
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


def _value(e: dict) -> list[str]:
    """In a transfer window: the team's credits against its squad at today's prices."""
    if e.get("current_cost") is None or e.get("budget") is None:
        return []
    spare = round(e["budget"] - e["current_cost"], 1)
    return [f"- credits {e['budget']:g}; squad worth {e['current_cost']:g} at today's prices ({spare:+g})"]


def _team(e: dict) -> list[str]:
    label = LABEL.get(e["objective"], e["objective"])
    acts = actions(e)
    if "plan" not in e:
        return [f"**{label}**: no plan ({e.get('decision', 'unknown')})", ""]
    if not acts:
        done = e.get("scores")
        tail = f" Already scored: {', '.join(f'{k} {v:g}' for k, v in done.items())}." if done else ""
        head = f"**{label}**: nothing to do. The team as set is the plan.{tail}"
        return [head, *_between(e), *_value(e), ""]
    pl = e["plan"]
    n = len(acts.get("trades", []))
    head = f"**{label}**: "
    head += f"{n} transfer{'s' * (n != 1)} (of {e['trades_left']} left), " if n else "line-up only, "
    head += f"{e['gain_xp']:+.1f} projected points"
    lines = [head, ""]
    for t in e.get("trades", []):
        lines.append(
            f"- out **{t['out']}** ({t.get('out_price', '?')}) → in **{t['in']}** ({t.get('in_price', '?')})"
        )
    if n:
        lines.append(f"- credits: squad {pl['cost']} of {e['budget']}")
    else:
        lines += _value(e)
    was = (e.get("lineup") or {}).get("captain")
    lines.append(f"- captain **{pl['captain']}**" + (f" (now {was})" if "captain" in acts and was else ""))
    lines.append(f"- starters {', '.join(pl['starters'])}; sixth man {pl['sixth']}")
    lines.append(f"- bench {', '.join(pl['bench'])}; coach {pl['coach']}")
    if e.get("scores"):
        lines.append("- already scored: " + ", ".join(f"{k} {v:g}" for k, v in e["scores"].items()))
    lines += _between(e)
    if e.get("shared") is not None:
        lines.append(f"- players shared with the other two teams: {', '.join(map(str, e['shared']))}")
    return [*lines, ""]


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
    for e in entries:
        lines += _team(e)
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
    entries = latest_entries(root, now)
    schedule = latest_schedule(root)
    locks = turn_locks(schedule) if schedule else []
    text = render(entries, locks, last_fingerprint(root, entries[0]["matchday_id"]) if entries else None)
    args.out.write_text(text)
    print(f"notice: {'written' if text else 'nothing new'} ({len(entries)} plans)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
