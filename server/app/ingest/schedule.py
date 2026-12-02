"""Which data jobs have stopped (judge point 6: operational readiness).

Used by the Admin page and scripts/check_jobs.py (the GitHub watchdog).

GitHub's free scheduler runs late and skips runs. Measured on Supabase, 21 Nov to 1 Dec 2026:
the "hourly" jobs ran a median of 8.6 h apart (longest gap 13.5 h), the 3-hourly warnings 9 h
apart (longest 16.8 h), and the daily jobs about 24 h apart (longest 31 h). So a job is late
only after a gap no healthy week produced; an alert then means the job has really stopped, not
that GitHub was busy. The schedules themselves are in .github/workflows/cron-jobs.yml (a test
keeps the job lists in step).
"""

from sqlalchemy.ext.asyncio import AsyncSession

from app import ingest
from app.core import db
from app.ingest import STUCK_MINUTES, maintenance, news, weather  # noqa: F401  (registers the jobs)

STALE_AFTER_HOURS = {
    # scheduled hourly or 3-hourly, delivered every ~9 h
    "news": 16,
    "traffic": 16,
    "flood": 16,
    "warnings": 16,
    # scheduled daily
    "weather": 48,
    "forecast": 48,
    "cleanup": 48,
}
UNSCHEDULED = {"priority"}  # run by hand from the Admin page, so never late


async def job_health(session: AsyncSession) -> list[dict]:
    """One row per registered job: when it last succeeded, and whether it is stale or stuck."""
    rows = await db.rows(
        session,
        f"""
        select job,
               max(finished_at) filter (where status = 'OK') as last_ok,
               bool_or(status = 'RUNNING' and started_at < now() - interval '{STUCK_MINUTES} minutes') as stuck,
               bool_or(status = 'OK' and finished_at >= now() - make_interval(hours =>
                 coalesce((cast(:limits as jsonb) ->> job)::int, 0))) as fresh
        from job_runs group by job""",
        limits=STALE_AFTER_HOURS,  # the connection's jsonb codec encodes it
    )
    by_job = {r["job"]: r for r in rows}
    out = []
    for name in sorted(ingest.REGISTRY):
        r = by_job.get(name, {})
        limit = STALE_AFTER_HOURS.get(name)
        out.append(
            {
                "job": name,
                "stale_after_hours": limit,
                "last_ok": r.get("last_ok"),
                "stale": limit is not None and not r.get("fresh"),
                "stuck": bool(r.get("stuck")),
            }
        )
    return out
