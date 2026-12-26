"""
Automated Agronomic Invariant Test Suite (29 crops x 5 stages x 6 boundary scenarios = 870 runs)
plus all 6 Golden Test Cases (G1A, G1B, G2, G3A, G3B, G4A, G4B, G5A, G5B, G6A, G6B).

Verifies zero template leakage, Crop Traits isolation, Priority Lock State (`npk_locked`),
monotonic Model 1 Top-3 sorting, acidophilic Hero Score adjustment, and biophysical post-filter.
"""

from __future__ import annotations

import re

import pytest

from app.modules.soil_ai.evaluator import SoilAIEvaluator
from app.modules.soil_ai.stage_agronomy import StageAgronomyAnalyzer

RE_PADDY_FORBIDDEN = re.compile(r"tủ gốc|phủ rơm|rơm rạ quanh gốc", re.IGNORECASE)
RE_NON_FRUIT_FORBIDDEN = re.compile(r"nứt trái|độ ngọt|săn chắc,\s*ngọt", re.IGNORECASE)
RE_UPLAND_FORBIDDEN = re.compile(r"OM5451|mực nước ruộng", re.IGNORECASE)

MATRIX_STAGES = ("seedling", "vegetative", "flowering", "fruiting", "pre_harvest")

# (label, moisture, temp, ec, ph, lat, lon)
BOUNDARY_SCENARIOS = (
    ("heat_38", 35.0, 38.0, 500.0, 6.0, 10.04, 105.78),
    ("cold_17", 35.0, 17.0, 500.0, 6.0, 10.04, 105.78),
    ("wet_80", 80.0, 27.0, 500.0, 6.0, 10.925, 107.385),
    ("acid_44", 35.0, 27.0, 400.0, 4.4, 10.925, 107.385),
    ("saline_3500", 45.0, 29.0, 3500.0, 6.0, 9.60, 106.00),
    ("pre_harvest_wet", 42.0, 25.0, 400.0, 5.8, 21.56, 105.76),
)


def _collect_all_output_text(res: dict) -> str:
    parts = [
        str(res.get("overall_title") or ""),
        str(res.get("overall_summary") or ""),
        str(res.get("primary_risk") or ""),
        str(res.get("crop_prerequisite_note") or ""),
    ]
    for step in res.get("action_plan") or []:
        parts.append(str(step.get("title") or ""))
        parts.append(str(step.get("detail") or ""))
    st = res.get("stage_soil_analysis") or {}
    parts.append(str(st.get("care_focus_vi") or ""))
    parts.extend(str(w) for w in (st.get("stage_warnings") or []))
    for chk in st.get("parameter_checks") or []:
        parts.append(str(chk.get("note_vi") or ""))
        parts.append(str(chk.get("target_text") or ""))
    for act in st.get("recommended_actions") or []:
        parts.append(str(act.get("title") or ""))
        parts.append(str(act.get("detail") or ""))
    return "\n".join(parts)


def test_all_29_crops_have_complete_4_axis_traits():
    analyzer = StageAgronomyAnalyzer.get_instance()
    assert len(analyzer.crop_overrides) == 29
    valid_water = {"flooded_paddy", "upland_well_drained"}
    valid_organ = {"sweet_fruit", "leaf_bud", "grain_seed", "root_tuber", "latex_bark", "spice_pod"}
    valid_ph = {"acidophilic", "neutral_slight_acid"}
    valid_form = {"woody_perennial", "shrub_hedge", "dense_herbaceous"}

    for cid in analyzer.crop_overrides:
        traits = analyzer.resolve_crop_traits(cid)
        assert traits["water_regime"] in valid_water, f"{cid}: bad water_regime"
        assert traits["harvest_organ"] in valid_organ, f"{cid}: bad harvest_organ"
        assert traits["ph_group"] in valid_ph, f"{cid}: bad ph_group"
        assert traits["plant_form"] in valid_form, f"{cid}: bad plant_form"


