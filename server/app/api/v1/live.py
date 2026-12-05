"""Live map extras: the Perak summary strip, the activity feed and the traffic layer.

All public and without personal data (no reporter, actor or note). Every open map polls them,
so answers are cached and shared (app.core.cache) and rebuilt when an incident changes.
"""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import cache, db
from app.core.db import get_session
from app.queries import incidents
from app.queries.incidents import iso

router = APIRouter(prefix="/map", tags=["map"])

SUMMARY_TTL_S = 30
FEED_TTL_S = 10
TRAFFIC_TTL_S = 120
TRAFFIC_WINDOW = "48 hours"  # the free cron delivers traffic runs hours apart; show the latest we have
TODAY_MYT = "(date_trunc('day', now() at time zone 'Asia/Kuala_Lumpur') at time zone 'Asia/Kuala_Lumpur')"


@router.get("/summary")
async def summary(session: AsyncSession = Depends(get_session)):
    """The strip above the live map: Perak at a glance. Real records only (no demo data)."""
    mark = await cache.incident_mark(session)
    return await cache.cached(("map-summary",), SUMMARY_TTL_S, mark, lambda: _summary(session))


async def _summary(session: AsyncSession) -> dict:
    counts = await db.row(
        session,
        f"""
        select count(*) filter (where {incidents.OPEN_SQL} and i.hazard_type = 'POTHOLE') as pothole,
               count(*) filter (where {incidents.OPEN_SQL} and i.hazard_type = 'FALLEN_TREE') as fallen_tree,
               count(*) filter (where {incidents.OPEN_SQL} and i.hazard_type = 'SINKHOLE') as sinkhole,
               count(*) filter (where {incidents.OVERDUE_SQL}) as overdue,
               count(*) filter (where i.hazard_type = 'POTHOLE'
                                and i.reported_at >= now() - interval '365 days') as potholes_12mo,
               count(*) filter (where i.source = 'DRIVE' and i.status = 'REPORTED') as drive_to_verify,
               (select count(*) from incident_events e join incidents x on x.id = e.incident_id
                where e.action = 'CREATE' and e.created_at >= {TODAY_MYT} and not x.is_synthetic) as recorded_today
        from incidents i where not i.is_synthetic and i.status <> 'DUPLICATE'""",
    )
    drive = await db.row(
        session,
        f"""
        select coalesce(round(sum(distance_m) / 1000.0, 1), 0) as km_today,
               count(*) filter (where ended_at is null and last_seen_at > now() - interval '3 minutes') as active
        from drive_sessions where started_at >= {TODAY_MYT}""",
    )
    warnings = await db.row(
        session,
        """
        select count(*) filter (where kind = 'FLOOD') as flood, count(*) filter (where kind <> 'FLOOD') as weather
        from weather_warnings
        where now() between coalesce(valid_from, now()) and coalesce(valid_to, now())""",
    )
    refreshed = await db.scalar(session, "select max(finished_at) from job_runs where status = 'OK'")
    return {
        "open": {"POTHOLE": counts["pothole"], "FALLEN_TREE": counts["fallen_tree"], "SINKHOLE": counts["sinkhole"]},
        "overdue": counts["overdue"],
        "potholes_12mo": counts["potholes_12mo"],
        "recorded_today": counts["recorded_today"],
        "drive_to_verify": counts["drive_to_verify"],
        "drive_km_today": float(drive["km_today"]),
        "drives_active": drive["active"],
        "warnings": {"FLOOD": warnings["flood"], "WEATHER": warnings["weather"]},
        "data_updated_at": iso(refreshed),
    }


@router.get("/feed")
async def feed(limit: int = Query(default=30, ge=1, le=60), session: AsyncSession = Depends(get_session)):
    """What just happened, newest first: incidents recorded or moving status, warnings issued,
    officer drives. Times are when the platform recorded each event."""
    mark = await cache.incident_mark(session)
    return await cache.cached(("map-feed", limit), FEED_TTL_S, mark, lambda: _feed(session, limit))


