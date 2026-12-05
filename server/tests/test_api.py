"""API tests against the PostGIS test database (see conftest.py)."""

import asyncio
import io
from datetime import UTC, datetime, timedelta

import pytest
from PIL import Image

from app.services import sla
from tests.conftest import sql

ON_FT1 = {"lat": 4.5950, "lng": 101.0850}  # on segment 1, Jalan Sultan Azlan Shah
ON_TAMBUN = {"lat": 4.6125, "lng": 101.1250}  # on segment 2, Jalan Tambun
KINTA_BBOX = "100.9,4.3,101.3,4.9"


def _jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), "grey").save(buf, format="JPEG")
    return buf.getvalue()


JPEG = _jpeg()


def photo_check(client, at=ON_FT1, gps=None, accuracy=8.0, token=None, photo=None, headers=None):
    """What the in-app camera does (U3): get a capture token, then send the photo with the GPS fix."""
    token = token or client.post("/api/v1/reports/capture-start").json()["capture_token"]
    gps = gps or at
    return client.post(
        "/api/v1/reports/analyze",
        data={**at, "capture_token": token, "gps_lat": gps["lat"], "gps_lng": gps["lng"], "gps_accuracy_m": accuracy},
        files={"photo": photo or ("p.jpg", JPEG, "image/jpeg")},
        headers=headers,
    )


def _blank_png(side: int) -> tuple[str, bytes, str]:
    """A 1-bit PNG: tiny on disk however large the canvas it declares."""
    buf = io.BytesIO()
    Image.new("1", (side, side)).save(buf, format="PNG", optimize=True)
    return ("p.png", buf.getvalue(), "image/png")


def analysis_id(client, at=ON_FT1) -> str:
    res = photo_check(client, at)
    body = res.json()
    # Without Gemini (tests), the check falls back to manual but still keeps the photo (T4.5).
    return body["analysis_id"] if res.status_code == 200 else body["error"]["details"]["analysis_id"]


def report(client, hazard="POTHOLE", severity=3, at=ON_FT1, **extra):
    if "analysis_id" not in extra:
        extra["analysis_id"] = analysis_id(client, at)
    body = {"hazard_type": hazard, "severity": severity, **at, "reporter_name": "Aina Test", **extra}
    return client.post("/api/v1/reports", json=body)


# --- basics -------------------------------------------------------------------------------


def test_health_reports_postgis(api):
    body = api().get("/api/v1/health").json()
    assert body["database"]["ok"] and body["database"]["postgis"].startswith("3.")


def test_error_envelope_and_auth(api):
    assert api().get("/api/v1/dashboard/summary").json()["error"]["code"] == "UNAUTHENTICATED"
    assert api("public").get("/api/v1/dashboard/summary").json()["error"]["code"] == "FORBIDDEN"
    assert api().get("/api/v1/map/incidents", params={"bbox": "x"}).json()["error"]["code"] == "VALIDATION_ERROR"


def test_districts_from_database(api):
    assert [d["name"] for d in api().get("/api/v1/meta/districts", params={"state": "A"}).json()] == ["Kinta"]


# --- who owns this road (M2) ----------------------------------------------------------------


def test_locate_returns_owner_and_maintainer(api):
    body = api().get("/api/v1/segments/locate", params=ON_FT1).json()
    assert body["name"] == "Jalan Sultan Azlan Shah" and body["road_class"] == "FEDERAL"
    assert body["owner"]["name"] == "JKR Daerah Kinta"
    assert body["maintainer"]["name"] == "Belati Wangsa (M) Sdn Bhd"
    assert body["distance_m"] < 50


def test_locate_off_road_and_outside_coverage(api):
    c = api()
    far = c.get("/api/v1/segments/locate", params={"lat": 4.70, "lng": 101.20}).json()["error"]
    assert far["code"] == "NOT_ON_ROAD" and far["details"]["distance_m"] > 50
    assert (
        c.get("/api/v1/segments/locate", params={"lat": 1.30, "lng": 103.80}).json()["error"]["code"]
        == "OUTSIDE_COVERAGE"
    )


def test_override_wins_over_computed_owner(api):
    admin = api("admin")
    res = admin.post(
        "/api/v1/admin/jurisdiction-overrides",
        json={
            "segment_id": 3,
            "owner_agency_id": "10000000-0000-4000-8000-000000000002",
            "reason": "Handed over to JKR",
            "evidence": "JKR Perak state road list 2026",
        },
    )
    assert res.status_code == 201
    assert admin.get("/api/v1/segments/3").json()["owner"]["name"] == "JKR Daerah Kinta"


# --- provisional referrals (judge feedback) -------------------------------------------------


def test_referrals_start_provisional_everywhere(api):
    # api() switches the signed-in role for every client, so each role's calls are grouped.
    assert api().get("/api/v1/segments/locate", params=ON_FT1).json()["referral_status"] == "PROVISIONAL"
    officer = api("officer", "A")
    assert officer.get("/api/v1/segments/1").json()["check"] is None
    assert {i["referral_status"] for i in officer.get("/api/v1/priority").json()["items"]} == {"PROVISIONAL"}
    feats = officer.get("/api/v1/map/segments", params={"bbox": "100,1,105,7", "zoom": 15}).json()["features"]
    assert {f["properties"]["referral_status"] for f in feats} == {"PROVISIONAL"}
    assert officer.get("/api/v1/priority/export").text.splitlines()[0].endswith(",refer_to,referral_status")