def test_29_crops_x_5_stages_x_6_boundary_scenarios_invariants():
    """Run all 870 combinations through StageAgronomy + Diagnosis and assert 0 invariant violations."""
    ev = SoilAIEvaluator.get_instance()
    analyzer = StageAgronomyAnalyzer.get_instance()

    # Pre-fetch base Model 2B + Model 1 payloads per boundary scenario to keep 870-run runtime ~2s
    base_cache = {}
    for s_name, m, t, ec, ph, lat, lon in BOUNDARY_SCENARIOS:
        base_res = ev.evaluate(
            moisture=m,
            temperature=t,
            ec=ec,
            ph=ph,
            n=45.0,
            p=35.0,
            k=110.0,
            latitude=lat,
            longitude=lon,
            npk_is_lab_verified=True,
        )
        # Invariant 5: Model 1 Top 3 in each group always monotonically descending (#1 >= #2 >= #3)
        for grp_key in ("perennial_strategic", "short_mid_rotation"):
            grp_list = base_res["crop_recommendations_by_group"][grp_key]
            pcts = [float(x["confidence_percent"]) for x in grp_list]
            assert pcts == sorted(pcts, reverse=True), f"{s_name}/{grp_key} not sorted descending: {pcts}"
        base_cache[s_name] = base_res

    violations = []
    total_checked = 0

    for cid in sorted(analyzer.crop_overrides.keys()):
        traits = analyzer.resolve_crop_traits(cid)
        for stage in MATRIX_STAGES:
            for s_name, m, t, ec, ph, lat, lon in BOUNDARY_SCENARIOS:
                total_checked += 1
                payload = {
                    "soil_health": dict(base_cache[s_name]["soil_health"]),
                    "soil_hydraulics": dict(base_cache[s_name]["soil_hydraulics"]),
                    "soil_profile": dict(base_cache[s_name]["soil_profile"]),
                    "target_crop_evaluation": None,
                }
                res = ev.apply_stage_overlay(
                    payload,
                    moisture=m,
                    temperature=t,
                    ec=ec,
                    ph=ph,
                    n=45.0,
                    p=35.0,
                    k=110.0,
                    target_crop_id=cid,
                    growth_stage=stage,
                    npk_is_lab_verified=True,
                )
                st = res["stage_soil_analysis"]
                full_text = _collect_all_output_text(res)

                # Invariant 1: flooded_paddy NEVER suggests mulching/straw around base
                if traits["water_regime"] == "flooded_paddy":
                    hit = RE_PADDY_FORBIDDEN.search(full_text)
                    if hit:
                        violations.append(f"[{cid}/{stage}/{s_name}] flooded_paddy leaked '{hit.group(0)}'")

                # Invariant 2: non-sweet_fruit NEVER mentions fruit cracking / sweetness
                if traits["harvest_organ"] != "sweet_fruit":
                    hit = RE_NON_FRUIT_FORBIDDEN.search(full_text)
                    if hit:
                        violations.append(f"[{cid}/{stage}/{s_name}] harvest_organ={traits['harvest_organ']} leaked '{hit.group(0)}'")

                # Invariant 3: upland NEVER mentions paddy-only OM5451 / mực nước ruộng
                if traits["water_regime"] != "flooded_paddy":
                    hit = RE_UPLAND_FORBIDDEN.search(full_text)
                    if hit:
                        violations.append(f"[{cid}/{stage}/{s_name}] upland leaked '{hit.group(0)}'")

                # Invariant 4: npk_locked == True -> npk_balance NEVER OPTIMAL or INFO
                if st["npk_locked"]:
                    npk_chk = next(c for c in st["parameter_checks"] if c["key"] == "npk_balance")
                    if npk_chk["status"] in ("OPTIMAL", "INFO"):
                        violations.append(f"[{cid}/{stage}/{s_name}] npk_locked=True but npk_balance={npk_chk['status']}")

    assert total_checked == 29 * 5 * 6
    assert not violations, f"Found {len(violations)} invariant violations:\n" + "\n".join(violations[:15])


