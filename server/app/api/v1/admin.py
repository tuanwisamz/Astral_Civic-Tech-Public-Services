import csv
import io
from datetime import date, timedelta

from fastapi import APIRouter, Depends, File, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app import ingest
from app.core import db
from app.core.auth import ROLES, STAFF, CurrentUser, mirror_user, require_cron_secret, require_role
from app.core.config import get_settings
from app.core.db import get_session
from app.core.errors import ApiError
from app.ingest import maintenance, news, weather  # noqa: F401  (registers the jobs)
from app.ingest.schedule import job_health
from app.queries import priority as ranking
from app.queries.incidents import iso
from app.services import clerk, scope, usage
from app.services.domain import STATES

router = APIRouter(tags=["predictions", "admin", "internal"])

SCOPED_ROLES = ("officer", "viewer")
RTVM_COLUMNS = ["station_id", "route_ref", "state_code", "lat", "lng", "year", "adt", "heavy_pct"]
RTVM_MATCH_M = 1000
ACCIDENT_COLUMNS = ["date", "lat", "lng", "deaths", "injuries", "source_ref"]
ACCIDENT_MATCH_M = 200


class UserPatch(BaseModel):
    role: str | None = None
    state_code: str | None = None
    district_id: str | None = None
    agency_id: str | None = None


class AgencyPatch(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    contact: dict | None = None
    contract_valid_to: date | None = None
    last_verified: date | None = None


class OverrideIn(BaseModel):
    segment_id: int
    owner_agency_id: str | None = None
    maintainer_agency_id: str | None = None
    reason: str = Field(min_length=3, max_length=500)
    # What authoritative source the officer checked: road register, state road list, council map...
    evidence: str = Field(min_length=3, max_length=300)


class ConfirmIn(BaseModel):
    evidence: str = Field(min_length=3, max_length=300)


# --- users (spec §5.10) ---------------------------------------------------------------------


@router.get("/admin/users")
async def list_users(
    q: str | None = Query(default=None, max_length=200),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1),
    _: CurrentUser = Depends(require_role("admin")),
):
    page_size = min(page_size, 200)
    items = await clerk.list_users(q, page_size, (page - 1) * page_size)
    return {"items": items, "page": page, "page_size": page_size}


@router.patch("/admin/users/{clerk_id}")
async def update_user(clerk_id: str, body: UserPatch, _: CurrentUser = Depends(require_role("admin"))):
    changes = body.model_dump(exclude_unset=True)
    if "role" in changes and changes["role"] not in ROLES:
        raise ApiError(422, "VALIDATION_ERROR", f"Role must be one of: {', '.join(ROLES)}")
    if changes.get("state_code") and changes["state_code"] not in STATES:
        raise ApiError(422, "VALIDATION_ERROR", f"Unknown state code {changes['state_code']}")
    if changes.get("role") in SCOPED_ROLES and not changes.get("state_code") and not changes.get("agency_id"):
        raise ApiError(422, "VALIDATION_ERROR", "Officers and viewers need a state_code (or, for viewers, an agency)")
    if changes.get("role") in ("public", "admin"):
        # Public reporters and admins have no jurisdiction scope; clear any left over.
        changes = {"state_code": None, "district_id": None, "agency_id": None, **changes}
    if not changes:
        raise ApiError(422, "VALIDATION_ERROR", "Nothing to change")
    user = await clerk.update_scope(clerk_id, changes)
    await mirror_user(
        CurrentUser(**{k: user[k] for k in ("clerk_id", "role", "state_code", "district_id", "agency_id")})
    )
    return user


# --- predictions (T6.4) ---------------------------------------------------------------------


