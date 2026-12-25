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