def test_confirming_an_owner_ends_the_provisional_referral(api):
    officer = api("officer", "A")
    res = officer.post("/api/v1/jurisdiction/1/confirm", json={"evidence": "JKR federal road register"})
    assert res.status_code == 201
    ranked = {i["segment_id"]: i["referral_status"] for i in officer.get("/api/v1/priority").json()["items"]}
    assert ranked[1] == "CONFIRMED" and ranked[2] == "PROVISIONAL"
    body = api().get("/api/v1/segments/locate", params=ON_FT1).json()
    assert body["referral_status"] == "CONFIRMED" and body["owner"]["name"] == "JKR Daerah Kinta"
    assert body["check"]["action"] == "CONFIRMED" and body["check"]["evidence"] == "JKR federal road register"


def test_confirming_needs_evidence_and_the_officers_own_area(api):
    assert api("officer", "A").post("/api/v1/jurisdiction/1/confirm", json={}).status_code == 422
    out = api("officer", "KUL").post("/api/v1/jurisdiction/1/confirm", json={"evidence": "Site visit"})
    assert out.status_code == 403
    no_evidence = api("admin").post(
        "/api/v1/admin/jurisdiction-overrides", json={"segment_id": 3, "owner_agency_id": None, "reason": "x y z"}
    )
    assert no_evidence.status_code == 422


def test_check_summary_counts_corrections_and_lists_roads_to_check(api):
    admin = api("admin")
    admin.post("/api/v1/jurisdiction/1/confirm", json={"evidence": "JKR federal road register"})
    admin.post(
        "/api/v1/admin/jurisdiction-overrides",
        json={
            "segment_id": 3,
            "owner_agency_id": "10000000-0000-4000-8000-000000000002",
            "reason": "Handed over to JKR",
            "evidence": "JKR Perak state road list 2026",
        },
    )
    # Confirming a corrected road again keeps it counted as a correction.
    admin.post("/api/v1/jurisdiction/3/confirm", json={"evidence": "Site visit"})
    body = admin.get("/api/v1/admin/jurisdiction-checks/summary").json()
    assert body["checked"] == 2 and body["corrected"] == 1 and body["correct_share"] == 0.5
    assert {r["segment_id"] for r in body["check_first"]}.isdisjoint({1, 3})
    assert sum(r["segments"] for r in body["by_class"]) == body["segments"]


# --- evidence for the weights, deadlines and usability (judge feedback, round 2) -------------


def test_a_ranking_vote_records_what_the_officer_saw_and_a_new_vote_replaces_it(api):
    report(api("public"), hazard="SINKHOLE", severity=5, at=ON_TAMBUN)
    officer = api("officer", "A")
    assert officer.get("/api/v1/priority/feedback/2").json() is None
    first = officer.post("/api/v1/priority/feedback", json={"segment_id": 2, "agrees": False, "reason": "LOWER"})
    assert first.status_code == 201
    assert first.json()["rank"] == 1 and first.json()["score"] > 0  # the sinkhole road tops its district
    again = officer.post("/api/v1/priority/feedback", json={"segment_id": 2, "agrees": True, "reason": "LOWER"})
    assert again.json()["agrees"] is True and again.json()["reason"] is None
    rows = asyncio.run(sql("select agrees, weights from ranking_feedback"))
    assert len(rows) == 1 and rows[0]["agrees"] is True
    assert officer.get("/api/v1/priority/feedback/2").json()["agrees"] is True


def test_a_ranking_vote_needs_staff_a_reason_and_the_officers_own_area(api):
    assert api("public").post("/api/v1/priority/feedback", json={"segment_id": 2, "agrees": True}).status_code == 403
    no_reason = api("officer", "A").post("/api/v1/priority/feedback", json={"segment_id": 2, "agrees": False})
    assert no_reason.status_code == 422
    other = api("officer", "KUL").post("/api/v1/priority/feedback", json={"segment_id": 2, "agrees": True})
    assert other.status_code == 403


def test_ranking_feedback_summary(api):
    officer = api("officer", "A")
    officer.post("/api/v1/priority/feedback", json={"segment_id": 1, "agrees": True})
    officer.post(
        "/api/v1/priority/feedback",
        json={"segment_id": 2, "agrees": False, "reason": "HIGHER", "note": "Busy school route"},
    )
    body = api("admin").get("/api/v1/admin/ranking-feedback/summary").json()
    assert body["votes"] == 2 and body["people"] == 1 and body["agree_share"] == 0.5
    assert body["reasons"] == {"HIGHER": 1}
    worst = body["most_disagreed"][0]
    assert worst["segment_id"] == 2 and worst["disagree"] == 1 and worst["notes"] == ["Busy school route"]


def test_a_report_is_timed_from_photo_to_submit_with_its_language(api):
    c = api("public")
    token = c.post("/api/v1/reports/capture-start", json={"language": "ms"}).json()["capture_token"]
    checked = photo_check(c, token=token).json()["error"]["details"]["analysis_id"]  # AI blanked: manual
    assert report(c, analysis_id=checked).status_code == 201
    row = asyncio.run(sql("select * from report_timings where token = $1", token))[0]
    assert row["language"] == "ms" and row["analyzed_at"] and row["submitted_at"] >= row["started_at"]
    assert c.post("/api/v1/reports/capture-start", json={"language": "fr"}).status_code == 422