@router.get("/predictions/segments/{segment_id}")
async def segment_predictions(
    segment_id: int, user: CurrentUser = Depends(require_role(*STAFF)), session: AsyncSession = Depends(get_session)
):
    sc = await scope.for_user(session, user)
    await scope.ensure_segment_in_scope(session, sc, segment_id)
    items = await db.rows(
        session,
        """
        select p.hazard_type, p.horizon_days, round(p.probability::numeric, 3)::float as probability, p.risk_level,
               expand_factors(p.top_factors) as top_factors, p.model_version, p.generated_at,
               coalesce(mv.synthetic_share, 0) >= 0.5 as trained_on_demo_data,
               p.model_version like '%-rules-%' as relative
        from predictions p left join model_versions mv on mv.version = p.model_version
        where p.segment_id = :sid order by p.hazard_type, p.horizon_days""",
        sid=segment_id,
    )
    for i in items:
        i["generated_at"] = iso(i["generated_at"])
    return {"segment_id": segment_id, "items": items}


@router.get("/predictions/model-card")
async def model_card(_: CurrentUser = Depends(require_role(*STAFF)), session: AsyncSession = Depends(get_session)):
    models = await db.rows(
        session,
        """
        select hazard_type, version, algorithm, trained_at, training_rows, synthetic_share, metrics, features,
               limitations from model_versions where is_active order by hazard_type""",
    )
    for m in models:
        m["trained_at"] = iso(m["trained_at"])
        m["synthetic_share"] = float(m["synthetic_share"]) if m["synthetic_share"] is not None else None
    return {"models": models}


# --- agencies and jurisdiction (spec §5.10) ----------------------------------------------------


@router.get("/admin/agencies")
async def agencies(
    type: str | None = None,
    _: CurrentUser = Depends(require_role("admin")),
    session: AsyncSession = Depends(get_session),
):
    found = await db.rows(
        session,
        """
        select a.id::text as id, a.type, a.name, a.state_code, a.contact, a.contract_valid_to, a.last_verified,
               (select count(*) from road_segments s where s.owner_agency_id = a.id or s.maintainer_agency_id = a.id) as segments
        from agencies a where (cast(:type as text) is null or a.type = :type) order by a.type, a.name""",
        type=type,
    )
    for a in found:
        a["contract_valid_to"] = a["contract_valid_to"].isoformat() if a["contract_valid_to"] else None
        a["last_verified"] = a["last_verified"].isoformat() if a["last_verified"] else None
    return found


@router.patch("/admin/agencies/{agency_id}")
async def update_agency(
    agency_id: str,
    body: AgencyPatch,
    _: CurrentUser = Depends(require_role("admin")),
    session: AsyncSession = Depends(get_session),
):
    changes = body.model_dump(exclude_unset=True)
    if not changes:
        raise ApiError(422, "VALIDATION_ERROR", "Nothing to change")
    sets = ", ".join(f"{k} = :{k}" if k != "contact" else "contact = cast(:contact as jsonb)" for k in changes)
    found = await db.row(
        session,
        f"update agencies set {sets} where id = cast(:id as uuid) returning id::text as id, name",
        id=agency_id,
        **changes,
    )
    if found is None:
        raise ApiError(404, "NOT_FOUND", "Agency not found")
    await session.commit()
    return found


@router.get("/admin/jurisdiction-overrides")
async def overrides(_: CurrentUser = Depends(require_role("admin")), session: AsyncSession = Depends(get_session)):
    found = await db.rows(
        session,
        """
        select jo.segment_id, s.name as road, s.ref, o.name as owner, m.name as maintainer, jo.reason, jo.action,
               jo.evidence, jo.created_by, jo.created_at
        from jurisdiction_overrides jo join road_segments s on s.id = jo.segment_id
        left join agencies o on o.id = jo.owner_agency_id left join agencies m on m.id = jo.maintainer_agency_id
        order by jo.created_at desc""",
    )
    for f in found:
        f["created_at"] = iso(f["created_at"])
    return found


