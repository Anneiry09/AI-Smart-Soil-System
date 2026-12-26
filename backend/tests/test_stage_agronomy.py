"""Unit tests for Layer 3 Crop-Stage Agronomy Engine (stage_agronomy.py)."""

import math
import pytest

from app.modules.soil_ai.stage_agronomy import (
    CANONICAL_GROWTH_STAGES,
    StageAgronomyAnalyzer,
)
from app.modules.soil_ai.v2_engine import SoilV2Engine


def test_all_29_model1_crops_covered_across_all_7_stages():
    v2 = SoilV2Engine.get_instance()
    analyzer = StageAgronomyAnalyzer.get_instance()

    assert len(v2.crop_ids) == 29
    for crop_id in v2.crop_ids:
        assert crop_id in analyzer.crop_overrides, f"Missing crop override for {crop_id}"
        for stage in CANONICAL_GROWTH_STAGES:
            res = analyzer.analyze(
                crop_id=crop_id,
                growth_stage=stage,
                moisture=45.0,
                temperature=26.0,
                ec=700.0,
                ph=6.0,
                n=60.0,
                p=30.0,
                k=100.0,
                soil_hydraulics={
                    "fc_vol_pct": 38.0,
                    "wp_vol_pct": 18.0,
                    "awc_vol_pct": 20.0,
                    "usda_texture_vi": "Đất thịt pha sét",
                },
            )
            assert 0.0 <= res["stage_score"] <= 100.0
            assert math.isfinite(res["paw_pct"])
            assert res["stage_status"] in ("OPTIMAL", "ATTENTION", "RISK")
            assert len(res["parameter_checks"]) == 5
            assert len(res["recommended_actions"]) >= 1
            assert "RS485" in res["npk_disclaimer_vi"]


def test_paw_target_moisture_adapts_to_sandy_vs_clay_soil_from_model2b():
    analyzer = StageAgronomyAnalyzer.get_instance()
    sandy = analyzer.analyze(
        crop_id="durian",
        growth_stage="fruiting",
        moisture=20.0,
        temperature=27.0,
        ec=550.0,
        ph=6.0,
        n=50.0,
        p=35.0,
        k=120.0,
        soil_hydraulics={"fc_vol_pct": 22.0, "wp_vol_pct": 9.0, "usda_texture_vi": "Đất cát pha thịt"},
    )
    clay = analyzer.analyze(
        crop_id="durian",
        growth_stage="fruiting",
        moisture=20.0,
        temperature=27.0,
        ec=550.0,
        ph=6.0,
        n=50.0,
        p=35.0,
        k=120.0,
        soil_hydraulics={"fc_vol_pct": 44.0, "wp_vol_pct": 24.0, "usda_texture_vi": "Đất sét"},
    )

    # Same 20% moisture is OPTIMAL on sandy soil (between WP=9 & FC=22) but RISK (below WP=24) on clay!
    sandy_m = next(c for c in sandy["parameter_checks"] if c["key"] == "moisture_paw")
    clay_m = next(c for c in clay["parameter_checks"] if c["key"] == "moisture_paw")
    assert sandy_m["status"] == "OPTIMAL"
    assert clay_m["status"] == "RISK"
    assert sandy["target_moisture_max_pct"] < clay["target_moisture_min_pct"]


def test_durian_flowering_warns_on_high_moisture_and_lab_nitrogen_nmax():
    analyzer = StageAgronomyAnalyzer.get_instance()
    # 1. RS485 default (npk_is_lab_verified=False): N=95 is NOT used to penalize because RS485 NPK is EC-interpolated
    res_rs485 = analyzer.analyze(
        crop_id="durian",
        growth_stage="flowering",
        moisture=22.5,  # Inside 30-55% AWC of FC=30.5, WP=18.0 -> [21.8, 24.9]
        temperature=27.0,
        ec=600.0,
        ph=5.8,
        n=95.0,
        p=35.0,
        k=120.0,
        soil_hydraulics={"fc_vol_pct": 30.5, "wp_vol_pct": 18.0, "usda_texture_vi": "Đất thịt pha sét"},
        npk_is_lab_verified=False,
    )
    npk_rs485 = next(c for c in res_rs485["parameter_checks"] if c["key"] == "npk_balance")
    assert npk_rs485["status"] == "INFO"
    assert res_rs485["stage_score"] == 100.0

    # 2. Lab-verified NPK (Test 1): N=95 > n_max=50 MUST trigger RISK even when K=120 is high!
    res_lab = analyzer.analyze(
        crop_id="durian",
        growth_stage="flowering",
        moisture=22.5,
        temperature=27.0,
        ec=600.0,
        ph=5.8,
        n=95.0,
        p=35.0,
        k=120.0,
        soil_hydraulics={"fc_vol_pct": 30.5, "wp_vol_pct": 18.0, "usda_texture_vi": "Đất thịt pha sét"},
        npk_is_lab_verified=True,
    )
    assert res_lab["stage_status"] == "RISK"
    assert any("dư đạm" in w.lower() for w in res_lab["stage_warnings"])
    npk_lab = next(c for c in res_lab["parameter_checks"] if c["key"] == "npk_balance")
    assert npk_lab["status"] == "RISK"