def test_usability_summary_median_success_and_language_split(api):
    asyncio.run(
        sql("""
        insert into report_timings (token, language, started_at, submitted_at) values
          ('t1', 'en', now() - interval '1 hour', now() - interval '1 hour' + interval '30 seconds'),
          ('t2', 'ms', now() - interval '1 hour', now() - interval '1 hour' + interval '90 seconds'),
          ('t3', 'ms', now() - interval '1 hour', null),
          ('old', 'en', now() - interval '40 days', now() - interval '40 days' + interval '10 seconds')""")
    )
    admin = api("admin")
    body = admin.get("/api/v1/admin/usability/summary", params={"days": 7}).json()
    assert body["overall"]["started"] == 3 and body["overall"]["submitted"] == 2
    assert body["overall"]["median_s"] == 60.0 and body["overall"]["under_goal_share"] == 0.5
    assert body["overall"]["success_rate"] == round(2 / 3, 4)
    assert body["by_language"]["en"]["median_s"] == 30.0 and body["by_language"]["ms"]["success_rate"] == 0.5
    longer = admin.get("/api/v1/admin/usability/summary", params={"days": 60}).json()
    assert longer["overall"]["started"] == 4


def test_assumed_deadlines_say_so_and_give_their_basis(api):
    rules = api().get("/api/v1/meta/config").json()["sla_rules"]
    assert rules["FEDERAL"]["assumed"] is False
    assert all(rules[c]["assumed"] and rules[c]["basis"] for c in ("STATE", "MUNICIPAL", "EXPRESSWAY"))


def test_search_by_route_number(api):
    items = api("officer", "A").get("/api/v1/segments/search", params={"q": "FT1"}).json()["items"]
    assert items and items[0]["name"] == "Jalan Sultan Azlan Shah"


def test_map_segments_is_geojson_in_scope(api):
    perak = api("officer", "A").get("/api/v1/map/segments", params={"bbox": "100,1,105,7", "zoom": 15}).json()
    assert {f["properties"]["segment_id"] for f in perak["features"]} == {1, 2, 3}
    kl = api("officer", "KUL").get("/api/v1/map/segments", params={"bbox": "100,1,105,7", "zoom": 15}).json()
    assert {f["properties"]["segment_id"] for f in kl["features"]} == {4}


# --- reporting (M4) -------------------------------------------------------------------------


def test_report_creates_incident_with_sla(api):
    body = report(api("public")).json()
    assert body["ref_no"].startswith("SAR-") and body["status"] == "REPORTED"
    assert body["responsible"] == {"owner": "JKR Daerah Kinta", "maintainer": "Belati Wangsa (M) Sdn Bhd"}
    due = datetime.fromisoformat(body["sla_due_at"])
    assert timedelta(hours=23) < due - datetime.now(UTC) < timedelta(hours=25)  # federal: 24 h


NEAR_FT1 = {"lat": ON_FT1["lat"] + 0.0001, "lng": ON_FT1["lng"]}  # about 11 m away


def test_nearby_same_hazard_is_merged(api):
    c = api("public")
    first = report(c).json()
    # A Kuala Lumpur officer stands in for a second member of the public: out of scope for Perak,
    # so anything they can see here comes from being a reporter, not from staff access.
    second = report(api("officer", "KUL"), at=NEAR_FT1)
    assert second.status_code == 200 and second.json()["merged_into"] == first["ref_no"]
    assert second.json()["confirmations"] == 2
    assert report(c, hazard="SINKHOLE").status_code == 201  # another hazard type isn't a duplicate


def test_same_person_reporting_again_is_not_another_confirmation(api):
    c = api("public")
    first = report(c).json()
    again = report(c, at=NEAR_FT1).json()
    assert again["merged_into"] == first["ref_no"] and again["confirmations"] == 1
    other = report(api("officer", "KUL"), at=NEAR_FT1).json()
    assert other["confirmations"] == 2
    assert report(api("officer", "KUL"), at=NEAR_FT1).json()["confirmations"] == 2  # they repeat: still 2


def test_merged_reporter_can_track_the_report(api):
    ref = report(api("public")).json()["ref_no"]
    second = api("officer", "KUL")
    assert second.get(f"/api/v1/reports/{ref}").status_code == 404  # not theirs yet
    assert report(second, at=NEAR_FT1).json()["merged_into"] == ref
    status = second.get(f"/api/v1/reports/{ref}")
    assert status.status_code == 200 and status.json()["confirmations"] == 2
    assert [i["ref_no"] for i in second.get("/api/v1/reports/mine").json()["items"]] == [ref]
    assert api("viewer").get(f"/api/v1/reports/{ref}").status_code == 404  # still nobody else's


def test_daily_report_limit(api):
    c = api("public")
    for i in range(10):
        assert report(c, at={"lat": 4.5905 + i * 0.0008, "lng": 101.0805 + i * 0.0008}).status_code == 201
    res = report(c, at=ON_TAMBUN)
    assert res.status_code == 429 and res.json()["error"]["code"] == "DAILY_LIMIT"
    assert int(res.headers["retry-after"]) > 0