@router.post("/admin/jurisdiction-overrides", status_code=201)
async def add_override(
    body: OverrideIn,
    user: CurrentUser = Depends(require_role("admin", "officer")),
    session: AsyncSession = Depends(get_session),
):
    """Correct a segment's owner or maintainer. Officers may only correct roads in their own area."""
    sc = await scope.for_user(session, user)
    await scope.ensure_segment_in_scope(session, sc, body.segment_id)
    if not body.owner_agency_id and not body.maintainer_agency_id:
        raise ApiError(422, "VALIDATION_ERROR", "Give an owner or a maintainer")
    await session.execute(
        text("""
        insert into jurisdiction_overrides (segment_id, owner_agency_id, maintainer_agency_id, reason, created_by,
                                            action, evidence)
        values (:sid, cast(:o as uuid), cast(:m as uuid), :reason, :by, 'CORRECTED', :evidence)
        on conflict (segment_id) do update set owner_agency_id = excluded.owner_agency_id,
            maintainer_agency_id = excluded.maintainer_agency_id, reason = excluded.reason,
            created_by = excluded.created_by, created_at = now(), action = 'CORRECTED', evidence = excluded.evidence"""),
        {
            "sid": body.segment_id,
            "o": body.owner_agency_id,
            "m": body.maintainer_agency_id,
            "reason": body.reason,
            "by": user.clerk_id,
            "evidence": body.evidence,
        },
    )
    await session.execute(
        text("update road_segments set jurisdiction_source = 'OVERRIDE' where id = :sid"), {"sid": body.segment_id}
    )
    await session.commit()
    return {"segment_id": body.segment_id, "status": "saved"}


@router.post("/jurisdiction/{segment_id}/confirm", status_code=201)
async def confirm_owner(
    segment_id: int,
    body: ConfirmIn,
    user: CurrentUser = Depends(require_role("admin", "officer")),
    session: AsyncSession = Depends(get_session),
):
    """The officer checked the computed owner and maintainer against an authoritative source and
    they are right: the referral stops being provisional. A road corrected earlier stays counted
    as corrected; confirming it again only updates the evidence."""
    sc = await scope.for_user(session, user)
    await scope.ensure_segment_in_scope(session, sc, segment_id)
    await session.execute(
        text("""
        insert into jurisdiction_overrides (segment_id, owner_agency_id, maintainer_agency_id, reason, created_by,
                                            action, evidence)
        select s.id, s.owner_agency_id, s.maintainer_agency_id, 'Confirmed as computed', :by, 'CONFIRMED', :evidence
        from road_segments s where s.id = :sid
        on conflict (segment_id) do update set evidence = excluded.evidence, created_by = excluded.created_by,
            created_at = now()"""),
        {"sid": segment_id, "by": user.clerk_id, "evidence": body.evidence},
    )
    await session.commit()
    return {"segment_id": segment_id, "referral_status": "CONFIRMED"}


PROVISIONAL_SQL = "not exists (select 1 from jurisdiction_overrides x where x.segment_id = s.id)"


@router.get("/admin/jurisdiction-checks/summary")
async def jurisdiction_checks(
    user: CurrentUser = Depends(require_role("admin")), session: AsyncSession = Depends(get_session)
):
    """How much of the ownership has been checked, how often the computed answer was wrong (the
    spec §10 accuracy figure), and the highest-priority roads still provisional."""
    by_class = await db.rows(
        session,
        """
        select s.road_class, count(*) as segments, count(jo.segment_id) as checked,
               count(*) filter (where jo.action = 'CORRECTED') as corrected
        from road_segments s left join jurisdiction_overrides jo on jo.segment_id = s.id
        group by s.road_class order by count(*) desc""",
    )
    total = sum(r["segments"] for r in by_class)
    checked = sum(r["checked"] for r in by_class)
    corrected = sum(r["corrected"] for r in by_class)
    sc = await scope.for_user(session, user)
    profile = await ranking.default_profile(session)
    first, _ = await ranking.rank(session, profile["weights"], sc.sql, PROVISIONAL_SQL, sc.params, limit=20)
    return {
        "segments": total,
        "checked": checked,
        "corrected": corrected,
        "checked_share": round(checked / total, 4) if total else None,
        "correct_share": round((checked - corrected) / checked, 4) if checked else None,
        "by_class": by_class,
        "check_first": [
            {k: r[k] for k in ("segment_id", "name", "ref", "road_class", "district", "owner", "maintainer", "score")}
            for r in first
        ],
    }