async def _feed(session: AsyncSession, limit: int) -> dict:
    rows = await db.rows(
        session,
        """
        (select 'incident' as kind, e.created_at as at, e.action, e.to_status,
                i.id::text as incident_id, i.ref_no, i.hazard_type, i.source, i.severity,
                s.name as road_name, s.ref as road_ref, ST_Y(i.geom) as lat, ST_X(i.geom) as lng,
                null::text as severity_text, null::text as area, null::numeric as km, null::int as detections
         from incident_events e
         join incidents i on i.id = e.incident_id
         left join road_segments s on s.id = i.segment_id
         where e.created_at > now() - interval '14 days' and not i.is_synthetic
           and e.action in ('CREATE', 'CONFIRM', 'STATUS', 'MERGE')
         order by e.created_at desc limit :limit)
        union all
        (select 'warning', coalesce(w.valid_from, now()), null, null, null, null, null, null, null, null, null,
                ST_Y(ST_PointOnSurface(w.geom)), ST_X(ST_PointOnSurface(w.geom)),
                w.severity, coalesce(w.area_text, w.kind), null, null
         from weather_warnings w
         where coalesce(w.valid_from, now()) > now() - interval '2 days'
           and now() <= coalesce(w.valid_to, now()) and w.geom is not null
         order by w.valid_from desc nulls last limit :limit)
        union all
        (select 'drive', d.started_at, case when d.ended_at is null then 'ACTIVE' else 'ENDED' end, null,
                null, null, null, null, null, null, null,
                ST_Y(ST_EndPoint(d.trail)), ST_X(ST_EndPoint(d.trail)), null, null,
                round(d.distance_m / 1000.0, 1), d.detections
         from drive_sessions d
         where d.started_at > now() - interval '2 days'
         order by d.started_at desc limit :limit)
        order by at desc limit :limit""",
        limit=limit,
    )
    items = []
    for r in rows:
        item = {"kind": r["kind"], "at": iso(r["at"]), "lat": r["lat"], "lng": r["lng"]}
        if r["kind"] == "incident":
            item.update(
                {k: r[k] for k in ("action", "to_status", "incident_id", "ref_no", "hazard_type", "source",
                                   "severity", "road_name", "road_ref")}
            )
        elif r["kind"] == "warning":
            item.update({"severity": r["severity_text"], "area": r["area"]})
        else:
            item.update({"action": r["action"], "km": float(r["km"] or 0), "detections": r["detections"]})
        items.append(item)
    return {"items": items}


@router.get("/layers/traffic")
async def traffic_layer(session: AsyncSession = Depends(get_session)):
    """Latest TomTom speed per road (only the roads the traffic job samples), coloured by how
    far below free flow they are. Public; built in Postgres."""
    return await cache.cached(("map-traffic",), TRAFFIC_TTL_S, None, lambda: _traffic(session))


async def _traffic(session: AsyncSession):
    body = await db.scalar(
        session,
        f"""
        with latest as (
            select distinct on (t.segment_id) t.segment_id, t.ts, t.current_speed, t.freeflow_speed
            from traffic_snapshots t
            where t.ts > now() - interval '{TRAFFIC_WINDOW}'
            order by t.segment_id, t.ts desc
        )
        select json_build_object(
            'type', 'FeatureCollection',
            'features', coalesce(json_agg(json_build_object(
                'type', 'Feature',
                'geometry', ST_AsGeoJSON(ST_SimplifyPreserveTopology(s.geom, 0.0001), 5)::json,
                'properties', json_build_object(
                    'segment_id', s.id, 'name', s.name, 'ref', s.ref,
                    'speed', round(l.current_speed), 'freeflow', round(l.freeflow_speed),
                    'ratio', round(l.current_speed / nullif(l.freeflow_speed, 0), 2),
                    'ts', l.ts))), '[]'::json),
            'meta', json_build_object('updated_at', max(l.ts)))::text
        from latest l join road_segments s on s.id = l.segment_id""",
    )
    return db.json_response(body)