def test_six_golden_cases_g1_to_g6():
    """Verify all 6 Golden Test Cases (G1A/B, G2, G3A/B, G4A/B, G5A/B, G6A/B) end-to-end."""
    ev = SoilAIEvaluator.get_instance()

    # G1A (23.5%) & G1B (28.4%) — Durian Flowering Baseline
    g1a = ev.evaluate(23.5, 27.5, 71.0, 5.58, 25.0, 83.0, 136.0, latitude=10.925, longitude=107.385, target_crop_id="durian", growth_stage="flowering", npk_is_lab_verified=True)
    assert g1a["stage_soil_analysis"]["stage_status"] == "OPTIMAL"
    assert g1a["stage_soil_analysis"]["stage_score"] >= 88.0
    assert g1a["soil_health"]["health_score"] >= 88.0
    assert g1a["risk_level"] == "LOW"

    g1b = ev.evaluate(28.4, 27.5, 71.0, 5.58, 25.0, 83.0, 136.0, latitude=10.925, longitude=107.385, target_crop_id="durian", growth_stage="flowering", npk_is_lab_verified=True)
    assert g1b["soil_health"]["health_score"] >= 85.0
    assert g1b["stage_soil_analysis"]["stage_score"] >= 85.0
    assert g1b["risk_level"] != "HIGH"
    assert "thiếu nước" not in g1b["overall_summary"].lower()

    # G2 — Durian Acid Lock (Xuan Loc upland pH 4.4, EC 400)
    g2 = ev.evaluate(35.0, 27.0, 400.0, 4.4, 45.0, 40.0, 110.0, latitude=10.925, longitude=107.385, target_crop_id="durian", growth_stage="fruiting", npk_is_lab_verified=True)
    assert g2["risk_level"] == "HIGH"
    assert "phèn" not in g2["soil_profile"]["profile_name"].lower()
    assert "phèn" not in g2["overall_title"].lower()
    assert "chua nặng" in g2["soil_profile"]["profile_name"].lower()
    assert g2["stage_soil_analysis"]["npk_locked"] is True
    g2_npk = next(c for c in g2["stage_soil_analysis"]["parameter_checks"] if c["key"] == "npk_balance")
    assert g2_npk["status"] == "RISK" and "khóa" in g2_npk["status_vi"].lower()

    # G3A (EC 4800) & G3B (EC 3100) — Rice Salinity (Soc Trang)
    g3a = ev.evaluate(75.0, 29.0, 4800.0, 6.0, 50.0, 25.0, 100.0, latitude=9.60, longitude=106.00, target_crop_id="rice", growth_stage="vegetative", npk_is_lab_verified=True)
    g3b = ev.evaluate(75.0, 29.0, 3100.0, 6.0, 50.0, 25.0, 100.0, latitude=9.60, longitude=106.00, target_crop_id="rice", growth_stage="vegetative", npk_is_lab_verified=True)
    assert g3a["risk_level"] == "CRITICAL"
    assert g3b["risk_level"] in ("HIGH", "CRITICAL")
    assert g3a["stage_soil_analysis"]["stage_score"] < g3b["stage_soil_analysis"]["stage_score"]
    g3a_txt = _collect_all_output_text(g3a)
    assert "2000" in g3a_txt and "gypsum" in g3a_txt.lower() and "OM5451" in g3a_txt
    assert g3a["crop_recommendations_by_group"]["perennial_strategic"][0]["crop_id"] == "coconut"

    # G4A (18C) & G4B (37C) — Rice Booting Thermal Stress (Can Tho)
    g4a = ev.evaluate(70.0, 18.0, 500.0, 6.2, 45.0, 30.0, 110.0, latitude=10.04, longitude=105.78, target_crop_id="rice", growth_stage="flowering", npk_is_lab_verified=True)
    g4b = ev.evaluate(70.0, 37.0, 500.0, 6.2, 45.0, 30.0, 110.0, latitude=10.04, longitude=105.78, target_crop_id="rice", growth_stage="flowering", npk_is_lab_verified=True)
    g4a_t = next(c for c in g4a["stage_soil_analysis"]["parameter_checks"] if c["key"] == "temperature")
    g4b_t = next(c for c in g4b["stage_soil_analysis"]["parameter_checks"] if c["key"] == "temperature")
    assert g4a_t["status"] in ("WARNING", "RISK")
    assert g4b_t["status"] == "RISK"
    assert g4b["stage_soil_analysis"]["stage_score"] <= 85.0
    assert g4b["soil_health"]["health_score"] <= 85.0
    assert "ẩm/dinh dưỡng" not in g4b["primary_risk"].lower()
    assert "Ngập nông" in g4a["stage_soil_analysis"]["target_moisture_label_vi"]
    assert not RE_PADDY_FORBIDDEN.search(_collect_all_output_text(g4a))
    assert not RE_PADDY_FORBIDDEN.search(_collect_all_output_text(g4b))
    # Biophysical post-filter: cinnamon & pepper dropped out of Can Tho Top-3 perennials
    g4_per_ids = [c["crop_id"] for c in g4b["crop_recommendations_by_group"]["perennial_strategic"]]
    assert "cinnamon" not in g4_per_ids and "pepper" not in g4_per_ids

    # G5A & G5B — Acidophilic Tea (Thai Nguyen, pH 4.8)
    g5a = ev.evaluate(35.0, 24.0, 350.0, 4.8, 60.0, 30.0, 110.0, latitude=21.56, longitude=105.76, target_crop_id="tea", growth_stage="pre_harvest", npk_is_lab_verified=True)
    g5b = ev.evaluate(28.0, 24.0, 350.0, 4.8, 60.0, 30.0, 110.0, latitude=21.56, longitude=105.76, target_crop_id="tea", growth_stage="vegetative", npk_is_lab_verified=True)
    assert g5a["soil_profile"]["profile_name"] == "Đất chua"
    assert "trung tính" not in g5a["soil_profile"]["profile_name"].lower()
    assert g5a["soil_health"]["health_score"] > g5a["soil_hydraulics"]["sqi_score"]
    assert g5a["soil_health"]["health_score"] >= 74.0
    assert not RE_NON_FRUIT_FORBIDDEN.search(_collect_all_output_text(g5a))
    assert "ẩm/dinh dưỡng" not in g5b["primary_risk"].lower()
    assert "độ ẩm đất" in g5b["primary_risk"].lower()
    # Cold-sensitive dragon_fruit dropped from Thai Nguyen Top-3 rotation
    g5_rot_ids = [c["crop_id"] for c in g5a["crop_recommendations_by_group"]["short_mid_rotation"]]
    assert "dragon_fruit" not in g5_rot_ids

    # G6A (Orange) vs G6B (Maize) at EC 2500 — FAO 29
    g6a = ev.evaluate(32.0, 26.0, 2500.0, 6.0, 50.0, 35.0, 120.0, latitude=10.925, longitude=107.385, target_crop_id="orange", growth_stage="vegetative", npk_is_lab_verified=True)
    g6b = ev.evaluate(32.0, 26.0, 2500.0, 6.0, 50.0, 35.0, 120.0, latitude=10.925, longitude=107.385, target_crop_id="maize", growth_stage="vegetative", npk_is_lab_verified=True)
    assert g6a["stage_soil_analysis"]["stage_score"] < g6b["stage_soil_analysis"]["stage_score"]
    assert g6a["risk_level"] == "CRITICAL" and g6b["risk_level"] == "HIGH"
    assert "K2SO4" in _collect_all_output_text(g6a) and "KCl" in _collect_all_output_text(g6a)