def test_report_status_only_for_its_reporter_or_staff(api):
    ref = report(api("public")).json()["ref_no"]
    assert api("public").get(f"/api/v1/reports/{ref}").json()["timeline"][0]["status"] == "REPORTED"
    assert api("officer", "A").get(f"/api/v1/reports/{ref}").status_code == 200
    assert api("officer", "KUL").get(f"/api/v1/reports/{ref}").status_code == 404


def test_analyze_falls_back_to_manual_without_ai(api):
    res = photo_check(api("public"))
    err = res.json()["error"]
    assert res.status_code == 503 and err["code"] == "AI_UNAVAILABLE" and err["details"]["fallback"] == "manual"
    # The photo was kept, so the report can still go in with a manually chosen type (T4.5).
    sub = report(api("public"), analysis_id=err["details"]["analysis_id"])
    assert sub.status_code == 201


# --- camera-only reports (U3) ---------------------------------------------------------------


def test_report_needs_a_photo_check(api):
    body = {"hazard_type": "POTHOLE", "severity": 3, **ON_FT1, "reporter_name": "Aina Test"}
    res = api("public").post("/api/v1/reports", json=body)
    assert res.status_code == 422 and res.json()["error"]["code"] == "VALIDATION_ERROR"


def test_reporter_name_is_required(api):
    assert report(api("public"), reporter_name="   ").status_code == 422


def test_capture_token_is_single_use_and_expires(api):
    c = api("public")
    token = c.post("/api/v1/reports/capture-start").json()["capture_token"]
    assert photo_check(c, token=token).status_code == 503  # spent (AI is blanked, so it falls back to manual)
    again = photo_check(c, token=token)
    assert again.status_code == 422 and again.json()["error"]["code"] == "CAPTURE_EXPIRED"
    old = c.post("/api/v1/reports/capture-start").json()["capture_token"]
    asyncio.run(sql("update capture_tokens set issued_at = now() - interval '11 minutes' where token = $1", old))
    assert photo_check(c, token=old).json()["error"]["code"] == "CAPTURE_EXPIRED"


def test_capture_token_belongs_to_one_account(api):
    token = api("officer", "A").post("/api/v1/reports/capture-start").json()["capture_token"]
    assert photo_check(api("public"), token=token).json()["error"]["code"] == "CAPTURE_EXPIRED"


def test_coarse_gps_is_refused_and_keeps_the_token(api):
    c = api("public")
    token = c.post("/api/v1/reports/capture-start").json()["capture_token"]
    coarse = photo_check(c, accuracy=250, token=token)
    assert coarse.status_code == 422 and coarse.json()["error"]["code"] == "GPS_TOO_COARSE"
    assert photo_check(c, token=token).status_code == 503  # the refusal didn't spend the token


def test_decompression_bomb_is_refused_not_a_crash(api):
    c = api("public")
    token = c.post("/api/v1/reports/capture-start").json()["capture_token"]
    res = photo_check(c, token=token, photo=_blank_png(20_000))  # 400 MP: Pillow's own hard limit
    assert res.status_code == 422 and res.json()["error"]["details"]["max_pixels"] == 40_000_000
    assert photo_check(c, token=token).status_code == 503  # the refusal didn't spend the token


@pytest.mark.filterwarnings("ignore::PIL.Image.DecompressionBombWarning")  # the huge canvas is the point
def test_huge_canvas_under_pillows_limit_is_refused(api):
    res = photo_check(api("public"), photo=_blank_png(12_000))  # 144 MP: Pillow only warns, ~300 MB to decode
    assert res.status_code == 422 and res.json()["error"]["code"] == "VALIDATION_ERROR"


def test_unexpected_error_is_json_the_browser_can_read(api, monkeypatch):
    from app.services import photos

    def broken(_data):
        raise RuntimeError("boom")

    monkeypatch.setattr(photos, "clean", broken)
    res = photo_check(api("public"), headers={"Origin": "http://localhost:5173"})
    assert res.status_code == 500 and res.json()["error"]["code"] == "INTERNAL_ERROR"
    assert res.headers["access-control-allow-origin"] == "http://localhost:5173"  # else the app reads it as offline


def test_pin_must_stay_near_the_gps_fix(api):
    c = api("public")
    far_fix = {"lat": ON_FT1["lat"] + 0.002, "lng": ON_FT1["lng"]}  # about 220 m north
    res = photo_check(c, gps=far_fix)
    assert res.status_code == 422 and res.json()["error"]["code"] == "PIN_TOO_FAR"
    assert res.json()["error"]["details"]["max_m"] == 100
    # The pin can't be moved away after the photo check either.
    moved = report(c, at={"lat": ON_FT1["lat"] + 0.0015, "lng": ON_FT1["lng"]}, analysis_id=analysis_id(c))
    assert moved.status_code == 422 and moved.json()["error"]["code"] == "PIN_TOO_FAR"


