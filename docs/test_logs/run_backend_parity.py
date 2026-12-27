"""
Parity Audit v2 Runner: Backend Python vs Standalone HTML Sandbox (14 cases: T01 -> T11 incl. T10B).
Run with global Python (no .venv):
    python docs/test_logs/run_backend_parity.py
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.modules.soil_ai.evaluator import SoilAIEvaluator
from app.modules.soil_ai.router import RawSampleItem, SoilEvaluationRequest
from app.modules.soil_ai.stage_agronomy import normalize_growth_stage

DEFAULT_RAW_PATH = REPO_ROOT / "docs" / "test_logs" / "ai_audit_raw_v2.json"
TOL = 0.02


def make_batch_samples_like_sandbox(mode: str, m: float, t: float, ec: float, ph: float) -> List[Dict[str, float]]:
    """Replicate Sandbox JS makeBatchSamples() 1:1 so Model 2A receives identical 10-sample windows."""
    if mode == "single_1":
        return [{"moisture": m, "temperature": t, "ec": ec, "ph": ph}]
    if mode == "stuck_10":
        return [{"moisture": m, "temperature": t, "ec": ec, "ph": ph} for _ in range(10)]
    if mode == "water_10":
        return [
            {
                "moisture": 100.0,
                "temperature": round(t + (i % 3) * 0.1, 2),
                "ec": round(180.0 + (i % 4) * 2.0, 1),
                "ph": round(7.1 + (i % 2) * 0.02, 2),
            }
            for i in range(10)
        ]
    if mode == "air_10":
        return [
            {
                "moisture": round(0.2 + (i % 2) * 0.1, 2),
                "temperature": round(29.5 + (i % 3) * 0.1, 2),
                "ec": 0.0,
                "ph": 7.0,
            }
            for i in range(10)
        ]
    mo = [-0.6, -0.3, 0.0, 0.4, 0.2, -0.2, 0.5, 0.1, -0.4, 0.3]
    to = [-0.2, -0.1, 0.0, 0.1, 0.2, 0.0, -0.1, 0.1, 0.2, -0.2]
    eo = [-12.0, -5.0, 4.0, 10.0, -8.0, 6.0, 14.0, -4.0, 2.0, -7.0]
    po = [-0.04, 0.02, 0.0, -0.02, 0.05, 0.01, -0.03, 0.03, -0.01, 0.02]
    return [
        {
            "moisture": round(m + mo[i], 2),
            "temperature": round(t + to[i], 2),
            "ec": max(0.0, round(ec + eo[i], 1)),
            "ph": round(ph + po[i], 3),
        }
        for i in range(10)
    ]


def num_close(a: Any, b: Any, tol: float = TOL) -> Tuple[bool, Optional[float]]:
    if a is None or b is None:
        return (a == b, None)
    diff = round(float(a) - float(b), 6)
    return (abs(diff) <= tol, diff)


def compare_case(tc_entry: Dict[str, Any], py_res: Dict[str, Any]) -> Dict[str, Any]:
    tc_id = tc_entry["id"]
    js_hw = bool(tc_entry["is_hardware_error_dom"])
    py_hw = bool(py_res.get("is_hardware_error", False))
    js_res = tc_entry.get("raw_json")

    core_diffs: List[Dict[str, Any]] = []
    logic_diffs: List[Dict[str, Any]] = []
    text_only_diffs: List[Dict[str, Any]] = []

    if js_hw != py_hw:
        logic_diffs.append({"field": "is_hardware_error", "py": py_hw, "js": js_hw})
        return {"id": tc_id, "is_hw_case": True, "core_diffs": core_diffs, "logic_diffs": logic_diffs, "text_only_diffs": text_only_diffs}

    if py_hw:
        if js_res is None:
            logic_diffs.append({"field": "raw_json", "py": "present", "js": None})
        else:
            if py_res.get("fault_reasons") != js_res.get("fault_reasons"):
                logic_diffs.append({"field": "hardware_error.fault_reasons", "py": py_res.get("fault_reasons"), "js": js_res.get("fault_reasons")})
            if py_res.get("message") != js_res.get("message"):
                text_only_diffs.append({"field": "hardware_error.message", "py": py_res.get("message"), "js": js_res.get("message")})
        return {
            "id": tc_id,
            "is_hw_case": True,
            "py_hw_reasons": py_res.get("fault_reasons"),
            "js_hw_reasons": (js_res or {}).get("fault_reasons"),
            "core_diffs": core_diffs,
            "logic_diffs": logic_diffs,
            "text_only_diffs": text_only_diffs,
        }

    assert js_res is not None, f"{tc_id}: missing raw_json"

    # === LAYER A: CORE MODEL & DATA (±0.02) ===
    py_h = py_res["soil_hydraulics"]
    js_h = js_res["soil_hydraulics"]

    py_env = py_h.get("env_context", {})
    js_env = js_h.get("env_context", {})
    for f in ("grid_lat", "grid_lon"):
        ok, diff = num_close(py_env.get(f), js_env.get(f), tol=TOL)
        if not ok:
            core_diffs.append({"field": f"env_context.{f}", "py": py_env.get(f), "js": js_env.get(f), "diff": diff})
    for f in ("texture_source", "soil_texture_override"):
        if py_env.get(f) != js_env.get(f):
            core_diffs.append({"field": f"env_context.{f}", "py": py_env.get(f), "js": js_env.get(f)})
    if py_h.get("usda_texture") != js_h.get("usda_texture"):
        core_diffs.append({"field": "soil_hydraulics.usda_texture", "py": py_h.get("usda_texture"), "js": js_h.get("usda_texture")})

    for f in ("fc_vol_pct", "wp_vol_pct", "awc_vol_pct"):
        ok, diff = num_close(py_h.get(f), js_h.get(f), tol=TOL)
        if not ok:
            core_diffs.append({"field": f"soil_hydraulics.{f}", "py": py_h.get(f), "js": js_h.get(f), "diff": diff})

    py_sg = py_res["sensor_guard"]
    js_sg = js_res["sensor_guard"]
    if py_sg.get("status") != js_sg.get("status"):
        core_diffs.append({"field": "sensor_guard.status", "py": py_sg.get("status"), "js": js_sg.get("status")})
    ok, diff = num_close(py_sg.get("confidence"), js_sg.get("confidence"), tol=TOL)
    if not ok:
        core_diffs.append({"field": "sensor_guard.confidence", "py": py_sg.get("confidence"), "js": js_sg.get("confidence"), "diff": diff})

    for f in ("sqi_score", "sqi_field_pred"):
        ok, diff = num_close(py_h.get(f), js_h.get(f), tol=TOL)
        if not ok:
            core_diffs.append({"field": f"soil_hydraulics.{f}", "py": py_h.get(f), "js": js_h.get(f), "diff": diff})

    py_shap = {x["feature"]: x["shap_value"] for x in py_h.get("shap_attributions", [])}
    js_shap = {x["feature"]: x["shap_value"] for x in js_h.get("shap_attributions", [])}
    max_shap_abs_diff = 0.0
    for feat in sorted(set(py_shap.keys()) | set(js_shap.keys())):
        ok, diff = num_close(py_shap.get(feat), js_shap.get(feat), tol=TOL)
        if diff is not None:
            max_shap_abs_diff = max(max_shap_abs_diff, abs(diff))
        if not ok:
            core_diffs.append({"field": f"shap_attributions.{feat}", "py": py_shap.get(feat), "js": js_shap.get(feat), "diff": diff})

    py_tc = py_res.get("target_crop_evaluation") or {}
    js_tc = js_res.get("target_crop_evaluation") or {}
    for sf in ("suitability_score", "ecological_raw_score"):
        ok, diff = num_close(py_tc.get(sf), js_tc.get(sf), tol=TOL)
        if not ok:
            core_diffs.append({"field": f"target_crop_evaluation.{sf}", "py": py_tc.get(sf), "js": js_tc.get(sf), "diff": diff})
    if py_tc.get("recommendation_tier") != js_tc.get("recommendation_tier"):
        core_diffs.append({"field": "target_crop_evaluation.recommendation_tier", "py": py_tc.get("recommendation_tier"), "js": js_tc.get("recommendation_tier")})
    if py_tc.get("advisory_vi") != js_tc.get("advisory_vi"):
        text_only_diffs.append({"field": "target_crop_evaluation.advisory_vi", "py": py_tc.get("advisory_vi"), "js": js_tc.get("advisory_vi")})

    for grp_key in ("perennial_strategic", "short_mid_rotation"):
        py_g = (py_res.get("crop_recommendations_by_group") or {}).get(grp_key, [])
        js_g = (js_res.get("crop_recommendations_by_group") or {}).get(grp_key, [])
        if [c["crop_id"] for c in py_g] != [c["crop_id"] for c in js_g]:
            core_diffs.append({
                "field": f"crop_recommendations_by_group.{grp_key}.crop_ids",
                "py": [(c["crop_id"], c["confidence_percent"]) for c in py_g],
                "js": [(c["crop_id"], c["confidence_percent"]) for c in js_g],
            })
        else:
            for idx, (pc, jc) in enumerate(zip(py_g, js_g)):
                ok, diff = num_close(pc.get("suitability_score"), jc.get("suitability_score"), tol=TOL)
                if not ok:
                    core_diffs.append({
                        "field": f"crop_recommendations_by_group.{grp_key}[{idx}].suitability_score({pc['crop_id']})",
                        "py": pc.get("suitability_score"),
                        "js": jc.get("suitability_score"),
                        "diff": diff,
                    })

    # === LAYER B: INTEGRATION & AGRONOMY RULES (100% EXACT) ===
    py_stf = [f["feature"] for f in py_res.get("shap_top_factors", [])]
    js_stf = [f["feature"] for f in js_res.get("shap_top_factors", [])]
    if py_stf != js_stf:
        logic_diffs.append({"field": "shap_top_factors.features", "py": py_stf, "js": js_stf})
    if ("shap_attributions" in py_h) != ("shap_attributions" in js_h):
        logic_diffs.append({"field": "soil_hydraulics.has_shap_attributions_key", "py": "shap_attributions" in py_h, "js": "shap_attributions" in js_h})

    for sf in ("health_score", "code", "label_vi"):
        if py_res["soil_health"].get(sf) != js_res["soil_health"].get(sf):
            logic_diffs.append({"field": f"soil_health.{sf}", "py": py_res["soil_health"].get(sf), "js": js_res["soil_health"].get(sf)})
    for f in ("risk_level", "overall_title"):
        if py_res.get(f) != js_res.get(f):
            logic_diffs.append({"field": f, "py": py_res.get(f), "js": js_res.get(f)})

    if py_res.get("diagnostic_facts") != js_res.get("diagnostic_facts"):
        logic_diffs.append({"field": "diagnostic_facts", "py": py_res.get("diagnostic_facts"), "js": js_res.get("diagnostic_facts")})
    if py_res.get("measurement_metadata") != js_res.get("measurement_metadata"):
        logic_diffs.append({"field": "measurement_metadata", "py": py_res.get("measurement_metadata"), "js": js_res.get("measurement_metadata")})
    if py_res.get("confidence_advisory_vi") != js_res.get("confidence_advisory_vi"):
        text_only_diffs.append({"field": "confidence_advisory_vi", "py": py_res.get("confidence_advisory_vi"), "js": js_res.get("confidence_advisory_vi")})

    py_prof = py_res.get("soil_profile") or {}
    js_prof = js_res.get("soil_profile") or {}
    for pf in ("profile_code", "profile_name", "common_match", "tags", "measurement_warnings"):
        if py_prof.get(pf) != js_prof.get(pf):
            logic_diffs.append({"field": f"soil_profile.{pf}", "py": py_prof.get(pf), "js": js_prof.get(pf)})

    py_st = py_res.get("stage_soil_analysis")
    js_st = js_res.get("stage_soil_analysis")
    if (py_st is None) != (js_st is None):
        logic_diffs.append({"field": "stage_soil_analysis", "py": bool(py_st), "js": bool(js_st)})
    elif py_st is not None:
        for f in ("stage_score", "stage_status", "planting_year", "plant_age_years", "failed_metrics", "diagnostic_facts"):
            if py_st.get(f) != js_st.get(f):
                logic_diffs.append({"field": f"stage_soil_analysis.{f}", "py": py_st.get(f), "js": js_st.get(f)})
        py_sug = (py_st.get("stage_suggestion") or {}).get("suggested_stage")
        js_sug = (js_st.get("stage_suggestion") or {}).get("suggested_stage")
        if py_sug != js_sug:
            logic_diffs.append({"field": "stage_soil_analysis.stage_suggestion.suggested_stage", "py": py_sug, "js": js_sug})
        py_chks = {c["key"]: c for c in py_st.get("parameter_checks", [])}
        js_chks = {c["key"]: c for c in js_st.get("parameter_checks", [])}
        for k in py_chks:
            if k not in js_chks:
                logic_diffs.append({"field": f"stage_soil_analysis.parameter_checks[{k}]", "py": "present", "js": "missing"})
                continue
            for cf in ("status", "status_vi", "current_text", "target_text"):
                if py_chks[k].get(cf) != js_chks[k].get(cf):
                    logic_diffs.append({"field": f"stage_soil_analysis.parameter_checks[{k}].{cf}", "py": py_chks[k].get(cf), "js": js_chks[k].get(cf)})
            if py_chks[k].get("note_vi") != js_chks[k].get("note_vi"):
                text_only_diffs.append({"field": f"stage_soil_analysis.parameter_checks[{k}].note_vi", "py": py_chks[k].get("note_vi"), "js": js_chks[k].get("note_vi")})

    py_ap = py_res.get("action_plan", [])
    js_ap = js_res.get("action_plan", [])
    if len(py_ap) != len(js_ap):
        logic_diffs.append({
            "field": "action_plan.length",
            "py": [(a["step"], a["priority"], a["title"]) for a in py_ap],
            "js": [(a["step"], a["priority"], a["title"]) for a in js_ap],
        })
    else:
        for idx in range(len(py_ap)):
            for af in ("priority", "priority_vi", "title"):
                if py_ap[idx].get(af) != js_ap[idx].get(af):
                    logic_diffs.append({"field": f"action_plan[{idx}].{af}", "py": py_ap[idx].get(af), "js": js_ap[idx].get(af)})
            if py_ap[idx].get("detail") != js_ap[idx].get("detail"):
                text_only_diffs.append({"field": f"action_plan[{idx}].detail", "py": py_ap[idx].get("detail"), "js": js_ap[idx].get("detail")})

    py_pil = {p["key"]: p for p in py_res.get("pillars", [])}
    js_pil = {p["key"]: p for p in js_res.get("pillars", [])}
    for k in py_pil:
        if k in js_pil:
            for pf in ("status", "value_text"):
                if py_pil[k].get(pf) != js_pil[k].get(pf):
                    logic_diffs.append({"field": f"pillars[{k}].{pf}", "py": py_pil[k].get(pf), "js": js_pil[k].get(pf)})
            if py_pil[k].get("short_note") != js_pil[k].get("short_note"):
                text_only_diffs.append({"field": f"pillars[{k}].short_note", "py": py_pil[k].get("short_note"), "js": js_pil[k].get("short_note")})

    return {
        "id": tc_id,
        "is_hw_case": False,
        "max_shap_abs_diff": round(max_shap_abs_diff, 6),
        "core_diffs": core_diffs,
        "logic_diffs": logic_diffs,
        "text_only_diffs": text_only_diffs,
        "py_summary": {
            "env": py_env,
            "usda_texture": py_h.get("usda_texture"),
            "fc": py_h.get("fc_vol_pct"),
            "wp": py_h.get("wp_vol_pct"),
            "awc": py_h.get("awc_vol_pct"),
            "sqi": py_h.get("sqi_score"),
            "sqi_field": py_h.get("sqi_field_pred"),
            "sg_status": py_sg.get("status"),
            "sg_conf": py_sg.get("confidence"),
            "health_score": py_res["soil_health"]["health_score"],
            "risk_level": py_res.get("risk_level"),
            "overall_title": py_res.get("overall_title"),
            "stage_score": py_st.get("stage_score") if py_st else None,
            "stage_status": py_st.get("stage_status") if py_st else None,
            "planting_year": py_st.get("planting_year") if py_st else None,
            "plant_age_years": py_st.get("plant_age_years") if py_st else None,
            "stage_suggestion": (py_st.get("stage_suggestion") or {}).get("suggested_stage") if py_st else None,
            "target_crop_s": py_tc.get("suitability_score"),
            "target_crop_raw": py_tc.get("ecological_raw_score"),
            "top3_per": [(c["crop_id"], c["crop_vi"], c["confidence_percent"]) for c in (py_res.get("crop_recommendations_by_group") or {}).get("perennial_strategic", [])],
            "top3_rot": [(c["crop_id"], c["crop_vi"], c["confidence_percent"]) for c in (py_res.get("crop_recommendations_by_group") or {}).get("short_mid_rotation", [])],
            "action_plan": [(a["step"], a["priority"], a["title"]) for a in py_ap],
        },
        "js_summary": {
            "env": js_env,
            "usda_texture": js_h.get("usda_texture"),
            "fc": js_h.get("fc_vol_pct"),
            "wp": js_h.get("wp_vol_pct"),
            "awc": js_h.get("awc_vol_pct"),
            "sqi": js_h.get("sqi_score"),
            "sqi_field": js_h.get("sqi_field_pred"),
            "sg_status": js_sg.get("status"),
            "sg_conf": js_sg.get("confidence"),
            "health_score": js_res["soil_health"]["health_score"],
            "risk_level": js_res.get("risk_level"),
            "overall_title": js_res.get("overall_title"),
            "stage_score": js_st.get("stage_score") if js_st else None,
            "stage_status": js_st.get("stage_status") if js_st else None,
            "planting_year": js_st.get("planting_year") if js_st else None,
            "plant_age_years": js_st.get("plant_age_years") if js_st else None,
            "stage_suggestion": (js_st.get("stage_suggestion") or {}).get("suggested_stage") if js_st else None,
            "target_crop_s": js_tc.get("suitability_score"),
            "target_crop_raw": js_tc.get("ecological_raw_score"),
            "top3_per": [(c["crop_id"], c["crop_vi"], c["confidence_percent"]) for c in (js_res.get("crop_recommendations_by_group") or {}).get("perennial_strategic", [])],
            "top3_rot": [(c["crop_id"], c["crop_vi"], c["confidence_percent"]) for c in (js_res.get("crop_recommendations_by_group") or {}).get("short_mid_rotation", [])],
            "action_plan": [(a["step"], a["priority"], a["title"]) for a in js_ap],
        },
    }


def main() -> None:
    raw_path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_RAW_PATH
    audit_raw = json.loads(raw_path.read_text(encoding="utf-8"))
    evaluator = SoilAIEvaluator.get_instance()

    report_rows: List[Dict[str, Any]] = []
    print(f"Loaded {len(audit_raw['test_cases'])} cases from {raw_path}")
    print("=" * 104)

    for tc in audit_raw["test_cases"]:
        tc_id = tc["id"]
        inp = tc["inputs_applied_dom"]

        moisture = float(inp["moisture"])
        temperature = float(inp["temp"])
        ec = float(inp["ec"])
        ph = float(inp["ph"])
        n = float(inp["n"])
        p = float(inp["p"])
        k = float(inp["k"])
        is_lab = bool(inp["is_lab_npk"])
        lat = float(inp["lat"]) if str(inp["lat"]).strip() != "" else None
        lon = float(inp["lon"]) if str(inp["lon"]).strip() != "" else None
        crop_id = inp["crop"]["value"] or None
        stage_raw = inp["stage"]["value"] or None
        py_raw = str(inp.get("planting_year", "")).strip()
        planting_year = int(py_raw) if py_raw != "" else None
        days_raw = str(inp.get("days", "")).strip()
        days = int(days_raw) if days_raw != "" else None
        sg_mode = inp["sg_mode"]["value"]
        tex_raw = inp.get("soil_texture_override")
        if isinstance(tex_raw, dict):
            soil_texture_override = str(tex_raw.get("value") or "").strip() or None
        else:
            soil_texture_override = str(tex_raw or "").strip() or None

        custom_raw = inp.get("raw_samples")
        if sg_mode == "custom_raw" and isinstance(custom_raw, list) and custom_raw:
            samples = [
                {
                    "moisture": float(s["moisture"]),
                    "temperature": float(s["temperature"]),
                    "ec": float(s.get("ec", s.get("ec_us", 0.0))),
                    "ph": float(s.get("ph", s.get("ph_raw", 7.0))),
                }
                for s in custom_raw
            ]
        else:
            samples = make_batch_samples_like_sandbox(sg_mode, moisture, temperature, ec, ph)

        pydantic_error = None
        try:
            req = SoilEvaluationRequest(
                moisture=moisture,
                temperature=temperature,
                ec=ec,
                ph=ph,
                nitrogen=n,
                phosphorus=p,
                potassium=k,
                npk_is_lab_verified=is_lab,
                latitude=lat,
                longitude=lon,
                raw_samples=[RawSampleItem(**s) for s in samples],
                target_crop_id=crop_id,
                growth_stage=stage_raw,
                planting_year=planting_year,
                days_since_planting=days,
                soil_texture_override=soil_texture_override,
            )
            raw_samples_dicts = [
                {"moisture": s.moisture, "temperature": s.temperature, "ec_us": s.ec, "ph_raw": s.ph}
                for s in (req.raw_samples or [])
            ]
            norm_stage = normalize_growth_stage(req.growth_stage) if req.growth_stage else None
            season_ctx_d: Dict[str, Any] = {}
            if req.planting_year is not None:
                season_ctx_d["planting_year"] = req.planting_year
            if req.days_since_planting is not None:
                season_ctx_d["days_since_planting"] = req.days_since_planting
            season_ctx = season_ctx_d or None
        except Exception as exc:
            pydantic_error = f"{type(exc).__name__}: {exc}"
            raw_samples_dicts = [{"moisture": s["moisture"], "temperature": s["temperature"], "ec_us": s["ec"], "ph_raw": s["ph"]} for s in samples]
            norm_stage = normalize_growth_stage(stage_raw) if stage_raw else None
            season_ctx = {"planting_year": planting_year} if planting_year is not None else None

        t0 = time.perf_counter()
        py_res = evaluator.evaluate(
            moisture=moisture,
            temperature=temperature,
            ec=ec,
            ph=ph,
            n=n,
            p=p,
            k=k,
            latitude=lat,
            longitude=lon,
            raw_samples=raw_samples_dicts,
            target_crop_id=crop_id,
            growth_stage=norm_stage,
            season_context=season_ctx,
            npk_is_lab_verified=is_lab,
            soil_texture_override=soil_texture_override,
        )
        py_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        cmp_res = compare_case(tc, py_res)
        cmp_res["py_inference_ms"] = py_ms
        cmp_res["js_inference_ms"] = tc.get("inference_ms")
        cmp_res["pydantic_validation_error"] = pydantic_error
        cmp_res["audit_status_from_sandbox"] = tc["audit"]["status"]
        report_rows.append(cmp_res)

        c_cnt = len(cmp_res["core_diffs"])
        l_cnt = len(cmp_res["logic_diffs"])
        t_cnt = len(cmp_res["text_only_diffs"])
        max_sd = cmp_res.get("max_shap_abs_diff", 0.0)
        tag = "EXACT_100%" if (c_cnt == 0 and l_cnt == 0 and t_cnt == 0 and not pydantic_error) else f"DIFF(c={c_cnt},l={l_cnt},t={t_cnt})"
        print(
            f"[{tc_id:4s}] {tag:18s} | max_shap={max_sd:.6f} | py={py_ms:5.2f}ms js={tc.get('inference_ms')}ms | pydantic_err={pydantic_error}"
        )
        for d in cmp_res["core_diffs"]:
            print(f"   CORE_DIFF  {d['field']}: PY={d['py']} vs JS={d['js']}" + (f" (diff={d['diff']})" if "diff" in d else ""))
        for d in cmp_res["logic_diffs"]:
            print(f"   LOGIC_DIFF {d['field']}: PY={d['py']} vs JS={d['js']}")
        for d in cmp_res["text_only_diffs"]:
            print(f"   TEXT_DIFF  {d['field']}: PY={d['py']!r} vs JS={d['js']!r}")

    scratch_out = Path(r"C:\Users\an013\.gemini\antigravity\brain\2a75eab9-5c65-4fdb-b6d7-b9f6ff02f185\scratch") / f"parity_details_{raw_path.stem}.json"
    if scratch_out.parent.exists():
        scratch_out.write_text(json.dumps(report_rows, ensure_ascii=False, indent=2), encoding="utf-8")

    print("=" * 104)
    total = len(report_rows)
    exact_core_logic = sum(1 for r in report_rows if not r["core_diffs"] and not r["logic_diffs"] and not r["pydantic_validation_error"])
    exact_all = sum(1 for r in report_rows if not r["core_diffs"] and not r["logic_diffs"] and not r["text_only_diffs"] and not r["pydantic_validation_error"])
    print(f"PARITY SUMMARY ({raw_path.name}): {exact_core_logic}/{total} exact Core+Logic | {exact_all}/{total} exact Core+Logic+Text (0 PARITY_DRIFT target)")


if __name__ == "__main__":
    main()