def test_durian_seedling_enforces_stricter_ec_threshold():
    analyzer = StageAgronomyAnalyzer.get_instance()
    res = analyzer.analyze(
        crop_id="durian",
        growth_stage="seedling",
        moisture=32.0,
        temperature=27.0,
        ec=1100.0,  # Safe for mature staple crops, but RISK for durian seedling (ec_max ~ 936)
        ph=6.0,
        n=40.0,
        p=30.0,
        k=70.0,
        soil_hydraulics={"fc_vol_pct": 38.0, "wp_vol_pct": 16.0},
    )
    ec_check = next(c for c in res["parameter_checks"] if c["key"] == "ec")
    assert ec_check["status"] == "RISK"
    assert res["target_ec_max_us"] < 1100.0


def test_rice_allows_saturated_moisture_during_vegetative_but_not_pre_harvest():
    analyzer = StageAgronomyAnalyzer.get_instance()
    veg = analyzer.analyze(
        crop_id="rice",
        growth_stage="vegetative",
        moisture=88.0,
        temperature=28.0,
        ec=750.0,
        ph=6.0,
        n=70.0,
        p=30.0,
        k=90.0,
        soil_hydraulics={"fc_vol_pct": 42.0, "wp_vol_pct": 20.0},
    )
    pre = analyzer.analyze(
        crop_id="rice",
        growth_stage="pre_harvest",
        moisture=88.0,
        temperature=28.0,
        ec=750.0,
        ph=6.0,
        n=70.0,
        p=30.0,
        k=90.0,
        soil_hydraulics={"fc_vol_pct": 42.0, "wp_vol_pct": 20.0},
    )

    veg_m = next(c for c in veg["parameter_checks"] if c["key"] == "moisture_paw")
    pre_m = next(c for c in pre["parameter_checks"] if c["key"] == "moisture_paw")
    assert veg["allow_saturated_moisture"] is True
    assert veg_m["status"] == "OPTIMAL"
    assert pre["allow_saturated_moisture"] is False
    assert pre_m["status"] == "RISK"


def test_tea_accepts_acidic_soil_as_optimal():
    analyzer = StageAgronomyAnalyzer.get_instance()
    res = analyzer.analyze(
        crop_id="tea",
        growth_stage="vegetative",
        moisture=34.0,
        temperature=22.0,
        ec=500.0,
        ph=4.9,
        n=80.0,
        p=30.0,
        k=90.0,
        soil_hydraulics={"fc_vol_pct": 38.0, "wp_vol_pct": 18.0},
    )
    ph_check = next(c for c in res["parameter_checks"] if c["key"] == "ph")
    assert ph_check["status"] == "OPTIMAL"


def test_degenerate_hydraulics_and_missing_npk_are_handled_gracefully():
    analyzer = StageAgronomyAnalyzer.get_instance()
    res = analyzer.analyze(
        crop_id="watermelon",
        growth_stage="flowering",
        moisture=30.0,
        temperature=27.0,
        ec=600.0,
        ph=6.3,
        n=None,
        p=None,
        k=None,
        soil_hydraulics={"fc_vol_pct": 20.0, "wp_vol_pct": 20.0},  # degenerate fc == wp
        days_since_planting=35,
    )
    assert math.isfinite(res["paw_pct"])
    assert math.isfinite(res["stage_score"])
    npk_check = next(c for c in res["parameter_checks"] if c["key"] == "npk_balance")
    assert npk_check["status"] in ("INFO", "UNKNOWN")


def test_stage_suggestion_by_days_only_moves_forward():
    analyzer = StageAgronomyAnalyzer.get_instance()
    sugg = analyzer.suggest_stage_by_days("watermelon", "vegetative", 35)
    assert sugg is not None
    assert sugg["suggested_stage"] == "flowering"

    # Already past suggested stage -> must NOT suggest moving backwards
    no_back = analyzer.suggest_stage_by_days("watermelon", "fruiting", 35)
    assert no_back is None

    # Perennial crop without fixed day windows -> None
    assert analyzer.suggest_stage_by_days("durian", "vegetative", 200) is None


