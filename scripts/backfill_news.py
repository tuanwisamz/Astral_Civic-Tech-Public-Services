"""Backfill real hazards from past Malaysian news, to test the prediction model on real events
(judge feedback: synthetic accuracy can't show real-world accuracy).

    .venv\\Scripts\\python scripts\\backfill_news.py [--months 12] [--max-calls 200]

Same pipeline as the hourly news job (Google News RSS, keyword filter, Gemini extraction,
geocode, snap to a road), over past month-long windows. Results go to `real_events` only: never
the map, the ranking or the training data. Every item looked at is stored in `news_items` as
HISTORICAL, so a rerun skips it and picks up where the last one stopped. Run it once a day until
it reports nothing left; `--max-calls` keeps each run inside the Gemini free tier.
The last 7 days are left to the hourly job, so the two never take the same item.
"""

import argparse
import asyncio
from collections import Counter
from datetime import date, timedelta

import common  # noqa: F401  (puts server/ on the path)
from app.core import db
from app.core.errors import ApiError
from app.ingest import news

LEAVE_TO_HOURLY_DAYS = 7
WINDOW_DAYS = 30


def windows(months: int, today: date) -> list[tuple[date, date]]:
    """Month-long [after, before) windows, newest first."""
    end = today - timedelta(days=LEAVE_TO_HOURLY_DAYS)
    out = []
    for _ in range(months):
        start = end - timedelta(days=WINDOW_DAYS)
        out.append((start, end))
        end = start
    return out


async def main(months: int, max_calls: int) -> None:
    db.get_engine()
    calls, found, waiting = 0, Counter(), 0
    async with db._sessionmaker() as session, news.client() as http:
        for window in windows(months, date.today()):
            items = await news.candidates(session, http, window)
            print(f"{window[0]}..{window[1]}: {len(items)} new items")
            for url, item in items:
                if calls >= max_calls:
                    waiting += 1
                    continue
                calls += 1
                try:
                    ex, seg = await news.extract(session, http, item)
                except ApiError:
                    await session.rollback()
                    print("Gemini is unavailable or out of quota; stopping. Rerun later to continue.")
                    _report(calls, found, None)
                    return
                await news.record(session, url, item, ex.model_dump(), "HISTORICAL")
                if ex.relevant and ex.hazard_type and seg:
                    await db.scalar(
                        session,
                        """
                        insert into real_events (news_url, hazard_type, event_date, segment_id, confidence, geom)
                        values (:url, :hazard, :day, :sid, :conf, ST_SetSRID(ST_Point(:lng, :lat), 4326))
                        on conflict (news_url) do nothing
                        returning id""",
                        url=url,
                        hazard=ex.hazard_type,
                        day=news.event_day(ex.event_date, item["published"]),
                        sid=seg["segment_id"],
                        conf=ex.confidence,
                        lng=seg["slng"],
                        lat=seg["slat"],
                    )
                    found[ex.hazard_type] += 1
                await session.commit()
        total = await db.rows(session, "select hazard_type, count(*) as n from real_events group by 1 order by 1")
    _report(calls, found, waiting)
    print("real_events now:", {r["hazard_type"]: r["n"] for r in total} or "none")


def _report(calls: int, found: Counter, waiting: int | None) -> None:
    print(f"Gemini calls this run: {calls}; real hazards found: {dict(found) or 'none'}")
    if waiting:
        print(f"{waiting} items still to read: run again tomorrow.")
    elif waiting == 0:
        print("Nothing left in this period.")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--months", type=int, default=12)
    p.add_argument("--max-calls", type=int, default=200, help="Gemini calls per run (free-tier cap)")
    a = p.parse_args()
    asyncio.run(main(a.months, a.max_calls))