# --- evidence for the judges: ranking feedback and reporting performance ---------------------


@router.get("/admin/ranking-feedback/summary")
async def ranking_feedback(
    _: CurrentUser = Depends(require_role("admin")), session: AsyncSession = Depends(get_session)
):
    """How often officers agree with the ranking, which way they think it is wrong, and the roads
    with the most disagreement (with their notes)."""
    totals = await db.row(
        session,
        """
        select count(*) as votes, count(*) filter (where agrees) as agree,
               count(distinct clerk_id) as people, count(distinct segment_id) as roads
        from ranking_feedback""",
    )
    reasons = await db.rows(
        session,
        "select reason, count(*) as n from ranking_feedback where not agrees group by reason order by n desc",
    )
    roads = await db.rows(
        session,
        """
        select f.segment_id, s.name, s.ref, s.road_class, d.name as district,
               count(*) filter (where not f.agrees) as disagree, count(*) filter (where f.agrees) as agree,
               (array_agg(f.reason order by f.created_at desc) filter (where not f.agrees)) as reasons,
               (array_agg(f.note order by f.created_at desc) filter (where f.note is not null)) as notes
        from ranking_feedback f join road_segments s on s.id = f.segment_id
        left join districts d on d.id = s.district_id
        group by f.segment_id, s.name, s.ref, s.road_class, d.name
        having count(*) filter (where not f.agrees) > 0
        order by disagree desc, agree, f.segment_id limit 10""",
    )
    votes = int(totals["votes"])
    return {
        "votes": votes,
        "people": int(totals["people"]),
        "roads": int(totals["roads"]),
        "agree_share": round(int(totals["agree"]) / votes, 4) if votes else None,
        "reasons": {r["reason"]: int(r["n"]) for r in reasons},
        "most_disagreed": [{**r, "notes": (r["notes"] or [])[:5]} for r in roads],
    }


GOAL_SECONDS = 60  # spec G5: a public report with a photo in under 60 seconds


@router.get("/admin/usability/summary")
async def usability(
    days: int = Query(default=7, ge=1, le=365),
    start: date | None = None,
    end: date | None = None,
    _: CurrentUser = Depends(require_role("admin")),
    session: AsyncSession = Depends(get_session),
):
    """Reporting performance, photo to submit, overall and by UI language. A date range (start to
    end, inclusive, Malaysia time) reads one test session on its own; otherwise the last `days`.
    A retaken photo starts a new attempt, so success counts attempts, not people."""
    if start is not None:
        until = (end or start) + timedelta(days=1)
        window = (
            "started_at >= cast(:start as date) at time zone 'Asia/Kuala_Lumpur'"
            " and started_at < cast(:until as date) at time zone 'Asia/Kuala_Lumpur'"
        )
        params = {"start": start, "until": until}
    else:
        window = "started_at > now() - make_interval(days => :days)"
        params = {"days": days}
    found = await db.rows(
        session,
        f"""
        with t as (
            select language, submitted_at, extract(epoch from submitted_at - started_at) as secs
            from report_timings where {window}
        )
        select grouping(language) = 1 as overall, language, count(*) as started, count(submitted_at) as submitted,
               percentile_cont(0.5) within group (order by secs) as median_s,
               percentile_cont(0.9) within group (order by secs) as p90_s,
               count(*) filter (where secs < :goal) as under_goal
        from t group by grouping sets ((language), ())""",
        goal=GOAL_SECONDS,
        **params,
    )

    def view(r: dict | None) -> dict:
        if r is None:
            return {
                "started": 0,
                "submitted": 0,
                "success_rate": None,
                "median_s": None,
                "p90_s": None,
                "under_goal_share": None,
            }
        started, submitted = int(r["started"]), int(r["submitted"])
        return {
            "started": started,
            "submitted": submitted,
            "success_rate": round(submitted / started, 4) if started else None,
            "median_s": None if r["median_s"] is None else round(float(r["median_s"]), 1),
            "p90_s": None if r["p90_s"] is None else round(float(r["p90_s"]), 1),
            "under_goal_share": round(int(r["under_goal"]) / submitted, 4) if submitted else None,
        }

    overall = next((r for r in found if r["overall"]), None)
    return {
        "goal_seconds": GOAL_SECONDS,
        "window": {"start": start, "end": end or start} if start else {"days": days},
        "overall": view(overall),
        "by_language": {(r["language"] or "unknown"): view(r) for r in found if not r["overall"]},
    }