def test_reporter_details_are_stored_and_the_name_shown_to_officers_only(api):
    ref = report(api("public"), address="Jalan Sultan Azlan Shah, Ipoh", landmark="Near the bus stop").json()["ref_no"]
    officer = api("officer", "A")
    inc = officer.get(f"/api/v1/incidents/{_incident_id(officer, ref)}").json()
    assert (inc["reporter_name"], inc["landmark"]) == ("Aina Test", "Near the bus stop")
    assert inc["address"] == "Jalan Sultan Azlan Shah, Ipoh" and inc["captured_at"]
    assert inc["gps"]["accuracy_m"] == 8.0 and abs(inc["gps"]["lat"] - ON_FT1["lat"]) < 1e-9
    viewer = api("viewer", "A")
    seen = viewer.get(f"/api/v1/incidents/{_incident_id(viewer, ref)}").json()
    assert "reporter_name" not in seen and seen["address"]
    public = api().get("/api/v1/map/incidents", params={"bbox": KINTA_BBOX}).json()["features"][0]["properties"]
    assert not {"reporter_name", "address", "landmark", "gps"} & set(public)


def test_address_label_is_short_and_ordered():
    from app.services.geocode import label

    raw = {
        "address": {
            "road": "Jalan Tronoh",
            "suburb": "Seri Iskandar",
            "town": "Seri Iskandar",
            "postcode": "32610",
            "state": "Perak",
        },
        "display_name": "a much longer name",
    }
    assert label(raw) == "Jalan Tronoh, Seri Iskandar, 32610, Perak"
    assert label({"display_name": "Somewhere"}) == "Somewhere"
    assert label(None) is None


def test_where_looks_up_the_address_once(api, monkeypatch):
    from app.services import geocode

    calls = []

    async def fake_fetch(lat, lng):
        calls.append((lat, lng))
        return {"address": {"road": "Jalan Sultan Azlan Shah", "city": "Ipoh", "state": "Perak"}}

    monkeypatch.setattr(geocode, "_fetch", fake_fetch)
    c = api("public")
    for _ in range(2):
        assert c.get("/api/v1/reports/where", params=ON_FT1).json() == {
            "address": "Jalan Sultan Azlan Shah, Ipoh, Perak"
        }
    assert len(calls) == 1  # the second answer came from geocode_cache


# --- incidents (M3) -------------------------------------------------------------------------


def _incident_id(client, ref):
    return next(i["id"] for i in client.get("/api/v1/incidents").json()["items"] if i["ref_no"] == ref)


def test_status_machine_and_timeline(api):
    ref = report(api("public")).json()["ref_no"]
    officer = api("officer", "A")
    inc = _incident_id(officer, ref)
    assert officer.patch(f"/api/v1/incidents/{inc}", json={"status": "VERIFIED"}).json()["status"] == "VERIFIED"
    bad = officer.patch(f"/api/v1/incidents/{inc}", json={"status": "RESOLVED"})
    assert bad.status_code == 409 and bad.json()["error"]["code"] == "INVALID_TRANSITION"
    actions = [e["action"] for e in officer.get(f"/api/v1/incidents/{inc}/events").json()["items"]]
    assert actions == ["CREATE", "STATUS"]


def test_undo_within_ten_seconds(api):
    ref = report(api("public")).json()["ref_no"]
    officer = api("officer", "A")
    inc = _incident_id(officer, ref)
    officer.patch(f"/api/v1/incidents/{inc}", json={"status": "VERIFIED"})
    assert officer.post(f"/api/v1/incidents/{inc}/undo").json()["status"] == "REPORTED"
    officer.patch(f"/api/v1/incidents/{inc}", json={"status": "VERIFIED"})
    asyncio.run(sql("update incident_events set created_at = now() - interval '11 seconds'"))
    assert officer.post(f"/api/v1/incidents/{inc}/undo").json()["error"]["code"] == "UNDO_EXPIRED"


def test_merge_adds_confirmations(api):
    c = api("public")
    a = report(c).json()["ref_no"]
    b = report(c, at=ON_TAMBUN).json()["ref_no"]
    officer = api("officer", "A")
    a_id, b_id = _incident_id(officer, a), _incident_id(officer, b)
    merged = officer.post(f"/api/v1/incidents/{b_id}/merge", json={"into_id": a_id})
    assert merged.status_code == 200 and merged.json()["confirmations"] == 2
    assert officer.get(f"/api/v1/incidents/{b_id}").json()["status"] == "DUPLICATE"


def test_officer_cannot_touch_another_states_incident(api):
    ref = report(api("public")).json()["ref_no"]
    inc = _incident_id(api("admin"), ref)
    res = api("officer", "KUL").patch(f"/api/v1/incidents/{inc}", json={"status": "VERIFIED"})
    assert res.status_code == 404


def test_public_map_hides_officer_fields(api):
    report(api("public"))
    public = api().get("/api/v1/map/incidents", params={"bbox": KINTA_BBOX}).json()["features"]
    assert public and "refer_to" not in public[0]["properties"] and "description" not in public[0]["properties"]
    staff = api("officer", "A").get("/api/v1/map/incidents", params={"bbox": KINTA_BBOX}).json()["features"]
    assert "refer_to" in staff[0]["properties"] and "allowed_next" in staff[0]["properties"]


