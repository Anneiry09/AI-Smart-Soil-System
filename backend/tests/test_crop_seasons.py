"""Integration tests for Plan B: multi-season management (crop_seasons), Layer 3 stage AI, and telemetry linkage."""

from datetime import datetime, timedelta, timezone
import uuid

import pytest
from sqlalchemy.exc import IntegrityError

from app.modules.farms.models import CropSeason, Device
from app.modules.soil_ai.models import AIEvaluation
from app.modules.telemetry.models import SoilBatch, TelemetryRecord
from tests.conftest import create_auth_user, seed_devices_for_user


@pytest.fixture()
def farmer_setup(client, db_session, monkeypatch):
    monkeypatch.setattr(
        "app.modules.recommendations.service.get_weather_by_coords",
        lambda lat, lon: {"humidity": 76.0, "rainfall": 5.0, "source": "mock"},
    )
    user, headers = create_auth_user(
        db_session,
        email="season.farmer@smartsoil.vn",
        role="USER",
        full_name="Anh Ba Nong Dan",
    )
    devices = seed_devices_for_user(db_session, user, "ESP32_SEASON_01")
    dev, _ = devices["ESP32_SEASON_01"]
    client.headers.update(headers)

    farm = client.post(
        "/api/v1/farms/",
        json={"name": "Vuon Sau Rieng Dak Lak", "latitude": 12.67, "longitude": 108.04},
    ).json()
    zone = client.post(
        f"/api/v1/farms/{farm['id']}/zones",
        json={"name": "Lo A - Ri6", "crop_type": "durian"},
    ).json()
    db_dev = db_session.query(Device).filter(Device.device_id == dev.device_id).first()
    db_dev.zone_id = zone["id"]
    db_session.commit()

    return client, db_session, user, dev, farm, zone


def test_season_lifecycle_conflict_and_zone_sync(farmer_setup):
    client, db_session, user, _dev, _farm, zone = farmer_setup
    zid = zone["id"]

    # 1. Start Season 1
    planted = (datetime.now(timezone.utc) - timedelta(days=40)).isoformat()
    r1 = client.post(
        f"/api/v1/farms/zones/{zid}/seasons",
        json={
            "crop_id": "durian",
            "season_name": "Vu Mua 2026",
            "variety": "Ri6",
            "current_stage": "vegetative",
            "planted_at": planted,
        },
    )
    assert r1.status_code == 201, r1.text
    s1 = r1.json()
    assert s1["status"] == "ACTIVE"
    assert s1["current_stage"] == "vegetative"
    assert s1["crop_id"] == "durian"
    assert s1["days_since_planting"] >= 39
    assert len(s1["stage_history"]) == 1

    # Zone listing exposes active_season
    zones_res = client.get("/api/v1/farms/zones")
    assert zones_res.status_code == 200
    z_item = next(z for z in zones_res.json() if z["id"] == zid)
    assert z_item["active_season"]["id"] == s1["id"]
    assert z_item["active_season"]["current_stage"] == "vegetative"

    # 2. Starting a second ACTIVE season without close_existing -> 409 Conflict
    r_dup = client.post(
        f"/api/v1/farms/zones/{zid}/seasons",
        json={"crop_id": "durian", "season_name": "Vu Trung", "current_stage": "seedling"},
    )
    assert r_dup.status_code == 409

    # 3. DB partial unique index also prevents raw duplicate ACTIVE seasons
    raw_dup = CropSeason(
        zone_id=zid,
        owner_user_id=user.id,
        crop_id="durian",
        season_name="Raw Dup",
        status="ACTIVE",
        current_stage="seedling",
    )
    db_session.add(raw_dup)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # 4. Transition stage -> flowering -> fruiting
    r_stage = client.patch(
        f"/api/v1/farms/zones/{zid}/seasons/{s1['id']}/stage",
        json={"stage": "flowering", "note": "Bat dau xiet nuoc kich bong"},
    )
    assert r_stage.status_code == 200
    s1_flow = r_stage.json()
    assert s1_flow["current_stage"] == "flowering"
    assert len(s1_flow["stage_history"]) == 2
    assert s1_flow["stage_history"][0]["ended_at"] is not None
    assert s1_flow["stage_history"][1]["stage"] == "flowering"
    assert s1_flow["stage_history"][1]["ended_at"] is None

    # 5. Complete season with yield
    r_done = client.post(
        f"/api/v1/farms/zones/{zid}/seasons/{s1['id']}/complete",
        json={"status": "COMPLETED", "yield_kg": 4200.5, "notes": "Dat loai 1", "clear_zone_crop": True},
    )
    assert r_done.status_code == 200
    s1_done = r_done.json()
    assert s1_done["status"] == "COMPLETED"
    assert s1_done["yield_kg"] == 4200.5
    assert s1_done["ended_at"] is not None
    assert s1_done["stage_history"][-1]["ended_at"] is not None

    # Cannot transition stage on completed season
    r_after = client.patch(
        f"/api/v1/farms/zones/{zid}/seasons/{s1['id']}/stage",
        json={"stage": "fruiting"},
    )
    assert r_after.status_code == 409

    # Legacy PATCH /zones/{id} sync check: open a new season, then switch crop via PATCH /zones
    r2 = client.post(
        f"/api/v1/farms/zones/{zid}/seasons",
        json={"crop_id": "coffee_robusta", "season_name": "Vu Ca Phe", "current_stage": "vegetative"},
    )
    assert r2.status_code == 201
    r_patch_zone = client.patch(
        f"/api/v1/farms/zones/{zid}",
        json={"crop_type": "pepper"},
    )
    assert r_patch_zone.status_code == 200
    patched_z = r_patch_zone.json()
    assert patched_z["crop_type"] == "pepper"
    assert patched_z["active_season"]["crop_id"] == "pepper"
    assert patched_z["active_season"]["current_stage"] == "seedling"

    # Clearing crop_type via PATCH /zones closes the active season
    r_clear = client.patch(f"/api/v1/farms/zones/{zid}", json={"crop_type": None})
    assert r_clear.status_code == 200
    assert r_clear.json()["active_season"] is None