def test_planting_year_conflict_warns_young_perennial_but_allows_short_cycle():
    analyzer = StageAgronomyAnalyzer.get_instance()
    # Durian planted in 2026 (0 yrs < 4 yrs min bearing) set to flowering -> conflict warning + suggestion
    res_young = analyzer.analyze(
        crop_id="durian",
        growth_stage="flowering",
        moisture=35.0,
        temperature=27.0,
        ec=500.0,
        ph=6.0,
        soil_hydraulics={"fc_vol_pct": 30.5, "wp_vol_pct": 18.0},
        planting_year=2026,
        current_year=2026,
    )
    assert res_young["plant_age_years"] == 0
    assert res_young["stage_suggestion"] is not None
    assert res_young["stage_suggestion"]["suggested_stage"] == "seedling"
    assert any("Xung đột tuổi cây" in w for w in res_young["stage_warnings"])

    # Short-cycle crop planted this year (0 yrs) in flowering -> valid, no age conflict
    res_short = analyzer.analyze(
        crop_id="maize",
        growth_stage="flowering",
        moisture=26.0,
        temperature=27.0,
        ec=500.0,
        ph=6.2,
        soil_hydraulics={"fc_vol_pct": 30.5, "wp_vol_pct": 18.0},
        planting_year=2026,
        current_year=2026,
    )
    assert res_short["plant_age_years"] == 0
    assert res_short["stage_suggestion"] is None
    assert not any("Xung đột tuổi cây" in w for w in res_short["stage_warnings"])


def test_lab_npk_toxic_ceiling_triggers_risk_across_all_stages():
    analyzer = StageAgronomyAnalyzer.get_instance()
    res = analyzer.analyze(
        crop_id="durian",
        growth_stage="fruiting",
        moisture=29.0,
        temperature=27.0,
        ec=700.0,
        ph=6.0,
        n=450.0,
        p=300.0,
        k=500.0,
        soil_hydraulics={"fc_vol_pct": 30.5, "wp_vol_pct": 18.0},
        npk_is_lab_verified=True,
    )
    npk_chk = next(c for c in res["parameter_checks"] if c["key"] == "npk_balance")
    assert npk_chk["status"] == "RISK"
    assert any("Ngộ độc quá liều phân bón" in w for w in res["stage_warnings"])


def test_audit_v2_layer0_hero_sync_hazard_queue_and_model1_post_filter():
    from app.modules.soil_ai.evaluator import SoilAIEvaluator

    ev = SoilAIEvaluator.get_instance()

    # T10: Layer 0 blocks non-physical bounds (temp=58, ec=9999, ph=1.2)
    t10 = ev.evaluate(100.0, 58.0, 9999.0, 1.2, 999.0, 999.0, 999.0, latitude=10.925, longitude=107.385)
    assert t10["is_hardware_error"] is True
    assert len(t10["fault_reasons"]) >= 3

    # T06: Ben Tre acid (3.7) + saline (1850) + wet (78%) -> Hero sync <=40, drainage+leach first, coconut > durian
    t06 = ev.evaluate(78.0, 31.0, 1850.0, 3.7, 40.0, 30.0, 100.0, latitude=10.116, longitude=106.583, target_crop_id="durian", growth_stage="fruiting")
    assert t06["is_hardware_error"] is False
    assert t06["soil_health"]["health_score"] <= 40.0
    assert "xả" in t06["action_plan"][0]["title"].lower()
    per_ids = [c["crop_id"] for c in t06["crop_recommendations_by_group"]["perennial_strategic"]]
    assert "coconut" in per_ids
    if "durian" in per_ids:
        assert per_ids.index("coconut") < per_ids.index("durian")
    assert "rất thuận lợi" not in t06["target_crop_evaluation"]["advisory_vi"].lower()

    # T07: Drought (14%) + Heat (39C) + Seedling EC (1650) -> Hero sync <=40, 1 watering step, EC + heat actions included
    t07 = ev.evaluate(14.0, 39.0, 1650.0, 6.0, 40.0, 35.0, 100.0, latitude=12.666, longitude=108.037, target_crop_id="durian", growth_stage="seedling")
    assert t07["soil_health"]["health_score"] <= 40.0
    titles_t07 = " | ".join(a["title"].lower() for a in t07["action_plan"])
    assert "tưới cứu ẩm" in titles_t07
    assert "ec" in titles_t07
    assert "giải nhiệt" in titles_t07
    assert sum(1 for a in t07["action_plan"] if "tưới cứu ẩm" in a["title"].lower()) == 1

    # T10B: Valid extreme multi-hazard (92%, 42C, EC 3200, pH 3.5, Lab N450/P300/K500)
    t10b = ev.evaluate(92.0, 42.0, 3200.0, 3.5, 450.0, 300.0, 500.0, latitude=10.925, longitude=107.385, target_crop_id="durian", growth_stage="fruiting", npk_is_lab_verified=True)
    assert t10b["is_hardware_error"] is False
    p4 = next(p for p in t10b["pillars"] if p["key"] == "nutrition_npk")
    assert "ion khoáng hòa tan thấp" not in p4["short_note"].lower()
    assert "ngưng tưới" not in " | ".join(a["title"].lower() for a in t10b["action_plan"])


