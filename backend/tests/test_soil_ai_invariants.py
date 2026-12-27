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
RE_LATEX_BARK_FORBIDDEN = re.compile(r"quả chín|trọng lượng hạt|đổ ngã|chậm chín", re.IGNORECASE)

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

                # Invariant 6 (Phase 1): flooded_paddy with moisture <= 95 NEVER gets "Ngập úng" tag
                if traits["water_regime"] == "flooded_paddy" and st.get("allow_saturated_moisture") and m <= 95.0:
                    if "Ngập úng" in (res.get("soil_profile", {}).get("tags") or []):
                        violations.append(f"[{cid}/{stage}/{s_name}] flooded_paddy got false 'Ngập úng' tag at {m}%")

                # Invariant 7 (Phase 1): diagnostic_facts always present and matches stage diagnostic_facts
                if res.get("diagnostic_facts") != st.get("diagnostic_facts"):
                    violations.append(f"[{cid}/{stage}/{s_name}] root diagnostic_facts diverged from stage diagnostic_facts")

                # Invariant 8 (Phase 1): drought-only NPK lock never hardcodes "pH/EC" in target_text
                df = res.get("diagnostic_facts") or {}
                if df.get("npk_lock_reason_codes") == ["DROUGHT_BELOW_WP"]:
                    npk_chk = next(c for c in st["parameter_checks"] if c["key"] == "npk_balance")
                    if "pH/EC" in str(npk_chk.get("target_text") or ""):
                        violations.append(f"[{cid}/{stage}/{s_name}] drought-only NPK lock leaked hardcoded 'pH/EC'")

                # Invariant 9 (v6 Fix 2): latex_bark NEVER leaks fruit/grain harvest wording
                if traits["harvest_organ"] == "latex_bark":
                    hit = RE_LATEX_BARK_FORBIDDEN.search(full_text)
                    if hit:
                        violations.append(f"[{cid}/{stage}/{s_name}] latex_bark leaked '{hit.group(0)}'")

    assert total_checked == 29 * 5 * 6
    assert not violations, f"Found {len(violations)} invariant violations:\n" + "\n".join(violations[:15])


def test_six_golden_cases_g1_to_g6():
    """Verify all 6 Golden Test Cases (G1A/B, G2, G3A/B, G4A/B, G5A/B, G6A/B) end-to-end."""
    ev = SoilAIEvaluator.get_instance()

    # G1A (25.5%) & G1B (28.4%) — Durian Flowering Baseline (mid 30-55% AWC of Pedotransfer v2.0 Xuan Loc FC=31.8/WP=21.4 -> 24.5-27.1%)
    g1a = ev.evaluate(25.5, 27.5, 71.0, 5.58, 25.0, 83.0, 136.0, latitude=10.925, longitude=107.385, target_crop_id="durian", growth_stage="flowering", npk_is_lab_verified=True)
    assert g1a["stage_soil_analysis"]["stage_status"] == "OPTIMAL"
    assert g1a["stage_soil_analysis"]["stage_score"] == 100.0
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
    from app.modules.soil_ai.v2_engine import classify_sqi_tier

    sqi_tier = res["soil_hydraulics"]["sqi_tier"]
    _raw_health_code, expected_pillar_status = tier_map[sqi_tier]
    pillar_npk = next(p for p in res["pillars"] if p["key"] == "nutrition_npk")
    assert res["soil_health"]["code"] == classify_sqi_tier(res["soil_health"]["health_score"])["health_code"]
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

    # G2-5 (must use target_moisture_min_pct, not upper bound target_moisture_max_pct)
    from app.modules.soil_ai.v2_engine import round_half_up

    min_m_i = int(round_half_up(st["target_moisture_min_pct"], 0))
    max_m_i = int(round_half_up(st["target_moisture_max_pct"], 0))
    prereq = str(res.get("crop_prerequisite_note") or "")
    assert f"tối thiểu {min_m_i}%" in prereq
    assert f"tối thiểu {max_m_i}%" not in prereq

    # G3-4 (root action_plan preserves KCl avoidance & K2SO4 / SOP recommendation)
    root_actions_text = "\n".join(f"{a.get('title', '')} {a.get('detail', '')}" for a in res["action_plan"])
    assert "KCl" in root_actions_text
    assert "K2SO4" in root_actions_text or "SOP" in root_actions_text


def test_phase1_cashew_waterlogging_sensitive_and_pineapple_unchanged():
    """Phase 1 Bug 1: ONLY cashew has waterlogging_sensitive=True; pineapple MUST remain False (Mekong raised beds)."""
    analyzer = StageAgronomyAnalyzer.get_instance()
    assert analyzer.resolve_crop_traits("cashew")["waterlogging_sensitive"] is True
    assert analyzer.resolve_crop_traits("pineapple")["waterlogging_sensitive"] is False