def test_cross_tenant_season_idor_blocked(farmer_setup):
    client, db_session, _user_a, _dev, _farm, zone = farmer_setup
    zid = zone["id"]

    r1 = client.post(
        f"/api/v1/farms/zones/{zid}/seasons",
        json={"crop_id": "durian", "season_name": "Vu A", "current_stage": "flowering"},
    )
    assert r1.status_code == 201
    sid = r1.json()["id"]

    # Switch to User B
    _user_b, headers_b = create_auth_user(
        db_session, email="other.farmer@smartsoil.vn", role="USER", full_name="Other User"
    )
    assert client.get(f"/api/v1/farms/zones/{zid}/seasons", headers=headers_b).status_code == 403
    assert client.get(f"/api/v1/farms/zones/{zid}/seasons/compare", headers=headers_b).status_code == 403
    assert (
        client.patch(
            f"/api/v1/farms/zones/{zid}/seasons/{sid}/stage",
            json={"stage": "fruiting"},
            headers=headers_b,
        ).status_code
        == 403
    )


def test_soil_ai_evaluate_stage_emergency_override_and_rice_exception(farmer_setup):
    client, _db, _user, _dev, _farm, _zone = farmer_setup

    # 1. GET /soil-ai/stages with crop_id=watermelon includes day windows
    stages_res = client.get("/api/v1/soil-ai/stages?crop_id=watermelon")
    assert stages_res.status_code == 200
    stages_body = stages_res.json()
    assert len(stages_body["stages"]) == 7
    flowering_item = next(s for s in stages_body["stages"] if s["stage"] == "flowering")
    assert "day_window" in flowering_item

    # 2. Severe salinity (EC = 2400) during durian flowering MUST keep salt-flush emergency at Priority #1
    res_saline = client.post(
        "/api/v1/soil-ai/evaluate",
        json={
            "moisture": 42.0,
            "temperature": 27.0,
            "ec": 2400.0,
            "ph": 6.1,
            "nitrogen": 80.0,
            "phosphorus": 30.0,
            "potassium": 95.0,
            "latitude": 12.67,
            "longitude": 108.04,
            "target_crop_id": "durian",
            "growth_stage": "flowering",
        },
    )
    assert res_saline.status_code == 200
    b_sal = res_saline.json()
    assert b_sal["risk_level"] in ("HIGH", "CRITICAL")
    assert b_sal["action_plan"][0]["priority"] == "KHAN_CAP"
    assert "mặn" in b_sal["action_plan"][0]["title"].lower()
    assert b_sal["stage_soil_analysis"]["growth_stage"] == "flowering"
    assert "giai đoạn" in b_sal["overall_summary"].lower()

    # 3. Rice vegetative at moisture=88% must NOT trigger fatal waterlogging emergency
    res_rice = client.post(
        "/api/v1/soil-ai/evaluate",
        json={
            "moisture": 88.0,
            "temperature": 28.0,
            "ec": 720.0,
            "ph": 6.0,
            "nitrogen": 75.0,
            "phosphorus": 30.0,
            "potassium": 95.0,
            "latitude": 10.24,
            "longitude": 106.38,
            "target_crop_id": "rice",
            "growth_stage": "vegetative",
            "days_since_planting": 50,
        },
    )
    assert res_rice.status_code == 200
    b_rice = res_rice.json()
    assert b_rice["stage_soil_analysis"]["allow_saturated_moisture"] is True
    phys_pillar = next(p for p in b_rice["pillars"] if p["key"] == "physical")
    assert phys_pillar["status"] != "NGUY_HIEM"
    assert "ngập úng" not in b_rice["overall_title"].lower()
    assert b_rice["stage_soil_analysis"]["stage_suggestion"]["suggested_stage"] == "flowering"


