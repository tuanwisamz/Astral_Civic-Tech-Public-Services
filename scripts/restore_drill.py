"""Restore drill (judge point 6): prove the newest backup can be restored, and time it.

    .venv\\Scripts\\python scripts\\restore_drill.py [path\\to\\astral_<stamp>.dump] [--keep]

Starts a throwaway Postgres 17 + PostGIS container on port 54323 (Supabase runs Postgres 17;
the dev database in docker-compose is 16, too old for the dump). Restores the dump, compares
every table's row count with the counts saved at backup time, runs a PostGIS query, then
deletes the container. Never touches Supabase, the dev database or the test database.
--keep leaves the container running so you can look at the restored data
(postgresql://postgres:drill@localhost:54323/astral).
Exits 1 if any count differs or the restore fails.
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from backup_db import backup_dir

IMAGE = "postgis/postgis:17-3.5"
NAME = "astral-restore-drill"
PORT = int(os.environ.get("ASTRAL_DRILL_PORT", "54323"))  # Windows may reserve this range after a reboot
DB = "astral"  # made from template0: the image puts PostGIS in `public` in every other template
# Supabase keeps PostGIS and friends in the `extensions` schema, so the dump refers to
# extensions.geometry. Recreate that layout before restoring.
PREPARE = """
create schema extensions;
create extension postgis with schema extensions;
create extension pgcrypto with schema extensions;
create extension "uuid-ossp" with schema extensions;
alter database astral set search_path = public, extensions;
"""


def sh(*args: str, check: bool = True, capture: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(args, check=check, capture_output=capture, text=True)


def psql(sql: str, db: str = DB) -> str:
    out = sh("docker", "exec", NAME, "psql", "-U", "postgres", "-d", db, "-At", "-v", "ON_ERROR_STOP=1", "-c", sql, capture=True)
    return out.stdout.strip()


def count(table: str) -> int:
    try:
        return int(psql(f'select count(*) from public."{table}"'))
    except subprocess.CalledProcessError:
        return -1  # the table is missing from the restore


def wait_ready(timeout_s: int = 120) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        # The image restarts Postgres once after its init scripts, so ask twice in a row.
        ok = sh("docker", "exec", NAME, "pg_isready", "-U", "postgres", check=False, capture=True).returncode == 0
        if ok and sh("docker", "exec", NAME, "psql", "-U", "postgres", "-c", "select 1", check=False, capture=True).returncode == 0:
            time.sleep(2)
            if sh("docker", "exec", NAME, "pg_isready", "-U", "postgres", check=False, capture=True).returncode == 0:
                return
        time.sleep(2)
    sys.exit("The drill database did not start in time")


def main() -> int:
    args = [a for a in sys.argv[1:] if a != "--keep"]
    keep = "--keep" in sys.argv
    dump = Path(args[0]) if args else max(backup_dir().glob("astral_*.dump"), default=None)
    if not dump or not dump.exists():
        sys.exit("No backup found. Run scripts/backup_db.py first.")
    saved = json.loads(dump.with_suffix(".counts.json").read_text(encoding="utf-8"))["counts"]
    print(f"Restoring {dump.name} ({dump.stat().st_size / 1e6:.1f} MB) into a throwaway {IMAGE} ...")

    sh("docker", "rm", "-f", NAME, check=False, capture=True)
    started = time.monotonic()
    sh("docker", "run", "-d", "--name", NAME, "-e", "POSTGRES_PASSWORD=drill", "-p", f"{PORT}:5432", IMAGE, capture=True)
    try:
        wait_ready()
        psql(f"create database {DB} template template0", db="postgres")
        psql(PREPARE)
        sh("docker", "cp", str(dump), f"{NAME}:/tmp/astral.dump", capture=True)
        restore = sh(
            "docker", "exec", NAME, "pg_restore", "-U", "postgres", "-d", DB,
            "--no-owner", "--no-privileges", "-j", "4", "/tmp/astral.dump",
            check=False, capture=True,
        )  # fmt: skip
        # The dump re-creates the `public` schema, which every new database already has: harmless.
        errors = [
            ln
            for ln in restore.stderr.splitlines()
            if "error:" in ln and 'schema "public" already exists' not in ln
        ]
        restore_s = time.monotonic() - started
        if errors:
            print(f"pg_restore reported {len(errors)} error line(s):")
            print("\n".join(f"  {e}" for e in errors[:10]))

        bad = []
        print(f"\n{'table':<28} {'backup':>10} {'restored':>10}")
        for table, want in sorted(saved.items()):
            got = count(table)
            flag = "" if got == want else "  MISMATCH"
            bad += [table] if flag else []
            print(f"{table:<28} {want:>10,} {got:>10,}{flag}")
        km = psql("select round(sum(ST_Length(geom::geography)) / 1000) from public.road_segments")
        print(f"\nPostGIS check: {float(km or 0):,.0f} km of road in the restored network.")
        print(f"Restore took {restore_s:.0f} s (container start included).")
        ok = not bad and not errors
        print("RESULT: restore OK, every row count matches." if ok else f"RESULT: FAILED ({len(bad)} mismatches)")
        return 0 if ok else 1
    finally:
        if keep:
            print(f"Container {NAME} left running on port {PORT}. Remove it with: docker rm -f {NAME}")
        else:
            sh("docker", "rm", "-f", NAME, check=False, capture=True)


if __name__ == "__main__":
    sys.exit(main())
