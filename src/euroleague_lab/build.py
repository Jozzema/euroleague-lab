"""Rebuild the DuckDB warehouse from the raw archive: python -m euroleague_lab.build

Runs sql/duckdb/NNN_*.sql in order with {raw} set to the archive, into a fresh file that replaces
<data dir>/warehouse.duckdb only if the whole build succeeds. Deleting the warehouse loses nothing.
Exit 1 if any check_* view has rows.

A SQL file may start with `-- needs: <kind>, <kind>` (raw/<kind>/ directories); it is skipped, with a
notice, when any of them has no files yet (a clone without fantasy-game data, or a cloud runner with
only the fantasy files).
"""

import sys
from pathlib import Path

import duckdb

from euroleague_lab.config import data_dir

SQL_DIR = Path(__file__).resolve().parents[2] / "sql" / "duckdb"
CHECK_VIEWS = (
    "select view_name from duckdb_views() where not internal and starts_with(view_name, 'check_') order by 1"
)


def missing_inputs(sql_file: Path, raw: Path) -> list[str]:
    """Raw kinds a SQL file declares with `-- needs:` that have no archived files."""
    needs = []
    for line in sql_file.read_text().splitlines():
        if line.startswith("-- needs:"):
            needs += [k.strip() for k in line.removeprefix("-- needs:").split(",") if k.strip()]
    return [k for k in needs if not any((raw / k).rglob("*.json.gz"))]


def build(root: Path, sql_dir: Path = SQL_DIR) -> dict[str, int]:
    """Build and return {check view: row count}."""
    root = Path(root)
    target, tmp = root / "warehouse.duckdb", root / "warehouse.duckdb.building"
    tmp.unlink(missing_ok=True)
    raw = (root / "raw").as_posix().replace("'", "''")
    con = duckdb.connect(str(tmp))
    try:
        for f in sorted(sql_dir.glob("*.sql")):
            if not missing_inputs(f, root / "raw"):
                con.execute(f.read_text().replace("{raw}", raw))
        views = [r[0] for r in con.sql(CHECK_VIEWS).fetchall()]
        checks = {v: con.sql(f"select count(*) from {v}").fetchone()[0] for v in views}
        con.close()
    except BaseException:
        con.close()
        tmp.unlink(missing_ok=True)
        raise
    tmp.replace(target)
    return checks


def main() -> int:
    root = data_dir()
    for f in sorted(SQL_DIR.glob("*.sql")):
        if missing := missing_inputs(f, root / "raw"):
            print(f"skipped {f.name}: no {', '.join(missing)} in the archive")
    checks = build(root)
    con = duckdb.connect(str(root / "warehouse.duckdb"), read_only=True)
    for (t,) in con.sql("select table_name from duckdb_tables() where not internal order by 1").fetchall():
        print(f"{t:20} {con.sql(f'select count(*) from {t}').fetchone()[0]:>10,}")
    con.close()
    for v, n in checks.items():
        print(f"{v:35} {'ok' if n == 0 else f'{n} rows'}")
    return 1 if any(checks.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