def test_phase1_w1_w2_w3_and_w3_override():
    """Phase 1 end-to-end verification of W1, W2, W3, W3_override + diagnostic_facts + Bugs 1-6."""
    ev = SoilAIEvaluator.get_instance()

    # W1: Cu M'gar (Dak Lak) — coffee_robusta basalt, Lab ON
    w1 = ev.evaluate(
        moisture=32.0,
        temperature=24.5,
        ec=380.0,
        ph=5.3,
        n=55.0,
        p=40.0,
        k=140.0,
        latitude=12.825,
        longitude=108.075,
        target_crop_id="coffee_robusta",
        growth_stage="fruiting",
        season_context={"planting_year": 2020},
        npk_is_lab_verified=True,
        raw_samples=_make_realistic_raw_samples(32.0, 24.5, 380.0, 5.3),
    )
    assert w1["diagnostic_facts"]["npk_locked"] is False
    assert w1["diagnostic_facts"]["soil_fertility_state"] == "GOOD"
    assert w1["soil_profile"]["profile_code"] == "DAT_CHUA"
    assert w1["stage_soil_analysis"]["stage_score"] >= 80.0

    # W2: Thap Muoi (Dong Thap) — rice flooded 84%, EC 150 low, Lab OFF
    w2 = ev.evaluate(
        moisture=84.0,
        temperature=28.0,
        ec=150.0,
        ph=5.0,
        n=20.0,
        p=10.0,
        k=35.0,
        latitude=10.52,
        longitude=105.84,
        target_crop_id="rice",
        growth_stage="vegetative",
        season_context={"planting_year": 2026},
        npk_is_lab_verified=False,
        raw_samples=_make_realistic_raw_samples(84.0, 28.0, 150.0, 5.0),
    )
    # Bug 1: cashew dropped from Top 1 perennial in lowland Mekong Delta
    w2_per_top1 = w2["crop_recommendations_by_group"]["perennial_strategic"][0]["crop_id"]
    assert w2_per_top1 != "cashew"
    # Bug 2a: high SQI (82+) + low EC must NOT tag "SQI thấp" or "Bạc màu"
    w2_tags = " | ".join(w2["soil_profile"]["tags"])
    assert "SQI thấp" not in w2_tags
    assert "Bạc màu" not in w2["soil_profile"]["profile_name"]
    assert "loãng khoáng hòa tan" in w2_tags.lower()
    # Bug 2b: MEDIUM risk_level must NOT print "Ưu tiên xử lý khẩn cấp" in advisory_vi
    assert w2["risk_level"] == "MEDIUM"
    w2_adv = w2["target_crop_evaluation"]["advisory_vi"]
    assert "xử lý khẩn cấp" not in w2_adv.lower()
    # Bug 3: flooded_paddy at 84% must NOT get "Ngập úng" tag
    assert "Ngập úng" not in w2["soil_profile"]["tags"]
    # Bug 4: low EC failed_metrics must say low dissolved minerals, NOT salinity
    w2_fm = w2["stage_soil_analysis"]["failed_metrics"]
    ec_fm = next(m for m in w2_fm if m["key"] == "ec")
    assert "khoáng hòa tan thấp" in ec_fm["label_vi"].lower()
    assert "độ mặn" not in ec_fm["label_vi"].lower()
    assert "độ mặn" not in w2_adv.lower()
    assert w2["diagnostic_facts"]["ec_condition"] == "LOW_MINERAL_DISSOLVED"
    assert w2["diagnostic_facts"]["moisture_condition"] == "SATURATED_EXPECTED"
    assert w2["diagnostic_facts"]["soil_fertility_state"] == "HIGH_SQI_LOW_EC"

    # W3 (no override): Hoa Thang (Binh Thuan) — watermelon 13.5%, Lab ON
    w3 = ev.evaluate(
        moisture=13.5,
        temperature=30.0,
        ec=420.0,
        ph=6.2,
        n=40.0,
        p=35.0,
        k=130.0,
        latitude=11.065,
        longitude=108.415,
        target_crop_id="watermelon",
        growth_stage="fruiting",
        season_context={"planting_year": 2026},
        npk_is_lab_verified=True,
        raw_samples=_make_realistic_raw_samples(13.5, 30.0, 420.0, 6.2),
    )
    # Bug 5: drought-only NPK lock must state moisture recovery target, NOT hardcoded "pH/EC"
    assert w3["stage_soil_analysis"]["npk_locked"] is True
    assert w3["diagnostic_facts"]["npk_lock_reason_codes"] == ["DROUGHT_BELOW_WP"]
    w3_npk = next(c for c in w3["stage_soil_analysis"]["parameter_checks"] if c["key"] == "npk_balance")
    assert "pH/EC" not in w3_npk["target_text"]
    assert "khôi phục độ ẩm" in w3_npk["target_text"].lower()

    # W3_override: soil_texture_override="loamy_sand" -> realistic sandy FC/WP, no false drought lock
    w3_ov = ev.evaluate(
        moisture=13.5,
        temperature=30.0,
        ec=420.0,
        ph=6.2,
        n=40.0,
        p=35.0,
        k=130.0,
        latitude=11.065,
        longitude=108.415,
        target_crop_id="watermelon",
        growth_stage="fruiting",
        season_context={"planting_year": 2026},
        npk_is_lab_verified=True,
        soil_texture_override="loamy_sand",
        raw_samples=_make_realistic_raw_samples(13.5, 30.0, 420.0, 6.2),
    )
    hyd_ov = w3_ov["soil_hydraulics"]
    assert hyd_ov["usda_texture"] == "loamy_sand"
    assert hyd_ov["wp_vol_pct"] < 10.0
    assert 10.0 <= hyd_ov["fc_vol_pct"] <= 15.0
    assert hyd_ov["moisture_status"] != "DROUGHT_STRESS"
    assert hyd_ov["env_context"]["texture_source"] == "field_override"
    assert hyd_ov["env_context"]["soil_texture_override"] == "loamy_sand"
    assert w3_ov["stage_soil_analysis"]["npk_locked"] is False
    assert w3_ov["diagnostic_facts"]["soil_texture_source"] == "field_override"
    assert w3_ov["diagnostic_facts"]["soil_texture_override"] == "loamy_sand"