# --- RTVM import (T1.7) ---------------------------------------------------------------------


@router.post("/admin/import/rtvm")
async def import_rtvm(
    file: UploadFile = File(...),
    _: CurrentUser = Depends(require_role("admin")),
    session: AsyncSession = Depends(get_session),
):
    """Census stations from the JKR Road Traffic Volume Malaysia report, matched to the nearest
    segment on the same route within 1 km. Unmatched stations are listed for a person to check."""
    raw = (await file.read()).decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(raw))
    if reader.fieldnames is None or set(RTVM_COLUMNS) - set(reader.fieldnames):
        raise ApiError(422, "VALIDATION_ERROR", f"CSV needs the columns: {', '.join(RTVM_COLUMNS)}")
    rows = list(reader)
    matched, unmatched = 0, []
    for r in rows:
        try:
            lat, lng, adt = float(r["lat"]), float(r["lng"]), int(float(r["adt"]))
            heavy = float(r["heavy_pct"]) / (100 if float(r["heavy_pct"]) > 1 else 1)
        except ValueError:
            unmatched.append({"station_id": r.get("station_id"), "reason": "bad number"})
            continue
        ref = r["route_ref"].upper().replace(" ", "").removeprefix("FT")
        updated = await db.scalar(
            session,
            """
            with target as (
                select s.id from road_segments s
                where upper(replace(coalesce(s.ref, ''), ' ', '')) in (:ref, 'FT' || :ref)
                  and ST_DWithin(s.geom::geography, ST_SetSRID(ST_Point(:lng, :lat), 4326)::geography, :m)
                order by s.geom <-> ST_SetSRID(ST_Point(:lng, :lat), 4326) limit 1)
            update road_segments s set adt = :adt, heavy_pct = :heavy, adt_source = 'RTVM ' || :year
            from target where s.id = target.id returning s.id""",
            ref=ref,
            lat=lat,
            lng=lng,
            m=RTVM_MATCH_M,
            adt=adt,
            heavy=heavy,
            year=r["year"],
        )
        if updated:
            matched += 1
        else:
            unmatched.append({"station_id": r.get("station_id"), "reason": "no segment on this route within 1 km"})
    await session.commit()
    return {"rows": len(rows), "matched_segments": matched, "unmatched": unmatched}


# --- accident import (police records) ------------------------------------------------------


@router.post("/admin/import/accidents")
async def import_accidents(
    file: UploadFile = File(...),
    _: CurrentUser = Depends(require_role("admin")),
    session: AsyncSession = Depends(get_session),
):
    """Road crashes from police (PDRM) or MIROS records: one row per crash, snapped to the nearest
    Perak road within 200 m. They feed the safety score (3 years). A rerun with the same
    source_ref replaces nothing: rows already imported under that reference are skipped."""
    raw = (await file.read()).decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(raw))
    if reader.fieldnames is None or set(ACCIDENT_COLUMNS) - set(reader.fieldnames):
        raise ApiError(422, "VALIDATION_ERROR", f"CSV needs the columns: {', '.join(ACCIDENT_COLUMNS)}")
    rows = list(reader)
    matched, skipped, unmatched = 0, 0, []
    for n, r in enumerate(rows, start=2):  # row 1 is the header
        try:
            day = date.fromisoformat(r["date"].strip())
            lat, lng = float(r["lat"]), float(r["lng"])
            deaths, injuries = int(float(r["deaths"] or 0)), int(float(r["injuries"] or 0))
        except ValueError:
            unmatched.append({"row": n, "source_ref": r.get("source_ref"), "reason": "bad date or number"})
            continue
        ref = (r.get("source_ref") or "").strip() or None
        if ref and await db.scalar(session, "select 1 from accidents where source_url = :ref", ref=ref):
            skipped += 1
            continue
        created = await db.scalar(
            session,
            """
            with pt as (select ST_SetSRID(ST_Point(:lng, :lat), 4326) as g),
            target as (
                select s.id from road_segments s, pt
                where ST_DWithin(s.geom::geography, pt.g::geography, :m)
                order by s.geom <-> pt.g limit 1)
            insert into accidents (segment_id, occurred_on, deaths, injuries, source, source_url, geom)
            select target.id, :day, :deaths, :injuries, 'POLICE', :ref, pt.g from target, pt
            returning id""",
            lat=lat,
            lng=lng,
            m=ACCIDENT_MATCH_M,
            day=day,
            deaths=deaths,
            injuries=injuries,
            ref=ref,
        )
        if created:
            matched += 1
        else:
            unmatched.append({"row": n, "source_ref": ref, "reason": "no Perak road within 200 m"})
    await session.commit()
    if matched:
        await session.execute(text("refresh materialized view concurrently segment_components"))
        await session.commit()
    return {"rows": len(rows), "imported": matched, "already_imported": skipped, "unmatched": unmatched}