def test_dot2_smaf_sqi_treeshap_pillar4_and_advisory():
    """Verify Đợt 2 Phần A (Pillar 4 + Model 1 advisory_vi) and Phần C (4 SMAF SQI + TreeSHAP gates)."""
    from app.modules.soil_ai.evaluator import SoilAIEvaluator

    ev = SoilAIEvaluator.get_instance()

    def shap_map(res):
        return {item["feature"]: item["shap_value"] for item in res["soil_hydraulics"]["shap_attributions"]}

    # Gate 4a: Healthy VN soil (T01 / T08A) in [75, 92]
    t01 = ev.evaluate(22.0, 27.0, 600.0, 5.8, 180.0, 5.0, 10.0, latitude=10.925, longitude=107.385, target_crop_id="durian", growth_stage="flowering")
    t08a = ev.evaluate(22.0, 27.0, 600.0, 5.8, 40.0, 35.0, 100.0, latitude=10.925, longitude=107.385, target_crop_id="durian", growth_stage="flowering")
    assert 75.0 <= t01["soil_hydraulics"]["sqi_score"] <= 92.0
    assert 75.0 <= t08a["soil_hydraulics"]["sqi_score"] <= 92.0

    # Gate 1 + Phần A: T05 (pH=8.2, EC=750, Ninh Thuận)
    t05 = ev.evaluate(38.0, 29.0, 750.0, 8.2, 40.0, 45.0, 100.0, latitude=11.575, longitude=108.989, target_crop_id="durian", growth_stage="fruiting", npk_is_lab_verified=True)
    assert shap_map(t05)["ph_h2o"] < 0.0
    assert t05["soil_hydraulics"]["sqi_score"] < 75.0
    p4_t05 = next(p for p in t05["pillars"] if p["key"] == "nutrition_npk")
    assert "ion khoáng hòa tan thấp" not in p4_t05["short_note"].lower()
    assert "phù hợp nền thấp" in t05["target_crop_evaluation"]["advisory_vi"].lower()

    # Gate 2: T06 (EC=1.85), T07 (EC=1.65), T10B (EC=3.20) -> ec_dsm TreeSHAP < 0
    t06 = ev.evaluate(78.0, 31.0, 1850.0, 3.7, 40.0, 30.0, 100.0, latitude=10.116, longitude=106.583, target_crop_id="durian", growth_stage="fruiting")
    t07 = ev.evaluate(14.0, 39.0, 1650.0, 6.0, 40.0, 35.0, 100.0, latitude=12.666, longitude=108.037, target_crop_id="durian", growth_stage="seedling")
    t10b = ev.evaluate(92.0, 42.0, 3200.0, 3.5, 450.0, 300.0, 500.0, latitude=10.925, longitude=107.385, target_crop_id="durian", growth_stage="fruiting", npk_is_lab_verified=True)
    assert shap_map(t06)["ec_dsm"] < 0.0
    assert shap_map(t07)["ec_dsm"] < 0.0
    assert shap_map(t10b)["ec_dsm"] < 0.0
    assert "phù hợp nền thấp" in t07["target_crop_evaluation"]["advisory_vi"].lower()

    # Gate 4b: T10B extreme acid+saline SQI < 45
    assert t10b["soil_hydraulics"]["sqi_score"] < 45.0

    # Gate 3: T08A (pH=5.8) vs T08B (pH=4.5) -> SQI drop >= 8 pts & ph_h2o TreeSHAP negative
    t08b = ev.evaluate(22.0, 27.0, 600.0, 4.5, 40.0, 35.0, 100.0, latitude=10.925, longitude=107.385, target_crop_id="durian", growth_stage="flowering")
    assert (t08a["soil_hydraulics"]["sqi_score"] - t08b["soil_hydraulics"]["sqi_score"]) >= 8.0
    assert shap_map(t08b)["ph_h2o"] < 0.0

    # No double penalty on Hero Score (soil_health.health_score == min(sqi_score, stage_score))
    assert abs(t05["soil_health"]["health_score"] - 51.7) <= 0.5
    expected_t06_hero = round(min(t06["soil_hydraulics"]["sqi_score"], t06["stage_soil_analysis"]["stage_score"]), 1)
    assert abs(t06["soil_health"]["health_score"] - expected_t06_hero) <= 0.2
    assert t06["soil_health"]["health_score"] <= 30.0
    assert t07["soil_health"]["health_score"] == t07["stage_soil_analysis"]["stage_score"]
    assert t07["soil_health"]["health_score"] <= 26.0
    assert abs(t08b["soil_health"]["health_score"] - 54.0) <= 0.5
    assert t10b["soil_health"]["health_score"] == 0.0



