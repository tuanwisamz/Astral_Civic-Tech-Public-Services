"""Back up the Supabase database to a folder on this PC (judge point 6; run it by hand).

    .venv\\Scripts\\python scripts\\backup_db.py

Read-only on Supabase. Needs Docker Desktop running: pg_dump comes from the postgres:17 image,
matching Supabase's Postgres 17. Dumps the `public` schema only (our tables); Supabase's own
schemas (auth, storage, vault) aren't ours. Photos in Supabase Storage are not included.

Writes to %USERPROFILE%\\AstralBackups (or ASTRAL_BACKUP_DIR):
    astral_<date>_<time>.dump         custom-format dump, restore with scripts/restore_drill.py
    astral_<date>_<time>.counts.json  row counts taken just after the dump, for the drill
Keeps the newest 14 backups. The password goes to Docker through the environment, never on
the command line or the screen.
"""

import asyncio
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import asyncpg
import common  # noqa: F401  (puts server/ on the path)
from app.core.config import get_settings
from sqlalchemy.engine import make_url

PG_IMAGE = "postgres:17"
KEEP = 14


def backup_dir() -> Path:
    path = Path(os.environ.get("ASTRAL_BACKUP_DIR") or Path.home() / "AstralBackups")
    path.mkdir(parents=True, exist_ok=True)
    return path


def supabase_url():
    url = get_settings().database_url
    if not url:
        sys.exit("DATABASE_URL is not set (server/.env)")
    return make_url(url)


async def row_counts(dsn: str) -> dict[str, int]:
    """Exact row counts of every table and materialized view in `public`."""
    conn = await asyncpg.connect(dsn, statement_cache_size=0)
    try:
        names = await conn.fetch(
            """
            select tablename as name from pg_tables where schemaname = 'public'
            union all select matviewname from pg_matviews where schemaname = 'public'
            order by 1"""
        )
        return {r["name"]: await conn.fetchval(f'select count(*) from public."{r["name"]}"') for r in names}
    finally:
        await conn.close()


def prune(folder: Path) -> list[str]:
    dumps = sorted(folder.glob("astral_*.dump"), reverse=True)
    removed = []
    for old in dumps[KEEP:]:
        old.unlink()
        old.with_suffix(".counts.json").unlink(missing_ok=True)
        removed.append(old.name)
    return removed


def main() -> None:
    url = supabase_url()
    folder = backup_dir()
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    dump = folder / f"astral_{stamp}.dump"
    started = time.monotonic()
    print(f"Dumping {url.host} (public schema) to {dump} ...")
    subprocess.run(
        [
            "docker", "run", "--rm", "-e", "PGPASSWORD", "-v", f"{folder}:/backup", PG_IMAGE,
            "pg_dump", "-h", url.host, "-p", str(url.port or 5432), "-U", url.username, "-d", url.database,
            "-n", "public", "-Fc", "--no-owner", "--no-privileges", "-f", f"/backup/{dump.name}",
        ],
        env={**os.environ, "PGPASSWORD": url.password or ""},
        check=True,
    )  # fmt: skip
    dsn = url.set(drivername="postgresql").render_as_string(hide_password=False)
    counts = asyncio.run(row_counts(dsn))
    dump.with_suffix(".counts.json").write_text(
        json.dumps({"taken_at": datetime.now().isoformat(timespec="seconds"), "counts": counts}, indent=2),
        encoding="utf-8",
    )
    removed = prune(folder)
    print(
        f"Done in {time.monotonic() - started:.0f} s: {dump.stat().st_size / 1e6:.1f} MB, "
        f"{len(counts)} tables, {sum(counts.values()):,} rows."
    )
    if removed:
        print(f"Removed {len(removed)} old backup(s), keeping the newest {KEEP}.")


if __name__ == "__main__":
    main()