def _make_realistic_raw_samples(moisture: float, temp: float, ec: float, ph: float, n: int = 10) -> list[dict]:
    """Build a 10-sample jittered window around target values to pass Model 2A Sensor Guard."""
    m_off = [-0.25, 0.15, -0.10, 0.30, -0.20, 0.10, -0.15, 0.25, -0.05, 0.05]
    t_off = [-0.15, 0.10, -0.05, 0.20, -0.10, 0.05, -0.10, 0.15, -0.05, 0.05]
    e_off = [-8.0, 6.0, -4.0, 10.0, -6.0, 4.0, -5.0, 7.0, -2.0, 2.0]
    p_off = [-0.03, 0.02, -0.01, 0.03, -0.02, 0.01, -0.02, 0.02, -0.01, 0.01]
    samples = []
    for i in range(n):
        samples.append(
            {
                "moisture": round(max(0.0, moisture + m_off[i % len(m_off)]), 2),
                "temperature": round(temp + t_off[i % len(t_off)], 2),
                "ec": round(max(0.0, ec + e_off[i % len(e_off)]), 1),
                "ph": round(max(0.0, min(14.0, ph + p_off[i % len(p_off)])), 2),
            }
        )
    return samples


def test_regression_tc1_drought_blocker_locks_npk():
    """TC-1 (G3-5): Drought below WP must lock NPK and mark npk_balance RISK / Tạm khóa NPK."""
    ev = SoilAIEvaluator.get_instance()
    res = ev.evaluate(
        moisture=20.0,
        temperature=23.0,
        ec=250.0,
        ph=4.9,
        n=0.0,
        p=0.0,
        k=0.0,
        latitude=12.67,
        longitude=108.04,
        target_crop_id="coffee_arabica",
        growth_stage="flowering",
        npk_is_lab_verified=False,
        raw_samples=_make_realistic_raw_samples(20.0, 23.0, 250.0, 4.9),
    )
    assert res["sensor_guard"]["status"] == "VALID_SOIL"
    st = res["stage_soil_analysis"]
    assert st["npk_locked"] is True
    assert st.get("npk_lock_reason_vi")
    npk_chk = next(c for c in st["parameter_checks"] if c["key"] == "npk_balance")
    assert npk_chk["status"] == "RISK"
    assert "Tạm khóa NPK" in npk_chk["status_vi"]