def test_live_stage_refresh_telemetry_linkage_offline_backdate_and_compare(farmer_setup):
    client, db_session, _user, dev, _farm, zone = farmer_setup
    zid = zone["id"]

    # Season 1: Durian Vu 2025 (started 20 days ago)
    t_s1_start = datetime.now(timezone.utc) - timedelta(days=20)
    r_s1 = client.post(
        f"/api/v1/farms/zones/{zid}/seasons",
        json={
            "crop_id": "durian",
            "season_name": "Vu 2025",
            "current_stage": "vegetative",
            "planted_at": t_s1_start.isoformat(),
        },
    )
    assert r_s1.status_code == 201
    s1_id = r_s1.json()["id"]
    # Backdate created_at of Season 1 so historical timestamp window is realistic
    db_s1 = db_session.query(CropSeason).filter(CropSeason.id == s1_id).first()
    db_s1.created_at = t_s1_start
    db_session.commit()

    # Ingest online telemetry during Season 1 -> auto-linked to s1_id
    r_tel1 = client.post(
        "/api/v1/telemetry/",
        json={
            "device_id": dev.device_id,
            "moisture": 44.0,
            "temperature": 26.5,
            "ec": 650.0,
            "ph": 6.4,
            "nitrogen": 95.0,
            "phosphorus": 32.0,
            "potassium": 110.0,
            "timestamp": (t_s1_start + timedelta(days=5)).isoformat(),
        },
    )
    assert r_tel1.status_code == 201
    rec1_id = r_tel1.json()["record_id"]
    rec1 = db_session.query(TelemetryRecord).filter(TelemetryRecord.id == rec1_id).first()
    assert rec1.season_id == s1_id

    # Care action auto-links to active Season 1
    r_care = client.post(
        "/api/v1/recommendations/care-actions",
        json={"zone_id": zid, "action_type": "FERTILIZE", "dosage_note": "Bon huu co vi sinh"},
    )
    assert r_care.status_code == 201
    assert r_care.json()["season_id"] == s1_id

    # Live stage switch: vegetative -> flowering updates GET /recommendations/{device_id} IMMEDIATELY
    rec_before = client.get(f"/api/v1/recommendations/{dev.device_id}?zone_id={zid}").json()
    assert rec_before["ai_evaluation"]["stage_soil_analysis"]["growth_stage"] == "vegetative"

    client.patch(
        f"/api/v1/farms/zones/{zid}/seasons/{s1_id}/stage",
        json={"stage": "flowering"},
    )
    rec_after = client.get(f"/api/v1/recommendations/{dev.device_id}?zone_id={zid}").json()
    assert rec_after["ai_evaluation"]["stage_soil_analysis"]["growth_stage"] == "flowering"
    assert rec_after["ai_evaluation"]["active_season"]["current_stage"] == "flowering"

    # Complete Season 1 (ended 5 days ago) and open Season 2 (started 3 days ago)
    r_done = client.post(
        f"/api/v1/farms/zones/{zid}/seasons/{s1_id}/complete",
        json={"status": "COMPLETED", "yield_kg": 3500.0},
    )
    assert r_done.status_code == 200
    t_s1_end = datetime.now(timezone.utc) - timedelta(days=5)
    db_s1 = db_session.query(CropSeason).filter(CropSeason.id == s1_id).first()
    db_s1.ended_at = t_s1_end
    db_session.commit()

    t_s2_start = datetime.now(timezone.utc) - timedelta(days=3)
    r_s2 = client.post(
        f"/api/v1/farms/zones/{zid}/seasons",
        json={
            "crop_id": "durian",
            "season_name": "Vu 2026",
            "current_stage": "seedling",
            "planted_at": t_s2_start.isoformat(),
        },
    )
    assert r_s2.status_code == 201
    s2_id = r_s2.json()["id"]
    db_s2 = db_session.query(CropSeason).filter(CropSeason.id == s2_id).first()
    db_s2.created_at = t_s2_start
    db_session.commit()

    # Offline BLE batch measured during Season 1 (10 days ago) MUST link to Season 1, NOT Season 2!
    t_ble_s1 = datetime.now(timezone.utc) - timedelta(days=10)
    r_ble = client.post(
        "/api/v1/telemetry/offline-sync",
        json={
            "batches": [
                {
                    "client_batch_uuid": str(uuid.uuid4()),
                    "device_id": dev.device_id,
                    "zone_id": zid,
                    "measured_at": t_ble_s1.isoformat(),
                    "latitude": 12.67,
                    "longitude": 108.04,
                    "accuracy_m": 6.5,
                    "coord_source": "gps_filtered",
                    "raw_samples": [
                        {
                            "moisture": 42.0 + (i % 3) * 0.2,
                            "temperature": 26.0,
                            "ec": 640.0 + i,
                            "ph": 6.3,
                            "nitrogen": 70.0,
                            "phosphorus": 30.0,
                            "potassium": 105.0,
                        }
                        for i in range(5)
                    ],
                }
            ]
        },
    )
    assert r_ble.status_code == 200, r_ble.text
    ble_item = r_ble.json()["results"][0]
    assert ble_item["status"] == "SYNCED"
    ble_rec = db_session.query(TelemetryRecord).filter(TelemetryRecord.id == ble_item["telemetry_record_id"]).first()
    ble_batch = db_session.query(SoilBatch).filter(SoilBatch.id == ble_item["batch_id"]).first()
    assert ble_rec.season_id == s1_id
    assert ble_batch.season_id == s1_id

    # Ingest Season 2 telemetry with lower pH and higher EC -> verify /seasons/compare detects acidification & salinity delta
    r_tel2 = client.post(
        "/api/v1/telemetry/",
        json={
            "device_id": dev.device_id,
            "moisture": 39.0,
            "temperature": 27.0,
            "ec": 1080.0,
            "ph": 5.7,
            "nitrogen": 55.0,
            "phosphorus": 22.0,
            "potassium": 85.0,
        },
    )
    assert r_tel2.status_code == 201
    rec2_id = r_tel2.json()["record_id"]
    rec2 = db_session.query(TelemetryRecord).filter(TelemetryRecord.id == rec2_id).first()
    assert rec2.season_id == s2_id

    # Verify telemetry history filter by season_id
    hist_s1 = client.get(f"/api/v1/telemetry/history?season_id={s1_id}").json()
    hist_s2 = client.get(f"/api/v1/telemetry/history?season_id={s2_id}").json()
    assert len(hist_s1) == 2
    assert len(hist_s2) == 1

    # Verify multi-season comparison report
    cmp_res = client.get(f"/api/v1/farms/zones/{zid}/seasons/compare")
    assert cmp_res.status_code == 200
    cmp_body = cmp_res.json()
    assert cmp_body["season_count"] == 2
    deltas = cmp_body["deltas_vs_previous"]
    assert deltas is not None
    assert deltas["latest_season_id"] == s2_id
    assert deltas["previous_season_id"] == s1_id
    assert deltas["delta_ph"] <= -0.5
    assert deltas["delta_ec"] >= 400.0
    assert any("chua" in note.lower() for note in cmp_body["trend_notes_vi"])
    assert any("ec" in note.lower() for note in cmp_body["trend_notes_vi"])

    # Verify AIEvaluation persisted season_id & growth_stage
    eval_s2 = (
        db_session.query(AIEvaluation)
        .filter(AIEvaluation.telemetry_id == rec2_id)
        .first()
    )
    assert eval_s2 is not None
    assert eval_s2.season_id == s2_id
    assert eval_s2.growth_stage == "seedling"