def test_phase1_t07_and_high_sqi_low_ec_no_bac_mau():
    """Phase 1 Bug 6 & Bug 2a: T07 high-SOC stress and low-EC high-SQI soil never get DAT_BAC_MAU*."""
    ev = SoilAIEvaluator.get_instance()
    t07 = ev.evaluate(
        moisture=14.0,
        temperature=39.0,
        ec=1650.0,
        ph=6.0,
        n=40.0,
        p=35.0,
        k=100.0,
        latitude=12.666,
        longitude=108.037,
        target_crop_id="durian",
        growth_stage="seedling",
    )
    assert "Bạc màu" not in t07["soil_profile"]["profile_name"]
    assert t07["diagnostic_facts"]["soil_fertility_state"] == "STRESS_DEGRADED"

    # High SOC/SQI soil with ec=1300 >= target_ec_max_us (1200 for durian seedling) -> still stress-degraded, NOT Bạc màu
    t07_mid_ec = ev.evaluate(
        moisture=30.0,
        temperature=27.0,
        ec=1300.0,
        ph=6.0,
        n=40.0,
        p=35.0,
        k=100.0,
        latitude=12.666,
        longitude=108.037,
        target_crop_id="durian",
        growth_stage="seedling",
    )
    assert "Bạc màu" not in t07_mid_ec["soil_profile"]["profile_name"]
    assert t07_mid_ec["diagnostic_facts"]["soil_fertility_state"] == "STRESS_DEGRADED"

    # No-stage low EC on high-SQI basalt soil -> diagnostic_facts present, no "nghèo mùn"
    no_stage_low_ec = ev.evaluate(
        moisture=32.0,
        temperature=25.0,
        ec=180.0,
        ph=5.8,
        latitude=12.825,
        longitude=108.075,
    )
    assert no_stage_low_ec["diagnostic_facts"]["ec_condition"] == "LOW_MINERAL_DISSOLVED"
    assert no_stage_low_ec["diagnostic_facts"]["soil_fertility_state"] == "HIGH_SQI_LOW_EC"
    assert "Bạc màu" not in no_stage_low_ec["soil_profile"]["profile_name"]
    assert no_stage_low_ec["crop_prerequisite_note"] is None