def test_regression_tc2_sqi_boundary_dynamic_advisory_and_shap_dedup():
    """TC-2 (G2-3, G3-3, G3-6): Consistent SQI tier at ~70, dynamic advisory_vi, single canonical SHAP key."""
    ev = SoilAIEvaluator.get_instance()
    res = ev.evaluate(
        moisture=26.0,
        temperature=23.0,
        ec=250.0,
        ph=4.9,
        n=30.0,
        p=45.0,
        k=130.0,
        latitude=12.67,
        longitude=108.04,
        target_crop_id="coffee_robusta",
        growth_stage="flowering",
        npk_is_lab_verified=True,
        raw_samples=_make_realistic_raw_samples(26.0, 23.0, 250.0, 4.9),
    )
    assert res["sensor_guard"]["status"] == "VALID_SOIL"
    # G3-3: Unified tier across soil_health, soil_hydraulics, and pillars[nutrition_npk]
    tier_map = {
        "HIGH": ("TOT", "TOT"),
        "MODERATE": ("TRUNG_BINH", "CANH_BAO"),
        "LOW": ("KEM", "NGUY_HIEM"),
    }
    sqi_tier = res["soil_hydraulics"]["sqi_tier"]
    expected_health_code, expected_pillar_status = tier_map[sqi_tier]
    pillar_npk = next(p for p in res["pillars"] if p["key"] == "nutrition_npk")
    assert res["soil_health"]["code"] == expected_health_code
    assert pillar_npk["status"] == expected_pillar_status

    # G2-3: Dynamic advisory_vi mentions pH (actual failed metric), never hardcoded "độ mặn/ẩm"
    advisory = res["target_crop_evaluation"]["advisory_vi"]
    assert "độ mặn/ẩm" not in advisory.lower()
    assert "độ chua ph" in advisory.lower()

    # G3-6: No duplicate SHAP arrays inside soil_health; canonical root shap_top_factors present
    assert "top_influencing_factors" not in res["soil_health"]
    assert "shap_top_factors" not in res["soil_health"]
    assert isinstance(res.get("shap_top_factors"), list) and len(res["shap_top_factors"]) > 0