@pytest.mark.parametrize(
    ("status", "temp_offset_h", "perm_offset_h"),
    [
        ("REPORTED", -1, 48),
        ("REPORTED", 5, 48),
        ("ASSIGNED", -30, 40),
        ("MITIGATED", -30, 10),
        ("MITIGATED", -30, -2),
        ("RESOLVED", -60, -10),
        ("REJECTED", -60, -10),
    ],
)
def test_overdue_sql_matches_python(api, status, temp_offset_h, perm_offset_h):
    """OVERDUE_SQL is the SQL twin of services.sla.is_overdue; they must never disagree."""
    from app.queries.incidents import OPEN_SQL, OVERDUE_SQL

    now = datetime.now(UTC)
    temp, perm = now + timedelta(hours=temp_offset_h), now + timedelta(hours=perm_offset_h)
    rows = asyncio.run(
        sql(
            f"""
        select ({OPEN_SQL} and {OVERDUE_SQL}) as overdue
        from (select $1::text as status, $2::timestamptz as sla_temp_due_at, $3::timestamptz as sla_perm_due_at) i""",
            status,
            temp,
            perm,
        )
    )
    assert rows[0]["overdue"] == sla.is_overdue(status, temp, perm, now)


# --- priority (M3) --------------------------------------------------------------------------


def test_open_sinkhole_ranks_first_with_explained_score(api):
    report(api("public"), hazard="SINKHOLE", severity=5, at=ON_TAMBUN)
    body = api("officer", "A").get("/api/v1/priority").json()
    top = body["items"][0]
    assert top["name"] == "Jalan Tambun"
    assert top["recommended_action"] == "Close lane; geotechnical investigation"
    assert "Jabatan Mineral dan Geosains Malaysia" in top["refer_to"]
    assert abs(sum(c["contribution"] for c in top["components"].values()) - top["score"]) < 0.2
    assert [i["rank"] for i in body["items"]] == list(range(1, len(body["items"]) + 1))


def test_simulate_reports_rank_change(api):
    report(api("public"), hazard="SINKHOLE", severity=5, at=ON_TAMBUN)
    sim = api("officer", "A").post("/api/v1/priority/simulate", json={"weights": {"usage": 1}}).json()
    assert sim["items"][0]["name"] == "Jalan Sultan Azlan Shah"  # busiest road wins on traffic alone
    assert sim["items"][0]["rank_change"] > 0


def test_dashboard_counts_and_top_roads(api):
    report(api("public"), hazard="SINKHOLE", severity=5, at=ON_TAMBUN)
    body = api("officer", "A").get("/api/v1/dashboard/summary", params={"state": "A"}).json()
    assert body["open_incidents"]["SINKHOLE"] == 1
    assert body["top_roads"][0]["name"] == "Jalan Tambun"


def test_dashboard_cache_drops_on_any_incident_change(api):
    officer = api("officer", "A")
    first = officer.get("/api/v1/dashboard/summary", params={"state": "A"}).json()
    assert officer.get("/api/v1/dashboard/summary", params={"state": "A"}).json() == first  # served from cache
    report(api("public"), hazard="SINKHOLE", severity=5, at=ON_TAMBUN)
    after = api("officer", "A").get("/api/v1/dashboard/summary", params={"state": "A"}).json()
    assert after["open_incidents"]["SINKHOLE"] == first["open_incidents"]["SINKHOLE"] + 1


def test_export_csv(api):
    res = api("officer", "A").get("/api/v1/priority/export")
    assert res.status_code == 200 and res.text.splitlines()[0].startswith("rank,segment_id,road")


# --- admin and jobs -------------------------------------------------------------------------


def test_jobs_need_the_cron_secret(api):
    c = api()
    assert c.post("/api/v1/internal/jobs/priority").status_code == 401
    ok = c.post("/api/v1/internal/jobs/priority", headers={"X-Cron-Secret": "test-secret"})
    assert ok.status_code == 200 and ok.json()["status"] == "OK"
    assert c.post("/api/v1/internal/jobs/nope", headers={"X-Cron-Secret": "test-secret"}).status_code == 404


def test_rtvm_import_matches_route(api):
    csv = (
        "station_id,route_ref,state_code,lat,lng,year,adt,heavy_pct\n"
        "PR101,FT1,A,4.5955,101.0855,2024,31000,28\n"
        "PR999,FT5,A,4.70,101.20,2024,9000,10\n"
    )
    body = api("admin").post("/api/v1/admin/import/rtvm", files={"file": ("rtvm.csv", csv, "text/csv")}).json()
    assert body["matched_segments"] == 1 and body["unmatched"][0]["station_id"] == "PR999"
    seg = api("admin").get("/api/v1/segments/1").json()
    assert seg["adt"] == 31000 and seg["adt_source"] == "RTVM 2024"


def test_data_sources_lists_every_job(api):
    jobs = {j["job"] for j in api("admin").get("/api/v1/admin/data-sources").json()["jobs"]}
    assert {"weather", "warnings", "forecast", "news", "priority", "cleanup", "traffic", "flood"} <= jobs