def test_phase2a_vn_coffee_and_regional_benchmarks():
    """Phase 2A (crop-sdm-v2.0): Verify independent VN coffee field sites, regional benchmarks, and anti-saturation."""
    ev = SoilAIEvaluator.get_instance()
    assert ev.v2_engine.crop_model_version == "crop-sdm-v2.0"

    # 1. Independent VN Robusta belt (4 sites): coffee_robusta in Top 2 perennials AND > coffee_arabica
    robusta_sites = [
        (12.825, 108.075, 5.3),  # W1 Cu M'gar (Dak Lak)
        (13.685, 108.075, 5.4),  # Chu Se (Gia Lai)
        (12.445, 107.625, 5.3),  # Dak Mil (Dak Nong)
        (11.548, 107.808, 5.2),  # Bao Loc (Lam Dong)
    ]
    for lat, lon, ph in robusta_sites:
        res = ev.evaluate(32.0, 24.5, 380.0, ph, latitude=lat, longitude=lon)
        per = res["crop_recommendations_by_group"]["perennial_strategic"]
        per_ids = [c["crop_id"] for c in per]
        assert "coffee_robusta" in per_ids[:2], f"({lat},{lon}) Robusta not in Top 2: {per_ids}"
        rob_s = next(c["confidence_percent"] for c in ev._apply_physiological_post_filter(
            ev.v2_engine._score_all_crops(lat, lon, ph), ec=380.0, ph=ph, env_context=res["soil_hydraulics"]["env_context"]
        ) if c["crop_id"] == "coffee_robusta")
        ara_s = next(c["confidence_percent"] for c in ev._apply_physiological_post_filter(
            ev.v2_engine._score_all_crops(lat, lon, ph), ec=380.0, ph=ph, env_context=res["soil_hydraulics"]["env_context"]
        ) if c["crop_id"] == "coffee_arabica")
        assert rob_s > ara_s + 5.0, f"({lat},{lon}) expected Robusta > Arabica+5: {rob_s} vs {ara_s}"

    # 2. Independent VN Arabica belt (3 sites): coffee_arabica > coffee_robusta clearly
    arabica_sites = [
        (11.835, 108.535, 5.3),  # Cau Dat (Da Lat)
        (21.325, 103.915, 5.5),  # TP. Son La
        (16.625, 106.735, 5.3),  # Khe Sanh (Quang Tri)
    ]
    for lat, lon, ph in arabica_sites:
        res = ev.evaluate(35.0, 21.0, 380.0, ph, latitude=lat, longitude=lon)
        all_adj = ev._apply_physiological_post_filter(
            ev.v2_engine._score_all_crops(lat, lon, ph), ec=380.0, ph=ph, env_context=res["soil_hydraulics"]["env_context"]
        )
        rob_s = next(c["confidence_percent"] for c in all_adj if c["crop_id"] == "coffee_robusta")
        ara_s = next(c["confidence_percent"] for c in all_adj if c["crop_id"] == "coffee_arabica")
        assert ara_s > rob_s + 5.0, f"({lat},{lon}) expected Arabica > Robusta+5: {ara_s} vs {rob_s}"

    # 3. W2 Thap Muoi: rice #1 >= 80%, coconut #1 perennial, zero upland noise crops in Top 3
    w2 = ev.evaluate(84.0, 28.0, 150.0, 5.0, latitude=10.52, longitude=105.84, target_crop_id="rice", growth_stage="vegetative")
    w2_rot = w2["crop_recommendations_by_group"]["short_mid_rotation"]
    w2_per = w2["crop_recommendations_by_group"]["perennial_strategic"]
    assert w2_rot[0]["crop_id"] == "rice" and w2_rot[0]["confidence_percent"] >= 80.0
    assert w2_per[0]["crop_id"] == "coconut"
    assert not ({"cinnamon", "pepper", "cashew", "coffee_robusta", "coffee_arabica"} & {c["crop_id"] for c in w2_per})

    # 4. Da Lat: coffee_arabica #1 perennial
    dl = ev.evaluate(45.0, 20.0, 450.0, 5.3, latitude=11.94, longitude=108.45)
    assert dl["crop_recommendations_by_group"]["perennial_strategic"][0]["crop_id"] == "coffee_arabica"

    # 5. Tan Cuong (Thai Nguyen): tea in Top 3 perennials, no dragon_fruit in Top 3 rotation
    tn = ev.evaluate(35.0, 24.0, 350.0, 4.8, latitude=21.56, longitude=105.76)
    assert "tea" in [c["crop_id"] for c in tn["crop_recommendations_by_group"]["perennial_strategic"]]
    assert "dragon_fruit" not in [c["crop_id"] for c in tn["crop_recommendations_by_group"]["short_mid_rotation"]]


def test_phase2b_saxton_rawls_om_clamp_and_monotonic_pedotransfer():
    """Phase 2B (pedotransfer-v2.0): Verify OM% <= 8% clamp on peat/Delta SOC and monotonic sandy->clay FC/WP."""
    from app.modules.soil_ai.v2_engine import saxton_rawls_2006_fc_wp_scalar

    # Constraint #3: OM% = min(8.0, 0.1724 * soc_gkg) -> SOC >= 46.5 g/kg produces identical SR06 (zero blowup)
    fc_50, wp_50 = saxton_rawls_2006_fc_wp_scalar(15.0, 44.0, 41.0, 50.0)
    fc_120, wp_120 = saxton_rawls_2006_fc_wp_scalar(15.0, 44.0, 41.0, 120.0)
    assert fc_50 == fc_120 and wp_50 == wp_120
    assert 20.0 <= wp_120 < fc_120 <= 60.0

    # Texture normalization: unnormalized (40, 20, 20) == normalized (50, 25, 25)
    assert saxton_rawls_2006_fc_wp_scalar(40.0, 20.0, 20.0, 15.0) == saxton_rawls_2006_fc_wp_scalar(50.0, 25.0, 25.0, 15.0)

    # Monotonic progression across field texture presets: sand < loamy_sand < sandy_loam < loam < alluvial_clay
    ev = SoilAIEvaluator.get_instance()
    fcs, wps = [], []
    for preset in ("sand", "loamy_sand", "sandy_loam", "loam", "alluvial_clay"):
        r = ev.evaluate(25.0, 28.0, 400.0, 6.0, latitude=11.065, longitude=108.415, soil_texture_override=preset)
        fcs.append(r["soil_hydraulics"]["fc_vol_pct"])
        wps.append(r["soil_hydraulics"]["wp_vol_pct"])
    assert fcs == sorted(fcs), f"FC not monotonically increasing from sand to clay: {fcs}"
    assert wps == sorted(wps), f"WP not monotonically increasing from sand to clay: {wps}"
    assert wps[1] < 10.0  # loamy_sand WP < 10%


