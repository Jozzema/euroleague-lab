"""Raw archive: every API response stored as received (gzipped), one file per call, plus a call log.

Layout under the data directory (EL_DATA_DIR):

    raw/<kind>/<season>/<game>.json.gz     per-game payloads (boxscore, pbp, shots, game)
    raw/games/<season>.json.gz             a season's game list
    raw/_fetch_log.jsonl                   one line per call: time, kind, key, url, status, bytes, sha256

Files are written atomically and never modified. A response that comes back empty (the live API
answers HTTP 200 with no body when it has no data) writes no file; the log records it as "empty".
"""

import gzip
import hashlib
import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path


class Archive:
    def __init__(self, root: Path):
        self.root = Path(root).expanduser()
        self.raw = self.root / "raw"
        self.log_path = self.raw / "_fetch_log.jsonl"

    def path(self, kind: str, season: str, game: int | None = None) -> Path:
        if game is None:
            return self.raw / kind / f"{season}.json.gz"
        return self.raw / kind / season / f"{game}.json.gz"

    def has(self, kind: str, season: str, game: int | None = None) -> bool:
        return self.path(kind, season, game).exists()

    def read(self, kind: str, season: str, game: int | None = None):
        with gzip.open(self.path(kind, season, game), "rb") as f:
            return json.load(f)

    def write(self, kind: str, season: str, game: int | None, content: bytes) -> Path:
        """Write atomically: a crash leaves either the whole file or none."""
        target = self.path(kind, season, game)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=target.parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as raw_f, gzip.GzipFile(fileobj=raw_f, mode="wb", mtime=0) as gz:
                gz.write(content)
            os.replace(tmp, target)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        return target

    def log(self, *, kind: str, key: str, url: str, status: str, http: int | None, content: bytes = b""):
        self.raw.mkdir(parents=True, exist_ok=True)
        entry = {
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
            "kind": kind,
            "key": key,
            "url": url,
            "status": status,
            "http": http,
            "bytes": len(content),
            "sha256": hashlib.sha256(content).hexdigest() if content else None,
        }
        with self.log_path.open("a") as f:
            f.write(json.dumps(entry) + "\n")

    def logged_empty(self) -> set[tuple[str, str]]:
        """(kind, key) pairs whose last logged call came back empty."""
        last: dict[tuple[str, str], str] = {}
        if self.log_path.exists():
            for line in self.log_path.read_text().splitlines():
                e = json.loads(line)
                last[(e["kind"], e["key"])] = e["status"]
        return {k for k, status in last.items() if status == "empty"}
