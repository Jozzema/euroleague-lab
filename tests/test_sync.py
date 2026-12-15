"""Sync only adds: it sends what the other side lacks, never overwrites, and moves only fantasy files
and the journal."""

from euroleague_lab import sync


class FakeStore:
    def __init__(self, files=None):
        self.files = dict(files or {})
        self.uploads = []

    def list(self, prefix):
        return {p for p in self.files if p.startswith(prefix.rstrip("/") + "/")}

    def upload(self, path, content):
        self.uploads.append(path)
        self.files.setdefault(path, content)

    def download(self, path):
        return self.files[path]


def write(root, path, content=b"x"):
    p = root / path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(content)


def test_push_sends_only_new_fantasy_and_journal_files(tmp_path):
    write(tmp_path, "raw/fantasy_players/E2026/1544_20261213T090000Z.json.gz")
    write(tmp_path, "raw/fantasy_players/E2026/1543.json.gz")
    write(tmp_path, "journal/agent/1544_agent_xp_x.json")
    write(tmp_path, "raw/boxscore/E2026/1.json.gz")  # EuroLeague archive: stays local
    write(tmp_path, "raw/fantasy_trend/E2026/1_md16.json.gz.tmp")  # unfinished write
    store = FakeStore({"raw/fantasy_players/E2026/1543.json.gz": b"old"})
    sent = sync.push(tmp_path, store)
    assert sent == [
        "journal/agent/1544_agent_xp_x.json",
        "raw/fantasy_players/E2026/1544_20261213T090000Z.json.gz",
    ]
    assert store.files["raw/fantasy_players/E2026/1543.json.gz"] == b"old"


def test_pull_fetches_missing_and_never_overwrites(tmp_path):
    write(tmp_path, "raw/fantasy_players/E2026/1543.json.gz", b"local")
    store = FakeStore(
        {
            "raw/fantasy_players/E2026/1543.json.gz": b"remote",
            "raw/fantasy_players/E2026/1544_20261213T090000Z.json.gz": b"new",
        }
    )
    got = sync.pull(tmp_path, store)
    assert got == ["raw/fantasy_players/E2026/1544_20261213T090000Z.json.gz"]
    assert (tmp_path / "raw/fantasy_players/E2026/1543.json.gz").read_bytes() == b"local"
    assert (tmp_path / got[0]).read_bytes() == b"new"


def test_pull_latest_trends_only(tmp_path):
    store = FakeStore(
        {
            "raw/fantasy_trend/E2026/7_md15.json.gz": b"a",
            "raw/fantasy_trend/E2026/6_md9.json.gz": b"e",  # "9" > "16" as text
            "raw/fantasy_trend/E2026/7_md16.json.gz": b"b",
            "raw/fantasy_trend/E2026/8_md16.json.gz": b"c",
            "raw/fantasy_config/E2026/x.json.gz": b"d",
        }
    )
    tag = sync.latest_trend_tag(store)
    assert tag == "_md16."
    got = sync.pull(tmp_path, store, tag)
    assert "raw/fantasy_trend/E2026/7_md15.json.gz" not in got
    assert {"raw/fantasy_trend/E2026/7_md16.json.gz", "raw/fantasy_config/E2026/x.json.gz"} <= set(got)


def test_round_trip_is_idempotent(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    write(a, "raw/fantasy_injuries/E2026/t1.json.gz")
    store = FakeStore()
    assert sync.push(a, store) and not sync.push(a, store)
    assert sync.pull(b, store) and not sync.pull(b, store)


def test_cloud_run_keeps_its_call_log(tmp_path):
    write(tmp_path, "raw/_fetch_log.jsonl", b'{"kind": "fantasy_config"}\n')
    store = FakeStore()
    sent = sync.push(tmp_path, store, run_tag="123-1")
    assert "logs/fetch/123-1.jsonl" in sent
    assert store.files["logs/fetch/123-1.jsonl"] == b'{"kind": "fantasy_config"}\n'
    assert not any(p.startswith("logs/") for p in sync.push(tmp_path, FakeStore()))  # local: no log