def test_data_sources_flag_stale_and_stuck_jobs(api):
    asyncio.run(
        sql("""
        insert into job_runs (job, started_at, finished_at, status) values
          ('news', now() - interval '20 hours', now() - interval '20 hours', 'OK'),
          ('warnings', now() - interval '10 hours', now() - interval '10 hours', 'OK'),
          ('weather', now() - interval '2 hours', now() - interval '2 hours', 'OK'),
          ('weather', now() - interval '40 minutes', null, 'RUNNING')""")
    )
    jobs = {j["job"]: j for j in api("admin").get("/api/v1/admin/data-sources").json()["jobs"]}
    assert jobs["news"]["stale"] and not jobs["warnings"]["stale"]  # 20 h > 16 h; 10 h < 16 h
    assert jobs["weather"]["stuck"] and not jobs["weather"]["stale"]
    assert jobs["forecast"]["stale"]  # never succeeded
    assert not jobs["priority"]["stale"] and jobs["priority"]["stale_after_hours"] is None


def test_cleanup_closes_runs_that_died(api):
    asyncio.run(
        sql("insert into job_runs (job, started_at, status) values ('news', now() - interval '40 minutes', 'RUNNING')")
    )
    res = api().post("/api/v1/internal/jobs/cleanup", headers={"X-Cron-Secret": "test-secret"})
    assert res.status_code == 200
    row = asyncio.run(sql("select status, error from job_runs where job = 'news'"))[0]
    assert row["status"] == "ERROR" and row["error"].startswith("abandoned")


def test_cron_retries_a_failing_job(api, monkeypatch):
    from app import ingest

    calls = []

    async def flaky(session):
        calls.append(1)
        if len(calls) < 3:
            raise RuntimeError("upstream down")
        return ingest.JobResult(items=7)

    monkeypatch.setitem(ingest.REGISTRY, "flaky", flaky)
    monkeypatch.setattr(ingest, "RETRY_WAITS_S", (0, 0))
    body = api().post("/api/v1/internal/jobs/flaky", headers={"X-Cron-Secret": "test-secret"}).json()
    assert body["status"] == "OK" and body["attempts"] == 3 and body["items"] == 7
    runs = asyncio.run(sql("select status from job_runs where job = 'flaky' order by id"))
    assert [r["status"] for r in runs] == ["ERROR", "ERROR", "OK"]
    # the Admin button tries once
    calls.clear()
    once = api("admin").post("/api/v1/admin/jobs/flaky").json()
    assert once["status"] == "ERROR" and once["attempts"] == 1


def test_job_schedule_matches_the_cron_workflow():
    import re
    from pathlib import Path

    from app.ingest.schedule import STALE_AFTER_HOURS, UNSCHEDULED

    yml = (Path(__file__).resolve().parents[2] / ".github" / "workflows" / "cron-jobs.yml").read_text(encoding="utf-8")
    scheduled = {j for line in re.findall(r'jobs=([a-z ]+)" >>', yml) for j in line.split()}
    assert scheduled == set(STALE_AFTER_HOURS)
    from app import ingest

    assert set(ingest.REGISTRY) == set(STALE_AFTER_HOURS) | UNSCHEDULED


# --- AI guardrails (T7.1, T7.2) -----------------------------------------------------------


def test_explain_falls_back_to_a_template_without_ai(api):
    body = api("officer", "A").post("/api/v1/ai/explain", json={"segment_id": 1, "language": "en"}).json()
    assert body["model"] == "template" and body["ai_suggested"] is False
    assert "Jalan Sultan Azlan Shah" in body["text"]


def test_explain_rejects_invented_numbers():
    from app.api.v1.ai import _numbers_are_grounded

    facts = {"potholes_12m": 7, "adt": 24800, "deaths_3y": 2}
    assert _numbers_are_grounded("7 potholes in a year and 24,800 vehicles a day; 2 deaths.", facts)
    assert not _numbers_are_grounded("About 40 potholes a month.", facts)


def test_assistant_without_ai_says_so(api):
    res = api("officer", "A").post("/api/v1/ai/assistant", json={"message": "Which roads in Kinta first?"})
    assert res.status_code == 503 and res.json()["error"]["code"] == "AI_UNAVAILABLE"


def test_ai_result_is_stored_as_a_json_object(api, monkeypatch):
    """Regression: with the asyncpg JSON codec, pre-serialised strings were stored double-encoded."""
    from app.services import gemini

    async def fake_classify(session, image, mime):
        return gemini.PhotoAnalysis(
            is_road_hazard=True,
            hazard_type="POTHOLE",
            severity=4,
            confidence=0.9,
            reasons=["Broken asphalt"],
            faces_visible=False,
            plates_visible=False,
        )

    monkeypatch.setattr(gemini, "classify_photo", fake_classify)
    c = api("public")
    analysis = photo_check(c).json()
    assert analysis["suggested_type"] == "POTHOLE" and analysis["ai_suggested"]
    assert report(c, severity=4, analysis_id=analysis["analysis_id"]).status_code == 201
    rows = asyncio.run(sql("select jsonb_typeof(ai_result) as t, ai_result->>'hazard_type' as h from incidents"))
    assert (rows[0]["t"], rows[0]["h"]) == ("object", "POTHOLE")


