"""Backfill real Perak hazards and crashes from past news: the real data that replaces the demo
data (no synthetic records are used).

    .venv\\Scripts\\python scripts\\backfill_news.py [--months 12] [--crash-months 36] [--max-calls 200]

Same pipeline as the hourly news job (Google News RSS with Perak searches, keyword filter,
Gemini extraction, geocode, snap to a Perak road), over past month-long windows:
- Hazards, last `--months`: each goes to `incidents` (source NEWS; older than 30 days as
  RESOLVED, so it counts as history, not as open) and to `real_events`, which tests the
  predictions. The predictions only ever use data from before each event, so showing it on the
  map doesn't leak into the test.
- Crashes with deaths or injuries, last `--crash-months`: each goes to `accidents` (source NEWS),
  which feeds the safety score.
Every item looked at is stored in `news_items` as HISTORICAL, so a rerun skips it and picks up
where the last one stopped. Run it once a day until it reports nothing left; `--max-calls`
keeps each run inside the Gemini free tier's daily limit and `--pace` (5 s between calls) inside
its per-minute limit. The last 7 days are left to the hourly job.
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


async def save_event(session, url: str, ex, seg: dict, day: date) -> None:
    await db.scalar(
        session,
        """
        insert into real_events (news_url, hazard_type, event_date, segment_id, confidence, geom)
        values (:url, :hazard, :day, :sid, :conf, ST_SetSRID(ST_Point(:lng, :lat), 4326))
        on conflict (news_url) do nothing
        returning id""",
        url=url,
        hazard=ex.hazard_type,
        day=day,
        sid=seg["segment_id"],
        conf=ex.confidence,
        lng=seg["slng"],
        lat=seg["slat"],
    )


async def main(months: int, crash_months: int, max_calls: int, pace_s: float) -> None:
    db.get_engine()
    calls, found, waiting = 0, Counter(), 0
    async with db._sessionmaker() as session, news.client() as http:
        for i, window in enumerate(windows(max(months, crash_months), date.today())):
            kinds = tuple(k for k, n in (("hazard", months), ("crash", crash_months)) if i < n)
            items = await news.candidates(session, http, window, kinds)
            print(f"{window[0]}..{window[1]} ({', '.join(kinds)}): {len(items)} new items")
            for url, item in items:
                if calls >= max_calls:
                    waiting += 1
                    continue
                calls += 1
                if calls > 1:
                    await asyncio.sleep(pace_s)  # stay under the free tier's per-minute limit
                try:
                    ex, seg = await news.extract(session, http, item)
                except ApiError:
                    await session.rollback()
                    print("Gemini is unavailable or out of quota; stopping. Rerun later to continue.")
                    _report(calls, found, None)
                    return
                incident_id = accident_id = None
                if seg and ex.relevant and (ex.hazard_type or ex.is_accident):
                    if ex.hazard_type:
                        # the item is stored first: real_events points at it
                        await news.record(session, url, item, ex.model_dump(), "HISTORICAL")
                        await save_event(session, url, ex, seg, news.event_day(ex.event_date, item["published"]))
                    incident_id, accident_id = await news.save(session, url, item, ex, seg, backfill=True)
                    found[ex.hazard_type or "CRASH"] += bool(incident_id or accident_id)
                if incident_id or accident_id:
                    await db.scalar(
                        session,
                        """
                        insert into news_items (url, title, source, published_at, extracted, status, incident_id,
                                                accident_id)
                        values (:url, :title, :source, :pub, cast(:ex as jsonb), 'HISTORICAL', cast(:inc as uuid),
                                cast(:acc as uuid))
                        on conflict (url) do update set incident_id = excluded.incident_id,
                            accident_id = excluded.accident_id
                        returning url""",
                        url=url,
                        title=item["title"][:500],
                        source=item["source"],
                        pub=item["published"],
                        ex=ex.model_dump(),
                        inc=incident_id,
                        acc=accident_id,
                    )
                else:
                    await news.record(session, url, item, ex.model_dump(), "HISTORICAL")
                await session.commit()
        total = await db.rows(
            session,
            """
            select 'hazards on the map' as what, count(*) as n from incidents where source = 'NEWS'
            union all select 'hazards for the prediction test', count(*) from real_events
            union all select 'crashes', count(*) from accidents where source = 'NEWS'""",
        )
    _report(calls, found, waiting)
    print("Now:", {r["what"]: r["n"] for r in total})


def _report(calls: int, found: Counter, waiting: int | None) -> None:
    print(f"Gemini calls this run: {calls}; real Perak records found: {dict(found) or 'none'}")
    if waiting:
        print(f"{waiting} items still to read: run again tomorrow.")
    elif waiting == 0:
        print("Nothing left in this period.")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--months", type=int, default=12, help="months of hazard news")
    p.add_argument("--crash-months", type=int, default=36, help="months of crash news (safety score: 3 years)")
    p.add_argument("--max-calls", type=int, default=200, help="Gemini calls per run (free-tier cap)")
    p.add_argument("--pace", type=float, default=5.0, help="seconds between Gemini calls (free tier: about 12 a minute)")
    a = p.parse_args()
    asyncio.run(main(a.months, a.crash_months, a.max_calls, a.pace))
