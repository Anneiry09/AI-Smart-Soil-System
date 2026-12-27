"""Tests for 29-crop catalog, quick zone create/update with crop_type, and crop-aware AI evaluation."""

from conftest import create_auth_user

from app.modules.soil_ai.evaluator import SoilAIEvaluator


def test_soil_ai_crops_catalog_returns_29_crops(client, db_session):
    _, headers = create_auth_user(db_session, email="crops@smartsoil.vn")
    resp = client.get("/api/v1/soil-ai/crops", headers=headers)
    assert resp.status_code == 200
    body = resp.json()
    assert "crops" in body
    crops = body["crops"]
    assert len(crops) == 29
    ids = {c["crop_id"]: c["name_vi"] for c in crops}
    assert ids["durian"] == "Sầu riêng"
    assert ids["rice"] == "Lúa nước"
    by_id = {c["crop_id"]: c for c in crops}
    assert by_id["durian"]["is_perennial"] is True
    assert by_id["durian"]["risk_tier"] == "perennial_high_capex"
    assert by_id["rice"]["is_perennial"] is False
    assert by_id["watermelon"]["is_perennial"] is False


def test_soil_ai_stages_returns_7_soil_texture_presets(client, db_session):
    _, headers = create_auth_user(db_session, email="presets@smartsoil.vn")
    resp = client.get("/api/v1/soil-ai/stages", headers=headers)
    assert resp.status_code == 200
    body = resp.json()
    assert "stages" in body and len(body["stages"]) == 7
    assert "soil_texture_presets" in body
    presets = body["soil_texture_presets"]
    assert len(presets) == 7
    ids = [p["id"] for p in presets]
    assert ids == [
        "sand",
        "loamy_sand",
        "sandy_loam",
        "loam",
        "red_basalt",
        "alluvial_clay",
        "acid_sulfate",
    ]
    for p in presets:
        assert isinstance(p["label_vi"], str) and p["label_vi"]
        assert isinstance(p["aliases"], list) and len(p["aliases"]) >= 1
        assert p["sand_pct"] >= 0 and p["clay_pct"] >= 0 and p["silt_pct"] >= 0


def test_zone_create_normalizes_blank_soil_type(client, db_session):
    _, headers = create_auth_user(db_session, email="zonecreate@smartsoil.vn")
    farm = client.post(
        "/api/v1/farms/",
        headers=headers,
        json={"name": "Vườn test"},
    ).json()
    res = client.post(
        f"/api/v1/farms/{farm['id']}/zones",
        headers=headers,
        json={"name": "Lô trống đất", "soil_type": "   "},
    )
    assert res.status_code == 201
    assert res.json()["soil_type"] is None


def test_quick_zone_create_and_patch_crop_validation(client, db_session):
    _, headers = create_auth_user(db_session, email="zonecrop@smartsoil.vn")

    # Tạo nhanh lô vườn khi chưa có farm nào -> tự tạo farm mặc định
    create_resp = client.post(
        "/api/v1/farms/zones/quick",
        headers=headers,
        json={"name": "Lô A — Vườn trên", "crop_type": "durian"},
    )
    assert create_resp.status_code == 201
    zone = create_resp.json()
    assert zone["name"] == "Lô A — Vườn trên"
    assert zone["crop_type"] == "durian"
    zone_id = zone["id"]

    # Cập nhật thành Đất trống (chuỗi rỗng -> None)
    clear_resp = client.patch(
        f"/api/v1/farms/zones/{zone_id}",
        headers=headers,
        json={"name": "Lô A — Đất trống", "crop_type": ""},
    )
    assert clear_resp.status_code == 200
    assert clear_resp.json()["name"] == "Lô A — Đất trống"
    assert clear_resp.json()["crop_type"] is None

    # Từ chối crop_type ngoài danh mục 29 cây
    bad_resp = client.patch(
        f"/api/v1/farms/zones/{zone_id}",
        headers=headers,
        json={"crop_type": "invalid_crop_xyz"},
    )
    assert bad_resp.status_code == 422


def test_evaluator_target_crop_and_empty_crop_fallback():
    evaluator = SoilAIEvaluator.get_instance()

    # Có chọn cây đang trồng (durian)
    res_durian = evaluator.evaluate(
        moisture=60.0,
        temperature=27.0,
        ec=620.0,
        ph=6.1,
        n=65.0,
        p=40.0,
        k=125.0,
        latitude=11.94,
        longitude=108.45,
        target_crop_id="durian",
    )
    tce = res_durian.get("target_crop_evaluation")
    assert tce is not None
    assert tce["crop_id"] == "durian"
    assert tce["crop_vi"] == "Sầu riêng"
    assert 0.0 <= float(tce["suitability_score"]) <= 1.0
    assert tce["recommendation_tier"] in (
        "HIGH_SUITABILITY",
        "MODERATE_SUITABILITY",
        "LOW_SUITABILITY",
    )
    assert isinstance(tce.get("advisory_vi"), str) and len(tce["advisory_vi"]) > 10

    # Đất trống -> không có target_crop_evaluation, vẫn có top 5 crop_recommendations
    res_empty = evaluator.evaluate(
        moisture=60.0,
        temperature=27.0,
        ec=620.0,
        ph=6.1,
        n=65.0,
        p=40.0,
        k=125.0,
        latitude=11.94,
        longitude=108.45,
        target_crop_id=None,
    )
    assert res_empty.get("target_crop_evaluation") is None
    assert len(res_empty.get("crop_recommendations", [])) == 5

    # Giá trị legacy không thuộc 29 cây -> fallback an toàn không lỗi
    res_legacy = evaluator.evaluate(
        moisture=60.0,
        temperature=27.0,
        ec=620.0,
        ph=6.1,
        n=65.0,
        p=40.0,
        k=125.0,
        latitude=11.94,
        longitude=108.45,
        target_crop_id="legacy_unknown_crop",
    )
    assert res_legacy.get("target_crop_evaluation") is None