def test_top_factors_read_back_in_the_documented_shape(api):
    """Predictions store factors as compact triples (migration 0006); older rows used objects.
    Both must come back as [{feature, value, direction}]."""
    asyncio.run(
        sql(
            """
            insert into predictions (segment_id, hazard_type, horizon_days, probability, risk_level, top_factors,
                                     model_version)
            values (1, 'POTHOLE', 7, 0.4, 'HIGH', '[["rain_3d", 42.0, 1], ["length_km", 0.5, -1]]', 'test'),
                   (1, 'POTHOLE', 30, 0.5, 'HIGH', '[{"feature": "adt_k", "value": 12, "direction": "up"}]', 'test')"""
        )
    )
    try:
        items = api("admin").get("/api/v1/predictions/segments/1").json()["items"]
        by_horizon = {i["horizon_days"]: i["top_factors"] for i in items}
        assert by_horizon[7] == [
            {"feature": "rain_3d", "value": 42.0, "direction": "up"},
            {"feature": "length_km", "value": 0.5, "direction": "down"},
        ]
        assert by_horizon[30] == [{"feature": "adt_k", "value": 12, "direction": "up"}]
    finally:
        asyncio.run(sql("delete from predictions where model_version = 'test'"))


def test_special_zone_lists_and_summarises_the_roads_inside_it(api):
    """FR-ZON-02: a karst zone is listed by type and its summary covers the segments it touches."""
    rows = asyncio.run(
        sql(
            """
            insert into zones (type, name, geom)
            values ('KARST', 'Test limestone', ST_Multi(ST_Buffer(ST_SetSRID(ST_MakePoint($1, $2), 4326)::geography,
                                                                 300)::geometry))
            returning id::text""",
            ON_FT1["lng"],
            ON_FT1["lat"],
        )
    )
    zone_id = rows[0]["id"]
    try:
        c = api("admin")
        listed = c.get("/api/v1/zones", params={"type": "KARST"}).json()
        assert [z["name"] for z in listed] == ["Test limestone"]
        summary = c.get(f"/api/v1/zones/{zone_id}/summary").json()
        assert summary["zone"]["type"] == "KARST"
        assert summary["segments"] >= 1
        assert 1 in [r["segment_id"] for r in summary["top_roads"]]
    finally:
        asyncio.run(sql("delete from zones where id = cast($1 as uuid)", zone_id))


# --- Perak only, real data ------------------------------------------------------------------

ON_AMPANG_KL = {"lat": 3.1605, "lng": 101.7050}  # on the fixture's Kuala Lumpur segment


def test_a_report_outside_perak_is_refused(api):
    res = photo_check(api("public"), at=ON_AMPANG_KL)
    assert res.status_code == 422
    err = res.json()["error"]
    assert err["code"] == "OUTSIDE_COVERAGE" and "Perak" in err["message"]


def test_states_list_is_perak_only(api):
    assert [s["code"] for s in api().get("/api/v1/meta/states").json()] == ["A"]


def test_police_accident_import(api):
    csv = (
        "date,lat,lng,deaths,injuries,source_ref\n"
        "2026-03-02,4.5950,101.0850,1,2,PDRM-001\n"  # on FT1
        "2026-04-10,4.80,100.95,0,1,PDRM-002\n"  # no road nearby
        "not-a-date,4.5950,101.0850,0,1,PDRM-003\n"
    )
    admin = api("admin")
    send = lambda: admin.post("/api/v1/admin/import/accidents", files={"file": ("crashes.csv", csv, "text/csv")})  # noqa: E731
    body = send().json()
    assert body["rows"] == 3 and body["imported"] == 1 and len(body["unmatched"]) == 2
    assert send().json()["already_imported"] == 1  # the same police reference isn't imported twice
    row = asyncio.run(sql("select segment_id, deaths, injuries, source from accidents"))[0]
    assert (row["segment_id"], row["deaths"], row["injuries"], row["source"]) == (1, 1, 2, "POLICE")
    assert (
        api("public").post("/api/v1/admin/import/accidents", files={"file": ("c.csv", csv, "text/csv")}).status_code
        == 403
    )


def test_backfilled_news_is_history_unless_recent(api):
    api()  # sets up the test database settings
    from app.core import db
    from app.ingest import news

    seg = {"segment_id": 1, "slat": 4.595, "slng": 101.085, "road_class": "FEDERAL", "name": None, "ref": "1"}
    ex = news.NewsExtraction(relevant=True, hazard_type="POTHOLE", is_accident=True, deaths=1, confidence=0.9)
    now = datetime.now(UTC)

    async def run():
        db.get_engine()
        async with db._sessionmaker() as session:
            old = await news.save(
                session,
                "https://news.example/old",
                {"title": "Lubang di FT1", "published": now - timedelta(days=90)},
                ex,
                seg,
                backfill=True,
            )
            new = await news.save(
                session,
                "https://news.example/new",
                {"title": "Lubang di FT1", "published": now - timedelta(days=5)},
                ex,
                seg,
                backfill=True,
            )
            await session.commit()
            return old, new

    (old_inc, old_acc), (new_inc, _) = asyncio.run(run())
    status = {r["id"]: r["status"] for r in asyncio.run(sql("select id::text as id, status from incidents"))}
    assert status[old_inc] == "RESOLVED" and status[new_inc] == "REPORTED"  # backfill never merges
    assert old_acc and asyncio.run(sql("select count(*) as n from accidents where source = 'NEWS'"))[0]["n"] == 2