def test_qa_three_layer_scenarios_override_nmax_pillars_and_grouped_crops(farmer_setup):
    client, _db, _user, _dev, _farm, _zone = farmer_setup

    # Test 1: Durian flowering at moisture=22% (inside flowering target above WP) + Lab N=95
    # Must NOT raise false drought emergency, MUST catch excess Nitrogen (N > 50)
    r1 = client.post(
        "/api/v1/soil-ai/evaluate",
        json={
            "moisture": 22.0,
            "temperature": 27.0,
            "ec": 600.0,
            "ph": 5.8,
            "nitrogen": 95.0,
            "phosphorus": 35.0,
            "potassium": 120.0,
            "npk_is_lab_verified": True,
            "latitude": 10.925,
            "longitude": 107.385,
            "target_crop_id": "durian",
            "growth_stage": "flowering",
        },
    )
    assert r1.status_code == 200
    b1 = r1.json()
    assert "khô hạn" not in b1["overall_title"].lower()
    assert b1["stage_soil_analysis"]["stage_status"] == "RISK"
    assert any("dư đạm" in w.lower() for w in b1["stage_soil_analysis"]["stage_warnings"])
    ph_p1 = next(p for p in b1["pillars"] if p["key"] == "chemical_ph")
    assert ph_p1["status"] == "TOT"

    # Test 2: Acidic lock pH=4.4 -> locks NPK fertilization & prioritizes liming
    r2 = client.post(
        "/api/v1/soil-ai/evaluate",
        json={
            "moisture": 22.0,
            "temperature": 27.0,
            "ec": 600.0,
            "ph": 4.4,
            "latitude": 10.925,
            "longitude": 107.385,
            "target_crop_id": "durian",
            "growth_stage": "vegetative",
        },
    )
    assert r2.status_code == 200
    b2 = r2.json()
    assert b2["risk_level"] == "HIGH"
    assert b2["action_plan"][0]["priority"] == "KHAN_CAP"
    all_plan_text = " ".join(s["title"] + " " + s["detail"] for s in b2["action_plan"]).lower()
    assert "vôi" in all_plan_text
    assert "khóa" in all_plan_text or "không bón" in all_plan_text

    # Test 3: Xuan Loc Dong Nai empty land (moisture=31%, pH=5.6, EC=420)
    # Physical pillar must NOT say "thiếu nước"; pH pillar must be TOT; grouped crops expose perennial & short_mid
    r3 = client.post(
        "/api/v1/soil-ai/evaluate",
        json={
            "moisture": 31.0,
            "temperature": 27.0,
            "ec": 420.0,
            "ph": 5.6,
            "latitude": 10.925,
            "longitude": 107.385,
        },
    )
    assert r3.status_code == 200
    b3 = r3.json()
    phys_p3 = next(p for p in b3["pillars"] if p["key"] == "physical")
    ph_p3 = next(p for p in b3["pillars"] if p["key"] == "chemical_ph")
    assert "thiếu nước" not in phys_p3["short_note"].lower()
    assert ph_p3["status"] == "TOT"
    grouped = b3["crop_recommendations_by_group"]
    assert len(grouped["perennial_strategic"]) == 3
    assert len(grouped["short_mid_rotation"]) == 3
    assert all(c["risk_tier"] == "perennial_high_capex" for c in grouped["perennial_strategic"])
    assert all(c["risk_tier"] != "perennial_high_capex" for c in grouped["short_mid_rotation"])

