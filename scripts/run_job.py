"""Run one scheduled job locally, the same way the cron endpoint does (job_runs is recorded).
A failed job is tried up to 3 times (30 s, then 120 s apart).

    .venv\\Scripts\\python scripts\\run_job.py weather|warnings|forecast|flood|news|traffic|priority|cleanup
"""

import asyncio
import json
import sys

import common  # noqa: F401  (puts server/ on the path)
from app import ingest
from app.core import db
from app.ingest import maintenance, news, weather  # noqa: F401  (registers the jobs)


async def main(name: str) -> None:
    db.get_engine()
    async with db._sessionmaker() as session:
        result = await ingest.run(session, name, attempts=3)
    print(json.dumps(result, indent=2, default=str))
    if result["status"] != "OK":
        sys.exit(1)  # so a failed job shows as failed in GitHub Actions


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in ingest.REGISTRY:
        sys.exit(f"usage: run_job.py {{{'|'.join(sorted(ingest.REGISTRY))}}}")
    asyncio.run(main(sys.argv[1]))
