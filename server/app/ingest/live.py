"""Live mode: run the data jobs inside the API on a short loop (LIVE_JOBS=1).

GitHub's free cron delivers the "hourly" jobs hours apart, so for a demo or a single always-on
host the API refreshes the data itself: warnings and flood every 15 min, news every 30 min,
traffic every 60 min (~1,680 TomTom calls a day, under the free 2,500). A job already RUNNING
(started by the cron or the Admin page within STUCK_MINUTES) is skipped, so runs don't overlap.
"""

import asyncio
import logging
import time

from app.core import db
from app.ingest import REGISTRY, STUCK_MINUTES, run

log = logging.getLogger(__name__)

EVERY_S = {"warnings": 15 * 60, "flood": 15 * 60, "news": 30 * 60, "traffic": 60 * 60}
TICK_S = 60
FIRST_RUN_DELAY_S = 20  # let the API finish starting before the first round


async def _running(session, name: str) -> bool:
    return bool(
        await db.scalar(
            session,
            f"""select exists(select 1 from job_runs where job = :job and status = 'RUNNING'
                and started_at > now() - interval '{STUCK_MINUTES} minutes')""",
            job=name,
        )
    )


async def _loop() -> None:
    from app.ingest import maintenance, news, weather  # noqa: F401  (registers the jobs)

    await asyncio.sleep(FIRST_RUN_DELAY_S)
    last: dict[str, float] = {}
    while True:
        for name, every in EVERY_S.items():
            if name not in REGISTRY or time.monotonic() - last.get(name, -every) < every:
                continue
            last[name] = time.monotonic()
            try:
                db.get_engine()
                async with db._sessionmaker() as session:
                    if await _running(session, name):
                        continue
                    result = await run(session, name)
                    log.info("live job %s: %s (%s items)", name, result["status"], result["items"])
            except Exception:  # one bad run never stops the loop
                log.exception("live job %s failed", name)
        await asyncio.sleep(TICK_S)


def start() -> asyncio.Task:
    log.info("LIVE_JOBS is on: refreshing %s inside the API", ", ".join(EVERY_S))
    return asyncio.create_task(_loop(), name="live-jobs")