def test_phase3_structured_kb_and_green_optimal_cases():
    """Phase 3 (Tầng 2 Structured Agronomic KB v2.0): Verify Single Source of Truth KB entries and restored green OPTIMAL cases."""
    analyzer = StageAgronomyAnalyzer.get_instance()
    assert analyzer.version == "stage-agronomy-v2.0"

    # Verify all required Phase 3 KB entries exist in crop_stage_profiles.json
    required_ids = {
        "drought_diagnosis_rescue",
        "waterlogging_diagnosis_drain",
        "ph_acid_upland",
        "ph_acid_sulfate",
        "ph_alkaline",
        "low_ec_rich_soc",
        "low_sqi_poor_soc",
        "npk_lock_acid_solo",
        "npk_lock_saline_solo_upland",
        "npk_lock_saline_solo_paddy",
    }
    missing = required_ids - set(analyzer.interventions.keys())
    assert not missing, f"Missing KB interventions: {missing}"
    assert len(analyzer.advisory_templates) >= 8

    # Deterministic requires/forbidden filtering checks
    assert analyzer.select_intervention("ph_acid_profile", {"soil_acid_type": "upland_acid"})["id"] == "ph_acid_upland"
    assert analyzer.select_intervention("ph_acid_profile", {"soil_acid_type": "acid_sulfate"})["id"] == "ph_acid_sulfate"
    assert analyzer.select_intervention("drought_mulch", {"water_regime": "flooded_paddy"}) is None
    assert analyzer.select_intervention("drought_mulch", {"water_regime": "upland_well_drained"})["id"] == "drought_mulch_upland"
    assert analyzer.select_intervention("low_ec_rich_soc", {"soil_fertility_state": "HIGH_SQI_LOW_EC", "soil_health_code": "KEM"}) is None
    assert analyzer.select_intervention("low_ec_rich_soc", {"soil_fertility_state": "HIGH_SQI_LOW_EC", "soil_health_code": "TOT"})["id"] == "low_ec_rich_soc"
    assert analyzer.select_advisory_template(
        {"risk_level": "MEDIUM", "raw_potential_band": "HIGH", "has_failed_metrics": True, "recommendation_tier": "HIGH_SUITABILITY"}
    )["id"] == "target_crop_advisory_failed_high_suitability"
    assert analyzer.select_advisory_template(
        {"risk_level": "HIGH", "raw_potential_band": "HIGH", "has_failed_metrics": True, "recommendation_tier": "HIGH_SUITABILITY"}
    )["id"] == "target_crop_advisory_acute_high_potential"

    # Restored green OPTIMAL / LOW coverage on T01, T08A, G1A (moisture = 25.5% mid 30-55% AWC at Xuan Loc)
    ev = SoilAIEvaluator.get_instance()
    green_specs = [
        ("T01", 25.5, 27.0, 600.0, 5.8, 180.0, 5.0, 10.0, False),
        ("T08A", 25.5, 27.0, 600.0, 5.8, 40.0, 35.0, 100.0, False),
        ("G1A", 25.5, 27.5, 71.0, 5.58, 25.0, 83.0, 136.0, True),
    ]
    for cid, m, t, ec, ph, n, p, k, is_lab in green_specs:
        res = ev.evaluate(
            moisture=m,
            temperature=t,
            ec=ec,
            ph=ph,
            n=n,
            p=p,
            k=k,
            latitude=10.925,
            longitude=107.385,
            target_crop_id="durian",
            growth_stage="flowering",
            npk_is_lab_verified=is_lab,
            raw_samples=_make_realistic_raw_samples(m, t, ec, ph),
        )
        assert res["risk_level"] == "LOW", f"{cid}: expected LOW, got {res['risk_level']}"
        assert res["stage_soil_analysis"]["stage_status"] == "OPTIMAL", f"{cid}: expected OPTIMAL"
        assert res["stage_soil_analysis"]["stage_score"] == 100.0, f"{cid}: expected 100.0"
        assert res["soil_health"]["health_score"] >= 88.0, f"{cid}: expected hero >= 88"