def test_regression_tc3_cassava_preharvest_waterlogging_and_root_tuber_nk():
    """TC-3 (G2-4, G3-1, G3-2): Cassava waterlogging_sensitive, drainage action, MEDIUM advisory, root_tuber N-K wording."""
    ev = SoilAIEvaluator.get_instance()
    res = ev.evaluate(
        moisture=42.0,
        temperature=30.0,
        ec=300.0,
        ph=5.4,
        n=65.0,
        p=25.0,
        k=110.0,
        latitude=11.33,
        longitude=106.10,
        target_crop_id="cassava",
        growth_stage="pre_harvest",
        npk_is_lab_verified=True,
        raw_samples=_make_realistic_raw_samples(42.0, 30.0, 300.0, 5.4),
    )
    assert res["sensor_guard"]["status"] == "VALID_SOIL"
    st = res["stage_soil_analysis"]
    # G3-1
    assert st["crop_traits"]["waterlogging_sensitive"] is True
    action_text = "\n".join(f"{a.get('title', '')} {a.get('detail', '')}" for a in res["action_plan"])
    assert re.search(r"khơi.*rãnh|thoát nước", action_text, re.IGNORECASE)

    # G3-2
    advisory = res["target_crop_evaluation"]["advisory_vi"]
    assert "Duy trì độ ẩm và chế độ bón phân cân đối" not in advisory
    assert "độ ẩm đất" in advisory.lower()
    assert "dinh dưỡng n-p-k" in advisory.lower()

    # G2-4
    full_text = _collect_all_output_text(res)
    assert not re.search(r"tồn dư nitrat|duy trì Kali|nứt trái|ngọt quả", full_text, re.IGNORECASE)
    assert "bật chồi" in full_text.lower() and "tinh bột" in full_text.lower()


def test_regression_tc4_orange_drought_salinity_labels_temp_and_sop():
    """TC-4 (G2-1, G2-2, G2-5, G3-1, G3-4): Orange drought+salinity stress tags, no false heat, min moisture target, KCl/K2SO4 preserved."""
    ev = SoilAIEvaluator.get_instance()
    res = ev.evaluate(
        moisture=15.0,
        temperature=33.0,
        ec=2200.0,
        ph=6.0,
        n=45.0,
        p=30.0,
        k=110.0,
        latitude=10.25,
        longitude=105.97,
        target_crop_id="orange",
        growth_stage="fruiting",
        npk_is_lab_verified=True,
        raw_samples=_make_realistic_raw_samples(15.0, 33.0, 2200.0, 6.0),
    )
    assert res["sensor_guard"]["status"] == "VALID_SOIL"
    st = res["stage_soil_analysis"]
    # G3-1
    assert st["crop_traits"]["waterlogging_sensitive"] is True

    # G2-1
    tags_joined = " | ".join(res["soil_profile"]["tags"])
    assert "Nghèo khoáng hòa tan" not in tags_joined
    assert "kém dinh dưỡng" not in res["soil_health"]["label_vi"].lower()

    # G2-2 (33C is OPTIMAL for orange fruiting -> zero heat/cooling leakage)
    for field in ("overall_title", "overall_summary", "crop_prerequisite_note"):
        assert not re.search(r"Nhiệt|giải nhiệt", str(res.get(field) or ""), re.IGNORECASE), f"{field} leaked heat text: {res.get(field)}"

    # G2-5 (must use target_moisture_min_pct ~31%, not upper bound 34%)
    prereq = str(res.get("crop_prerequisite_note") or "")
    assert "31%" in prereq or "31–34%" in prereq
    assert "tối thiểu 34%" not in prereq

    # G3-4 (root action_plan preserves KCl avoidance & K2SO4 / SOP recommendation)
    root_actions_text = "\n".join(f"{a.get('title', '')} {a.get('detail', '')}" for a in res["action_plan"])
    assert "KCl" in root_actions_text
    assert "K2SO4" in root_actions_text or "SOP" in root_actions_text
