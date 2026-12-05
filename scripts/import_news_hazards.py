"""Import hand-checked Perak road hazards from published news (data/perak_hazard_news.json).

    .venv\\Scripts\\python scripts\\import_news_hazards.py            # dry run: geocode, snap, print
    .venv\\Scripts\\python scripts\\import_news_hazards.py --apply    # write incidents + news_items

Every entry was read before it was added. Rows look exactly like the news job's: source NEWS,
source_url = the article, reported_at = its publication date. Status: repaired -> RESOLVED;
otherwise REPORTED when published in the last 12 months, else RESOLVED as history (the same
rule the news backfill uses). Re-running is safe: an entry is skipped when an incident with the
same article URL already sits within 150 m.
"""

import argparse
import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import common  # noqa: F401  (puts server/ on the path)
from app.core import db
from app.ingest import news
from app.queries import incidents

DATA = Path(__file__).resolve().parents[1] / "data" / "perak_hazard_news.json"
OPEN_FOR = timedelta(days=365)
SAME_ENTRY_M = 150


def status_for(item: dict, published: datetime) -> str:
    if item["repaired"]:
        return "RESOLVED"
    return "REPORTED" if published > datetime.now(UTC) - OPEN_FOR else "RESOLVED"


NAMED_ROAD_M = 600


async def named_segment(session, road: str, lat: float, lng: float) -> dict | None:
    """The nearest segment actually named like the article's road, so a geocode that lands on a
    side street still ends up on the right road (or nowhere)."""
    return await db.row(
        session,
        """
        with pt as (select ST_SetSRID(ST_Point(:lng, :lat), 4326) as g)
        select s.id as segment_id, s.road_class, s.name, s.ref, ST_ClosestPoint(s.geom, pt.g) as snapped,
               ST_Y(ST_ClosestPoint(s.geom, pt.g)) as slat, ST_X(ST_ClosestPoint(s.geom, pt.g)) as slng
        from pt, road_segments s
        where ST_DWithin(s.geom::geography, pt.g::geography, :r) and lower(s.name) = lower(:road)
        order by s.geom <-> pt.g limit 1""",
        lat=lat,
        lng=lng,
        r=NAMED_ROAD_M,
        road=road,
    )


async def locate(session, http, item: dict) -> dict | None:
    """Geocode the most specific query first, then take the nearest segment with the road's name."""
    tries = [item["road"], item["area"], item["town"], "Perak", "Malaysia"], [item["road"], item["town"], "Perak", "Malaysia"]
    for parts in tries:
        point = await news._geocode(session, http, ", ".join(p for p in parts if p))
        if point:
            seg = await named_segment(session, item["road"], *point)
            if seg:
                return seg
    return None


async def main(apply: bool) -> None:
    items = json.loads(DATA.read_text(encoding="utf-8"))["items"]
    db.get_engine()
    made = skipped = missing = 0
    async with db._sessionmaker() as session, news.client() as http:
        for item in items:
            label = f"{item['road']} ({item['town']}, {item['published']})"
            seg = await locate(session, http, item)
            await session.commit()  # keep the geocode cache even on a dry run
            if not seg:
                missing += 1
                print(f"  not found on a Perak road: {label}")
                continue
            exists = await db.scalar(
                session,
                """select 1 from incidents where source_url = :u
                   and ST_DWithin(geom::geography, ST_SetSRID(ST_Point(:lng, :lat), 4326)::geography, :r)""",
                u=item["url"],
                lng=seg["slng"],
                lat=seg["slat"],
                r=SAME_ENTRY_M,
            )
            if exists:
                skipped += 1
                print(f"  already imported: {label}")
                continue
            published = datetime.fromisoformat(item["published"]).replace(hour=12, tzinfo=UTC)
            status = status_for(item, published)
            print(f"+ {status:<9} {item['hazard']:<8} sev {item['severity']}  {label} -> {seg['name'] or seg['ref']}")
            made += 1
            if not apply:
                continue
            created = await incidents.create(
                session,
                hazard_type=item["hazard"],
                severity=item["severity"],
                lat=seg["slat"],
                lng=seg["slng"],
                segment=seg,
                source="NEWS",
                actor=None,
                source_url=item["url"],
                description=f"{item['title']} ({item['publisher']}): {item['severity_hint']}"[:300],
                reported_at=published,
                status=status,
            )
            await news.record(
                session,
                item["url"],
                {"title": item["title"], "source": item["publisher"], "published": published},
                {"curated": True, "road": item["road"], "town": item["town"], "repaired": item["repaired"]},
                "LINKED",
                incident_id=created["id"],
            )
            await session.commit()
    verb = "created" if apply else "would create"
    print(f"\n{verb} {made}, already there {skipped}, not found {missing}")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--apply", action="store_true", help="write to the database (default: dry run)")
    asyncio.run(main(p.parse_args().apply))
