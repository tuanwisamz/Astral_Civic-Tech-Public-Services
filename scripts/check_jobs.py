"""Job watchdog (judge point 6): list each scheduled job and exit 1 if any is stale or stuck.

    .venv\\Scripts\\python scripts\\check_jobs.py

Read-only. GitHub Actions runs it every 3 hours (job-watchdog.yml); a failed run makes GitHub
email the repo owner. A job is stale when its last OK run is older than STALE_AFTER_HOURS
(app/ingest/schedule.py).
"""

import asyncio
import sys
from datetime import UTC, datetime

import common  # noqa: F401  (puts server/ on the path)
from app.core import db
from app.ingest.schedule import job_health


def age(ts: datetime | None) -> str:
    if ts is None:
        return "never"
    hours = (datetime.now(UTC) - ts).total_seconds() / 3600
    return f"{hours:.1f} h ago"


async def main() -> int:
    db.get_engine()
    async with db._sessionmaker() as session:
        rows = await job_health(session)
    print(f"{'job':<10} {'late after':>10}  {'last OK':<12} state")
    bad = 0
    for r in rows:
        limit = f"{r['stale_after_hours']} h" if r["stale_after_hours"] else "manual"
        state = "STUCK" if r["stuck"] else "STALE" if r["stale"] else "ok"
        bad += state != "ok"
        print(f"{r['job']:<10} {limit:>10}  {age(r['last_ok']):<12} {state}")
    if bad:
        print(f"\n{bad} job(s) need attention. See the Admin page, Data sources, for the last error.")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