def test_v6_five_edge_case_fixes():
    """Verify all 5 v6 Real-World edge-case fixes: N08A sensor guard, N06 latex_bark, N07A/B waterlogging+tolerance, N04 root_tuber, N02A/B acidophilic pH smoothing."""
    ev = SoilAIEvaluator.get_instance()

    # Fix 1 (N08A): DRIFT_OR_STUCK_SENSOR (10 identical samples, conf >= 0.85) -> Step 1 KHAN_CAP + risk_level >= HIGH
    stuck_10 = [{"moisture": 28.0, "temperature": 19.5, "ec": 320.0, "ph": 5.5} for _ in range(10)]
    n08a = ev.evaluate(
        moisture=28.0, temperature=19.5, ec=320.0, ph=5.5,
        n=50.0, p=45.0, k=130.0, latitude=11.835, longitude=108.555,
        target_crop_id="coffee_arabica", growth_stage="fruiting",
        season_context={"planting_year": 2020}, npk_is_lab_verified=True,
        raw_samples=stuck_10,
    )
    assert n08a["sensor_guard"]["status"] == "DRIFT_OR_STUCK_SENSOR"
    assert n08a["sensor_guard"]["is_valid_soil"] is False
    assert n08a["risk_level"] in ("HIGH", "CRITICAL")
    assert n08a["action_plan"][0]["step"] == 1
    assert n08a["action_plan"][0]["priority"] == "KHAN_CAP"
    assert "RS485" in n08a["action_plan"][0]["title"]
    assert "DRIFT_OR_STUCK_SENSOR" in n08a["overall_title"]
    assert "KHÔNG tưới" in n08a["action_plan"][0]["detail"]

    # Fix 2 (N06): Rubber (latex_bark) pre_harvest -> zero grain/fruit leakage, mentions DRC / tầng vỏ cạo
    n06 = ev.evaluate(
        moisture=28.0, temperature=27.5, ec=320.0, ph=4.8,
        n=50.0, p=30.0, k=90.0, latitude=11.460, longitude=106.900,
        target_crop_id="rubber", growth_stage="pre_harvest",
        season_context={"planting_year": 2018}, npk_is_lab_verified=True,
        raw_samples=_make_realistic_raw_samples(28.0, 27.5, 320.0, 4.8),
    )
    n06_txt = _collect_all_output_text(n06)
    assert not RE_LATEX_BARK_FORBIDDEN.search(n06_txt), f"N06 leaked forbidden latex_bark wording: {n06_txt}"
    assert "DRC" in n06_txt and "vỏ cạo" in n06_txt.lower()

    # Fix 3 (N07A vs N07B): sandy_loam boundary tolerance at 18.0% -> OPTIMAL; 30.0% (> FC + 8 & PAW >= 180%) -> RISK + drainage + sweet_fruit guidance
    n07a = ev.evaluate(
        moisture=18.0, temperature=30.0, ec=550.0, ph=6.0,
        n=30.0, p=55.0, k=145.0, latitude=10.890, longitude=107.940,
        target_crop_id="dragon_fruit", growth_stage="pre_harvest",
        season_context={"planting_year": 2021}, npk_is_lab_verified=True,
        soil_texture_override="sandy_loam",
        raw_samples=_make_realistic_raw_samples(18.0, 30.0, 550.0, 6.0),
    )
    n07b = ev.evaluate(
        moisture=30.0, temperature=30.0, ec=550.0, ph=6.0,
        n=30.0, p=55.0, k=145.0, latitude=10.890, longitude=107.940,
        target_crop_id="dragon_fruit", growth_stage="pre_harvest",
        season_context={"planting_year": 2021}, npk_is_lab_verified=True,
        soil_texture_override="sandy_loam",
        raw_samples=_make_realistic_raw_samples(30.0, 30.0, 550.0, 6.0),
    )
    n07a_m = next(c for c in n07a["stage_soil_analysis"]["parameter_checks"] if c["key"] == "moisture_paw")
    n07b_m = next(c for c in n07b["stage_soil_analysis"]["parameter_checks"] if c["key"] == "moisture_paw")
    assert n07a_m["status"] == "OPTIMAL"
    assert n07a["stage_soil_analysis"]["stage_score"] == 100.0
    assert n07a["risk_level"] == "LOW"
    assert n07b_m["status"] == "RISK"
    assert n07b["stage_soil_analysis"]["stage_status"] == "RISK"
    assert n07b["risk_level"] == "HIGH"
    assert n07b["stage_soil_analysis"]["stage_score"] < n07a["stage_soil_analysis"]["stage_score"]
    n07b_txt = _collect_all_output_text(n07b)
    assert "thoát nước" in n07b_txt.lower() and ("độ ngọt" in n07b_txt.lower() or "nứt trái" in n07b_txt.lower())

    # Fix 4 (N04): Potato (root_tuber) fruiting npk_balance.target_text mentions củ, NOT trái/hạt
    n04 = ev.evaluate(
        moisture=28.0, temperature=31.0, ec=550.0, ph=6.2,
        n=55.0, p=45.0, k=150.0, latitude=21.050, longitude=106.250,
        target_crop_id="potato", growth_stage="fruiting",
        season_context={"planting_year": 2026}, npk_is_lab_verified=True,
        raw_samples=_make_realistic_raw_samples(28.0, 31.0, 550.0, 6.2),
    )
    n04_npk = next(c for c in n04["stage_soil_analysis"]["parameter_checks"] if c["key"] == "npk_balance")
    assert "củ" in n04_npk["target_text"].lower()
    assert "trái/hạt" not in n04_npk["target_text"].lower()

    # Fix 5 (N02A & N02B): Acidophilic pineapple at pH 4.3 (0.2 below ph_min=4.5 -> 60% pH SHAP recovery)
    n02a = ev.evaluate(
        moisture=30.0, temperature=29.0, ec=650.0, ph=4.3,
        n=40.0, p=30.0, k=115.0, latitude=9.780, longitude=105.470,
        target_crop_id="pineapple", growth_stage="vegetative",
        season_context={"planting_year": 2026}, npk_is_lab_verified=True,
        raw_samples=_make_realistic_raw_samples(30.0, 29.0, 650.0, 4.3),
    )
    assert n02a["stage_soil_analysis"]["npk_locked"] is False
    assert n02a["soil_health"]["base_health_score"] > n02a["soil_hydraulics"]["sqi_score"] + 10.0
    assert n02a["soil_health"]["health_score"] >= 65.0  # Smooth buffer avoids 25-pt cliff drop to 52.9


