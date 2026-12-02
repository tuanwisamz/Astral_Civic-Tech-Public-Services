"""Draw the spec §10 ownership sample: 50 Perak road segments, spread across road classes, to check by
hand against authoritative sources (JKR road register, state road lists, council boundaries).

    .venv\\Scripts\\python scripts\\sample_jurisdiction_check.py [--n 50] [--seed 1]

Writes data/raw/jurisdiction_sample_<date>.csv (gitignored). Each road links to the app and to
OpenStreetMap. Record each result in the app with "Confirm owner" or "Correct owner": the Admin
page's "Ownership checks" then shows the share that was right (target: at least 95%).
Roads already checked are left out. The same seed draws the same sample.
"""

import argparse
import asyncio
import csv
from datetime import date

import common  # noqa: F401  (puts server/ on the path)
from app.core import db

MIN_PER_CLASS = 5
# Roads with no route number and an unclear type are the likeliest to have the wrong owner.
CLASS_FLOOR = {"UNKNOWN": 10}
UNCHECKED = "not exists (select 1 from jurisdiction_overrides jo where jo.segment_id = s.id)"


def allocate(counts: dict[str, int], n: int) -> dict[str, int]:
    """Share n across classes by size, at least MIN_PER_CLASS each (CLASS_FLOOR for UNKNOWN), or all
    of a small class."""
    take = {c: min(k, CLASS_FLOOR.get(c, MIN_PER_CLASS)) for c, k in counts.items()}
    left = n - sum(take.values())
    total = sum(counts.values())
    for c, k in sorted(counts.items(), key=lambda kv: -kv[1]):
        extra = min(k - take[c], max(0, round(left * k / total)))
        take[c] += extra
    # Rounding can leave a few over or under: trim or top up the largest class.
    biggest = max(counts, key=counts.get)
    take[biggest] = max(0, min(counts[biggest], take[biggest] + n - sum(take.values())))
    return take


async def main(n: int, seed: int) -> None:
    db.get_engine()
    async with db._sessionmaker() as session:
        counts = {
            r["road_class"]: r["n"]
            for r in await db.rows(
                session, f"select s.road_class, count(*) as n from road_segments s where {UNCHECKED} group by 1"
            )
        }
        plan = allocate(counts, n)
        rows = []
        for road_class, k in plan.items():
            rows += await db.rows(
                session,
                f"""
                select s.id as segment_id, s.name, s.ref, s.road_class, s.jurisdiction_source as basis,
                       st.name as state, d.name as district, o.name as owner, m.name as maintainer,
                       ST_Y(ST_LineInterpolatePoint(s.geom, 0.5)) as lat, ST_X(ST_LineInterpolatePoint(s.geom, 0.5)) as lng
                from road_segments s
                left join states st on st.code = s.state_code
                left join districts d on d.id = s.district_id
                left join agencies o on o.id = s.owner_agency_id
                left join agencies m on m.id = s.maintainer_agency_id
                where {UNCHECKED} and s.road_class = :cls
                order by md5(s.id::text || :seed)
                limit :k""",
                cls=road_class,
                seed=str(seed),
                k=k,
            )
    out = common.RAW / f"jurisdiction_sample_{date.today():%Y%m%d}.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "segment_id",
                "road",
                "route",
                "class",
                "basis",
                "state",
                "district",
                "owner",
                "maintainer",
                "app_page",
                "osm_map",
                "checked_against",
                "right_owner (Y/N)",
                "notes",
            ]
        )
        for r in rows:
            lat, lng = round(float(r["lat"]), 6), round(float(r["lng"]), 6)
            w.writerow(
                [
                    r["segment_id"],
                    r["name"] or "",
                    r["ref"] or "",
                    r["road_class"],
                    r["basis"],
                    r["state"] or "",
                    r["district"] or "",
                    r["owner"] or "",
                    r["maintainer"] or "",
                    f"/analysis/{r['segment_id']}",
                    f"https://www.openstreetmap.org/?mlat={lat}&mlon={lng}#map=17/{lat}/{lng}",
                    "",
                    "",
                    "",
                ]
            )
    print(f"{len(rows)} roads ({', '.join(f'{c} {k}' for c, k in plan.items())}) -> {out}")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--n", type=int, default=50)
    p.add_argument("--seed", type=int, default=1)
    a = p.parse_args()
    asyncio.run(main(a.n, a.seed))