# --- data sources and jobs (T5.6) -----------------------------------------------------------

QUOTAS = {"tomtom": 2500, "open_meteo": 10000, "nominatim": None, "gemini": None}


@router.get("/admin/data-sources")
async def data_sources(_: CurrentUser = Depends(require_role("admin")), session: AsyncSession = Depends(get_session)):
    last = await db.rows(
        session,
        """
        select distinct on (job) job, started_at, finished_at, status, items, quota_used, error
        from job_runs order by job, id desc""",
    )
    by_job = {r["job"]: r for r in last}
    health = {h["job"]: h for h in await job_health(session)}
    jobs = []
    for name in sorted(ingest.REGISTRY):
        r = by_job.get(name)
        h = health[name]
        jobs.append(
            {
                "job": name,
                "last_run": iso(r["finished_at"] or r["started_at"]) if r else None,
                "status": r["status"] if r else "NEVER_RUN",
                "items": r["items"] if r else 0,
                "quota_used": r["quota_used"] if r else 0,
                "error": r["error"] if r else None,
                "stale_after_hours": h["stale_after_hours"],
                "last_ok": iso(h["last_ok"]),
                "stale": h["stale"],
                "stuck": h["stuck"],
            }
        )
    quotas = {}
    for counter, limit in QUOTAS.items():
        quotas[f"{counter}_today"] = {
            "used": await usage.today(session, counter),
            "limit": limit if limit is not None else "free tier",
        }
    return {"jobs": jobs, "quotas": quotas}


@router.post("/internal/jobs/{name}", dependencies=[Depends(require_cron_secret)])
async def run_job(name: str, session: AsyncSession = Depends(get_session)):
    if name not in ingest.REGISTRY:
        raise ApiError(404, "NOT_FOUND", f"Unknown job {name}. Known: {', '.join(sorted(ingest.REGISTRY))}")
    result = await ingest.run(session, name, attempts=3)
    if result["status"] != "OK":
        raise ApiError(503, "UPSTREAM_UNAVAILABLE", f"Job {name} failed", result)
    return result


@router.post("/admin/jobs/{name}")
async def run_job_as_admin(
    name: str, _: CurrentUser = Depends(require_role("admin")), session: AsyncSession = Depends(get_session)
):
    """The Admin page's "Run now" button."""
    if name not in ingest.REGISTRY:
        raise ApiError(404, "NOT_FOUND", f"Unknown job {name}")
    return await ingest.run(session, name)


@router.get("/admin/environment")
async def environment(_: CurrentUser = Depends(require_role("admin"))):
    s = get_settings()
    return {
        "app_env": s.app_env,
        "gemini_vision": s.gemini_model_vision,
        "gemini_lite": s.gemini_model_lite,
        "reddit_configured": bool(s.reddit_client_id),
        "tomtom_configured": bool(s.tomtom_api_key),
    }