def test_v6_hw_refinement_p1_p2_and_offline_hardware_bench():
    """Verify P1-1..P1-4 & P2-1..P2-3 on offline hardware benchmark (HW01, HW02) + 12 VN subregions (0 API calls)."""
    import json
    from pathlib import Path

    bench_path = Path(__file__).resolve().parents[2] / "docs" / "test_cases" / "soil_ai_hardware_bench.json"
    bench = json.loads(bench_path.read_text(encoding="utf-8"))
    cases_by_id = {c["id"]: c for c in bench["test_cases"]}
    assert "HW01" in cases_by_id and "HW02" in cases_by_id

    ev = SoilAIEvaluator.get_instance()

    def _run_hw(cid: str) -> dict:
        inp = cases_by_id[cid]["inputs"]
        raw = [
            {
                "moisture": s["moisture"],
                "temperature": s["temperature"],
                "ec_us": s["ec"],
                "ph_raw": s["ph"],
            }
            for s in inp["raw_samples"]
        ]
        return ev.evaluate(
            moisture=float(inp["moisture"]),
            temperature=float(inp["temp"]),
            ec=float(inp["ec"]),
            ph=float(inp["ph"]),
            n=float(inp["n"]),
            p=float(inp["p"]),
            k=float(inp["k"]),
            latitude=float(inp["lat"]),
            longitude=float(inp["lon"]),
            raw_samples=raw,
            target_crop_id=inp["crop"],
            growth_stage=inp["stage"],
            npk_is_lab_verified=bool(inp["is_lab_npk"]),
        )

    # HW01: Dry Di An (21.4% < WP 23.3%, EC=87, Temp=30.6C, Durian seedling)
    hw01 = _run_hw("HW01")
    assert hw01["sensor_guard"]["status"] == "VALID_SOIL"
    assert hw01["sensor_guard"]["window_size"] == 10
    # P1-2(a): EC < 200 under WP -> WARNING (0 penalty), measurement_warnings, action plan recheck EC
    hw01_ec = next(c for c in hw01["stage_soil_analysis"]["parameter_checks"] if c["key"] == "ec")
    assert hw01_ec["status"] == "WARNING"
    assert "tụt ảo" in hw01_ec["note_vi"].lower()
    assert any("tụt ảo" in w.lower() for w in hw01["soil_profile"]["measurement_warnings"])
    hw01_plan_txt = "\n".join(f"{a['title']} {a['detail']}" for a in hw01["action_plan"])
    assert "đo lại ec" in hw01_plan_txt.lower()
    # P2-3: Seedling root temp 30.6 > max(28, 32-2=30) -> WARNING (-4 pts, not RISK)
    hw01_temp = next(c for c in hw01["stage_soil_analysis"]["parameter_checks"] if c["key"] == "temperature")
    assert hw01_temp["status"] == "WARNING"
    assert hw01["stage_soil_analysis"]["stage_score"] == 64.0  # 100 - 32 (drought) - 0 (EC dry) - 4 (seedling temp)
    # P1-3: soil_health.code unchanged, label_vi synced with drought + npk_locked
    assert hw01["soil_health"]["code"] == "TRUNG_BINH"
    assert "cần bổ sung cân đối" not in hw01["soil_health"]["label_vi"].lower()
    assert "tạm khóa" in hw01["soil_health"]["label_vi"].lower()
    # P1-4: cinnamon drops out of Top 3 perennials at Di An (elev=18m)
    hw01_per = [c["crop_id"] for c in hw01["crop_recommendations_by_group"]["perennial_strategic"]]
    assert "cinnamon" not in hw01_per
    # P2-1: additive measurement_metadata & confidence_advisory_vi
    assert hw01["measurement_metadata"]["sensor_in_situ"]["ec_scale"] == "in_situ_bulk_ec_conservative_proxy"
    assert hw01["measurement_metadata"]["sensor_in_situ"]["dry_soil_ec_artifact_risk"] is True
    assert hw01["measurement_metadata"]["map_priors"]["texture_source"] == "soilgrids_0p05"
    assert hw01["measurement_metadata"]["lab_verified"]["npk_is_lab_verified"] is False
    assert hw01["confidence_advisory_vi"]
    # P2-2: Di An subregion common_match, profile_code preserved
    assert hw01["soil_profile"]["profile_code"] == "DAT_CHUA_NHE"
    assert "đất xám bạc màu" in hw01["soil_profile"]["common_match"].lower()

    # HW02: Wet + Fert Di An (38.7% > FC 33.7%, EC=853, K==EC=853, Durian seedling)
    hw02 = _run_hw("HW02")
    assert hw02["sensor_guard"]["status"] == "VALID_SOIL"
    assert hw02["risk_level"] == "MEDIUM"
    # P1-1: No contradiction between Step 1 (drain/reduce watering) and Step 2 (wait dry below FC before flushing)
    hw02_plan_txt = "\n".join(f"{a['title']} {a['detail']}" for a in hw02["action_plan"])
    assert "khơi rãnh thoát nước" in hw02_plan_txt.lower()
    assert "tưới xả loãng muối" not in hw02_plan_txt.lower()
    assert "tăng lượng nước ngọt rửa muối" not in hw02_plan_txt.lower()
    assert "chờ đất ráo dưới fc" in hw02_plan_txt.lower()
    assert "k2so4" in hw02_plan_txt.lower()
    assert hw02["measurement_metadata"]["sensor_in_situ"]["dry_soil_ec_artifact_risk"] is False

    # P1-2(b): Wet seedling with EC < 200 -> WARNING (-8 pts), while G1A flowering stays 100 / OPTIMAL / LOW
    wet_seed_low_ec = ev.evaluate(
        moisture=31.0, temperature=27.0, ec=87.0, ph=5.8,
        n=0.0, p=0.0, k=0.0, latitude=10.88, longitude=106.751,
        target_crop_id="durian", growth_stage="seedling", npk_is_lab_verified=False,
        raw_samples=_make_realistic_raw_samples(31.0, 27.0, 87.0, 5.8),
    )
    ws_ec = next(c for c in wet_seed_low_ec["stage_soil_analysis"]["parameter_checks"] if c["key"] == "ec")
    assert ws_ec["status"] == "WARNING"
    assert wet_seed_low_ec["stage_soil_analysis"]["stage_score"] == 92.0

    # P2-2: Verify all 12 benchmark VN subregions resolve cleanly without bounding-box collision
    expected_subregions = [
        ("Di An", 10.88, 106.751, 5.6, 87, "đất xám bạc màu"),
        ("Xuan Loc", 10.925, 107.385, 5.8, 600, "đông nam bộ"),
        ("Can Tho", 10.04, 105.78, 6.2, 500, "phù sa ngọt đồng bằng sông cửu long"),
        ("Cau Duc", 9.78, 105.47, 4.3, 650, "đất phèn"),
        ("Ba Tri", 10.04, 106.59, 6.4, 2800, "nhiễm mặn đồng bằng sông cửu long"),
        ("Hoa Thang", 11.065, 108.415, 6.0, 420, "nam trung bộ"),
        ("Ham Thuan Nam", 10.89, 107.94, 6.0, 550, "nam trung bộ"),
        ("Cau Dat", 11.835, 108.555, 5.5, 320, "lâm viên"),
        ("Chu Se", 13.69, 108.08, 5.6, 480, "tây nguyên"),
        ("Dong Phu", 11.46, 106.90, 4.8, 320, "đất đỏ bazan / feralit đông nam bộ"),
        ("Hai Duong", 21.05, 106.25, 6.2, 550, "đồng bằng sông hồng"),
        ("Tan Cuong", 21.56, 105.76, 4.8, 350, "trung du bắc bộ"),
    ]
    for name, la, lo, ph_v, ec_v, substr in expected_subregions:
        r = ev.evaluate(30.0, 26.0, ec_v, ph_v, latitude=la, longitude=lo)
        cm = r["soil_profile"]["common_match"].lower()
        assert substr in cm, f"{name}: expected '{substr}' in common_match='{cm}'"
