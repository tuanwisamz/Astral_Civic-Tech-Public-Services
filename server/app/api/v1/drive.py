"""Drive & Record: officers and admins scan roads with the phone camera while driving.

The phone sends a batch of up to 6 frames (one every ~25 m travelled) with GPS. One Gemini call
checks the whole batch, within a shared daily budget (DRIVE_AI_DAILY_LIMIT). Only frames showing a
hazard are kept: each becomes a REPORTED incident (source DRIVE) for an officer to verify, or a
confirmation of an open one nearby. Other frames are never stored. A passenger can also press
"Pothole here", which needs no AI. The GPS trail is kept so the map can show what was scanned.
"""

import json
import secrets
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, File, Form, UploadFile
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import db
from app.core.auth import CurrentUser, require_role
from app.core.config import get_settings
from app.core.db import get_session
from app.core.errors import ApiError
from app.queries import incidents, segments
from app.services import gemini, photos, storage, usage

router = APIRouter(prefix="/drive", tags=["drive"])

MAX_FRAMES = 6
MIN_CONFIDENCE = 0.6
MAX_GPS_ACCURACY_M = 50
BUDGET_COUNTER = "drive_ai"
officer = require_role("officer", "admin")


class FrameMeta(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    accuracy_m: float = Field(ge=0)
    captured_at: datetime | None = None


class BatchMeta(BaseModel):
    frames: list[FrameMeta] = Field(max_length=MAX_FRAMES)
    # GPS points [lng, lat] driven since the last batch, starting with the last point already sent.
    trail: list[tuple[float, float]] = Field(default_factory=list, max_length=500)


async def budget(session: AsyncSession) -> dict:
    return {"used": await usage.today(session, BUDGET_COUNTER), "limit": get_settings().drive_ai_daily_limit}


async def _own_session(session: AsyncSession, drive_id: str, user: CurrentUser) -> dict:
    row = await db.row(
        session,
        "select id::text as id, ended_at from drive_sessions where id = cast(:id as uuid) and clerk_id = :uid",
        id=drive_id,
        uid=user.clerk_id,
    )
    if row is None:
        raise ApiError(404, "NOT_FOUND", "Drive not found")
    if row["ended_at"] is not None:
        raise ApiError(409, "DRIVE_ENDED", "This drive has ended. Start a new one.")
    return row


@router.get("/budget")
async def get_budget(_: CurrentUser = Depends(officer), session: AsyncSession = Depends(get_session)):
    return await budget(session)


@router.post("/sessions", status_code=201)
async def start(user: CurrentUser = Depends(officer), session: AsyncSession = Depends(get_session)):
    drive_id = await db.scalar(
        session, "insert into drive_sessions (clerk_id) values (:uid) returning id::text", uid=user.clerk_id
    )
    await session.commit()
    return {"id": drive_id, "budget": await budget(session), "max_frames": MAX_FRAMES}


@router.post("/sessions/{drive_id}/end")
async def end(drive_id: str, user: CurrentUser = Depends(officer), session: AsyncSession = Depends(get_session)):
    await _own_session(session, drive_id, user)
    row = await db.row(
        session,
        """update drive_sessions set ended_at = now(), last_seen_at = now() where id = cast(:id as uuid)
           returning round(distance_m) as distance_m, frames_checked, detections""",
        id=drive_id,
    )
    await session.commit()
    return {"distance_m": float(row["distance_m"]), "frames_checked": row["frames_checked"], "detections": row["detections"]}


async def _extend_trail(session: AsyncSession, drive_id: str, points: list[tuple[float, float]]) -> float:
    """Appends the driven points to the trail; returns the distance they add, in metres."""
    if len(points) < 2:
        await db.rows(session, "update drive_sessions set last_seen_at = now() where id = cast(:id as uuid) returning id", id=drive_id)
        return 0.0
    wkt ="LINESTRING(" + ", ".join(f"{lng:.6f} {lat:.6f}" for lng, lat in points) + ")"
    added = await db.scalar(
        session,
        """
        with piece as (select ST_GeomFromText(:wkt, 4326) as g)
        update drive_sessions d set
            trail = case when d.trail is null then piece.g else ST_MakeLine(d.trail, piece.g) end,
            distance_m = d.distance_m + ST_Length(piece.g::geography),
            last_seen_at = now()
        from piece where d.id = cast(:id as uuid)
        returning ST_Length(piece.g::geography)""",
        wkt=wkt,
        id=drive_id,
    )
    return float(added or 0)


async def _record(
    session: AsyncSession,
    user: CurrentUser,
    image: bytes,
    meta: FrameMeta,
    hazard_type: str,
    severity: int,
    description: str,
    ai: dict | None,
    confidence: float | None,
) -> dict:
    """Turn one kept frame into an incident (REPORTED, source DRIVE) or a confirmation."""
    try:
        seg, _ = await segments.nearest(session, meta.lat, meta.lng)
    except ApiError as exc:  # OUTSIDE_COVERAGE / NOT_ON_ROAD: nothing to attach it to
        return {"outcome": "off_road", "code": exc.code}
    dup = await incidents.find_duplicate(session, hazard_type, meta.lat, meta.lng)
    if dup:
        await incidents.confirm(session, dup, user.clerk_id)
        return {"outcome": "confirmed", "ref_no": dup["ref_no"], "incident_id": dup["id"]}
    path = f"{datetime.now(UTC):%Y/%m}/drv_{secrets.token_hex(8)}.webp"
    await storage.upload(path, image, "image/webp")
    created = await incidents.create(
        session,
        hazard_type=hazard_type,
        severity=severity,
        lat=meta.lat,
        lng=meta.lng,
        segment=seg,
        source="DRIVE",
        actor=user.clerk_id,
        description=description[:300],
        photo_path=path,
        ai_result=ai,
        confidence=confidence,
        status="REPORTED",
        gps_lat=meta.lat,
        gps_lng=meta.lng,
        gps_accuracy_m=meta.accuracy_m,
        captured_at=meta.captured_at,
    )
    return {"outcome": "created", "ref_no": created["ref_no"], "incident_id": created["id"]}


def _parse_meta(raw: str) -> BatchMeta:
    try:
        return BatchMeta.model_validate(json.loads(raw))
    except (ValueError, ValidationError) as exc:
        raise ApiError(422, "VALIDATION_ERROR", "Frame details are missing or malformed") from exc


@router.post("/sessions/{drive_id}/frames")
async def frames(
    drive_id: str,
    images: list[UploadFile] | None = File(default=None),
    meta: str = Form(...),
    user: CurrentUser = Depends(officer),
    session: AsyncSession = Depends(get_session),
):
    """One batch of auto-captured frames. A batch with no frames only extends the trail: the
    phone keeps sending those once the AI budget is used up (and uses the manual button)."""
    info = _parse_meta(meta)
    images = images or []
    if len(images) > MAX_FRAMES or len(images) != len(info.frames):
        raise ApiError(422, "VALIDATION_ERROR", f"Send up to {MAX_FRAMES} frames, each with its GPS fix")
    await _own_session(session, drive_id, user)
    await _extend_trail(session, drive_id, info.trail)
    await session.commit()
    limit = get_settings().drive_ai_daily_limit
    if not images:
        return {"results": [], "budget": await budget(session)}

    used = await usage.bump(session, BUDGET_COUNTER)
    if used > limit:
        await usage.bump(session, BUDGET_COUNTER, by=-1)
        await session.commit()
        raise ApiError(429, "AI_BUDGET", "Today's AI checks for Drive & Record are used up. Use the Pothole here button.",
                       {"used": limit, "limit": limit}, headers={"Retry-After": str(usage.seconds_to_midnight())})
    await session.commit()  # the budget is spent once the call is made, even if a later step fails

    cleaned = [photos.clean(await f.read()) for f in images]
    usable = [i for i, m in enumerate(info.frames) if m.accuracy_m <= MAX_GPS_ACCURACY_M]
    checks = await gemini.classify_frames(session, cleaned, "image/webp")

    results, detections = [], 0
    for i, check in enumerate(checks):
        out = {"index": i, "hazard_type": check.hazard_type, "confidence": round(check.confidence, 2),
               "reason": check.reason, "outcome": "none"}
        if check.hazard_type and check.confidence >= MIN_CONFIDENCE:
            if i not in usable:
                out["outcome"] = "gps_too_coarse"
            else:
                out.update(await _record(
                    session, user, cleaned[i], info.frames[i], check.hazard_type, check.severity,
                    f"Detected on an officer drive: {check.reason}", check.model_dump(), check.confidence,
                ))
                detections += out["outcome"] == "created"
        results.append(out)
    await db.rows(
        session,
        """update drive_sessions set frames_checked = frames_checked + :n, detections = detections + :d
           where id = cast(:id as uuid) returning id""",
        n=len(images),
        d=detections,
        id=drive_id,
    )
    await session.commit()
    return {"results": results, "budget": {"used": used, "limit": limit}}


@router.post("/sessions/{drive_id}/manual", status_code=201)
async def manual(
    drive_id: str,
    image: UploadFile = File(...),
    lat: float = Form(..., ge=-90, le=90),
    lng: float = Form(..., ge=-180, le=180),
    accuracy_m: float = Form(..., ge=0),
    hazard_type: str = Form(default="POTHOLE", pattern="^(POTHOLE|FALLEN_TREE|SINKHOLE)$"),
    user: CurrentUser = Depends(officer),
    session: AsyncSession = Depends(get_session),
):
    """The "Pothole here" button: no AI, the officer's eyes. Lands as REPORTED for verification."""
    await _own_session(session, drive_id, user)
    if accuracy_m > MAX_GPS_ACCURACY_M:
        raise ApiError(422, "GPS_TOO_COARSE", "GPS is too rough here. Wait for a better fix.", {"accuracy_m": accuracy_m})
    meta = FrameMeta(lat=lat, lng=lng, accuracy_m=accuracy_m, captured_at=datetime.now(UTC))
    out = await _record(
        session, user, photos.clean(await image.read()), meta, hazard_type, 3,
        "Marked on an officer drive (Pothole here button)", None, None,
    )
    if out["outcome"] == "off_road":
        raise ApiError(422, out["code"], "That spot isn't on a Perak road we know")
    await db.rows(
        session,
        "update drive_sessions set detections = detections + :d, last_seen_at = now() where id = cast(:id as uuid) returning id",
        d=int(out["outcome"] == "created"),
        id=drive_id,
    )
    await session.commit()
    return out
