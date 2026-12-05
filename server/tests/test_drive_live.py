"""Drive & Record and the live-map extras (summary strip, activity feed, traffic layer)."""

import json

import pytest

from app.services import gemini
from tests.conftest import sql
from tests.test_api import JPEG, ON_FT1, ON_TAMBUN

OFF_ROAD = {"lat": 4.7000, "lng": 101.2000}  # inside Perak's box, nowhere near a fixture road


def _check(index, hazard=None, confidence=0.0, severity=3):
    return gemini.FrameCheck(index=index, hazard_type=hazard, severity=severity, confidence=confidence,
                             reason="test", faces_visible=False, plates_visible=False)


@pytest.fixture
def fake_frames(monkeypatch):
    """Gemini answers with whatever the test puts in `answers` (one FrameCheck per frame)."""
    answers: list = []

    async def classify(session, images, mime):
        await gemini.usage.bump(session, "gemini")
        return answers[: len(images)]

    monkeypatch.setattr(gemini, "classify_frames", classify)
    return answers


def _batch(client, drive_id, points, trail=None):
    meta = {"frames": [{**p, "accuracy_m": 8} for p in points],
            "trail": trail or [[p["lng"], p["lat"]] for p in points]}
    return client.post(
        f"/api/v1/drive/sessions/{drive_id}/frames",
        data={"meta": json.dumps(meta)},
        files=[("images", (f"f{i}.jpg", JPEG, "image/jpeg")) for i in range(len(points))],
    )


def test_drive_is_for_officers_and_admins(api):
    assert api("public").post("/api/v1/drive/sessions").status_code == 403
    assert api("viewer", "A").post("/api/v1/drive/sessions").status_code == 403
    assert api("officer", "A").post("/api/v1/drive/sessions").status_code == 201
    assert api("admin").post("/api/v1/drive/sessions").status_code == 201


def test_detection_becomes_reported_drive_incident_and_trail_is_kept(api, fake_frames):
    c = api("officer", "A")
    drive_id = c.post("/api/v1/drive/sessions").json()["id"]
    fake_frames[:] = [_check(0), _check(1, "POTHOLE", 0.9, 4), _check(2, "POTHOLE", 0.3)]
    second = {"lat": 4.5960, "lng": 101.0860}
    r = _batch(c, drive_id, [ON_FT1, second, ON_FT1])
    assert r.status_code == 200, r.text
    outcomes = [x["outcome"] for x in r.json()["results"]]
    assert outcomes == ["none", "created", "none"]  # low confidence is not kept
    assert r.json()["budget"]["used"] == 1
    created = asyncio_rows("select source, status, severity, photo_path from incidents")
    assert len(created) == 1
    inc = created[0]
    assert (inc["source"], inc["status"], inc["severity"]) == ("DRIVE", "REPORTED", 4)
    assert inc["photo_path"].endswith(".webp")
    session = asyncio_rows("select frames_checked, detections, distance_m, ST_NPoints(trail) as n from drive_sessions")[0]
    assert (session["frames_checked"], session["detections"], session["n"]) == (3, 1, 3)
    assert float(session["distance_m"]) > 100

    # The same pothole seen again on the next pass is a confirmation, not a second incident.
    fake_frames[:] = [_check(0, "POTHOLE", 0.8)]
    again = _batch(c, drive_id, [second]).json()["results"][0]
    assert again["outcome"] == "confirmed"
    assert asyncio_rows("select confirmations from incidents")[0]["confirmations"] == 2


def test_off_road_detection_is_not_recorded(api, fake_frames):
    c = api("officer", "A")
    drive_id = c.post("/api/v1/drive/sessions").json()["id"]
    fake_frames[:] = [_check(0, "POTHOLE", 0.95)]
    assert _batch(c, drive_id, [OFF_ROAD]).json()["results"][0]["outcome"] == "off_road"
    assert asyncio_rows("select count(*) as n from incidents")[0]["n"] == 0


def test_budget_runs_out_but_manual_button_still_works(api, fake_frames, monkeypatch):
    monkeypatch.setenv("DRIVE_AI_DAILY_LIMIT", "1")
    c = api("officer", "A")
    drive_id = c.post("/api/v1/drive/sessions").json()["id"]
    fake_frames[:] = [_check(0)]
    assert _batch(c, drive_id, [ON_FT1]).status_code == 200
    spent = _batch(c, drive_id, [ON_FT1])
    assert spent.status_code == 429 and spent.json()["error"]["code"] == "AI_BUDGET"
    manual = c.post(f"/api/v1/drive/sessions/{drive_id}/manual",
                    data={**ON_TAMBUN, "accuracy_m": 5}, files={"image": ("m.jpg", JPEG, "image/jpeg")})
    assert manual.status_code == 201 and manual.json()["outcome"] == "created"
    assert asyncio_rows("select source, status from incidents")[0] == {"source": "DRIVE", "status": "REPORTED"}


def test_someone_elses_or_ended_drive_is_refused(api, fake_frames):
    mine = api("officer", "A").post("/api/v1/drive/sessions").json()["id"]
    assert api("admin").post(f"/api/v1/drive/sessions/{mine}/end").status_code == 404
    c = api("officer", "A")
    assert c.post(f"/api/v1/drive/sessions/{mine}/end").status_code == 200
    fake_frames[:] = [_check(0)]
    assert _batch(c, mine, [ON_FT1]).status_code == 409


def test_summary_and_feed_are_public_and_carry_no_people(api, fake_frames):
    c = api("officer", "A")
    drive_id = c.post("/api/v1/drive/sessions").json()["id"]
    fake_frames[:] = [_check(0, "POTHOLE", 0.9)]
    _batch(c, drive_id, [ON_FT1])

    public = api("public")
    s = public.get("/api/v1/map/summary")
    assert s.status_code == 200
    body = s.json()
    assert body["open"]["POTHOLE"] == 1 and body["recorded_today"] == 1 and body["drive_to_verify"] == 1
    assert body["drives_active"] == 1

    feed = public.get("/api/v1/map/feed").json()["items"]
    kinds = {i["kind"] for i in feed}
    assert {"incident", "drive"} <= kinds
    created = next(i for i in feed if i["kind"] == "incident")
    assert created["action"] == "CREATE" and created["source"] == "DRIVE" and created["road_name"]
    text = json.dumps(feed)
    assert "dev-officer" not in text  # no actor / reporter identity


def test_traffic_layer_shows_latest_speed(api):
    asyncio_rows("""insert into traffic_snapshots (segment_id, ts, current_speed, freeflow_speed, confidence) values
                    (1, now() - interval '3 hours', 60, 80, 1), (1, now() - interval '1 hour', 20, 80, 1)""")
    fc = api("public").get("/api/v1/map/layers/traffic").json()
    assert len(fc["features"]) == 1
    props = fc["features"][0]["properties"]
    assert props["speed"] == 20 and props["ratio"] == 0.25


def asyncio_rows(query: str) -> list[dict]:
    import asyncio

    return [dict(r) for r in asyncio.run(sql(query))]
