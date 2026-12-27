"""
Build a 100% self-contained, single-file static HTML Soil AI Sandbox (`tools/soil_ai_sandbox.html`).

Embeds the EXACT production models & data (zero backend API, zero Python, zero internet):
- Layer 0: RS485 Hardware Safety Gate
- Model 2A: Sensor Guard v1.1 (XGBoost 4-class, 1,196 trees)
- Model 2B: Pedotransfer FC/WP + PCA/Quantile SQI + Field SQI + Exact TreeSHAP
- Model 1: Crop SDM v1.2 (all 29 XGBoost binary:logistic models, 3,934 trees)
- Offline VN/SEA EnvGrid (45,857 0.05° WorldClim + SoilGrids cells)
- Layer 3: Crop-Stage Agronomy Engine (29 crops × 7 canonical growth stages)

Usage:
    python tools/build_soil_ai_sandbox.py
"""

from __future__ import annotations

import ast
import base64
import gzip
import json
import math
import pathlib
import struct
import zipfile
from typing import Any, Dict, List, Tuple

import numpy as np
import xgboost as xgb

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
V2_DIR = REPO_ROOT / "backend" / "app" / "modules" / "soil_ai" / "artifacts" / "v2"
STAGE_PROFILES_PATH = REPO_ROOT / "backend" / "app" / "modules" / "soil_ai" / "crop_stage_profiles.json"
GEMINI_CLIENT_PATH = REPO_ROOT / "backend" / "app" / "modules" / "soil_ai" / "gemini_client.py"
OUT_HTML_PATH = REPO_ROOT / "tools" / "soil_ai_sandbox.html"


def _load_gemini_ssot_constants() -> Dict[str, Any]:
    """Đọc thẳng 3 hằng số SSOT từ gemini_client.py bằng AST (không cần DATABASE_URL)."""
    tree = ast.parse(GEMINI_CLIENT_PATH.read_text(encoding="utf-8"))
    wanted = {"SYSTEM_INSTRUCTION_VI", "GEMINI_RESPONSE_SCHEMA", "RS485_NPK_DISCLAIMER_VI"}
    found: Dict[str, Any] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in wanted:
                    found[target.id] = ast.literal_eval(node.value)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id in wanted:
            if node.value is not None:
                found[node.target.id] = ast.literal_eval(node.value)
    return {
        "system_instruction_vi": found["SYSTEM_INSTRUCTION_VI"],
        "response_schema": found["GEMINI_RESPONSE_SCHEMA"],
        "rs485_npk_disclaimer_vi": found["RS485_NPK_DISCLAIMER_VI"],
    }


def _pad4(buf: bytearray) -> None:
    rem = len(buf) % 4
    if rem:
        buf.extend(b"\x00" * (4 - rem))


def _pack_booster(
    booster: xgb.Booster,
    name: str,
    bin_buf: bytearray,
    include_cover: bool = False,
) -> Dict[str, Any]:
    j = json.loads(booster.save_raw("json").decode("utf-8"))
    obj = str(j["learner"]["objective"]["name"])
    raw_base = str(j["learner"]["learner_model_param"]["base_score"]).strip()
    if raw_base.startswith("[") and raw_base.endswith("]"):
        base_vals = [float(x) for x in raw_base[1:-1].split(",")]
    else:
        base_vals = [float(raw_base)]

    if obj == "binary:logistic":
        p0 = min(max(base_vals[0], 1e-7), 1.0 - 1e-7)
        base_margins = [math.log(p0 / (1.0 - p0))]
    else:
        base_margins = list(base_vals)

    model = j["learner"]["gradient_booster"]["model"]
    trees = model["trees"]
    tree_info = [int(x) for x in model["tree_info"]]

    tree_offsets: List[int] = [0]
    left_all: List[int] = []
    right_all: List[int] = []
    feat_all: List[int] = []
    def_left_all: List[int] = []
    cond_all: List[float] = []
    cover_all: List[float] = []

    for t in trees:
        lc = t["left_children"]
        rc = t["right_children"]
        si = t["split_indices"]
        sc = t["split_conditions"]
        dl = t["default_left"]
        sh = t.get("sum_hessian") or [1.0] * len(lc)
        left_all.extend(int(x) for x in lc)
        right_all.extend(int(x) for x in rc)
        feat_all.extend(int(x) for x in si)
        def_left_all.extend(1 if x else 0 for x in dl)
        cond_all.extend(float(x) for x in sc)
        if include_cover:
            cover_all.extend(float(x) for x in sh)
        tree_offsets.append(len(left_all))

    n_trees = len(trees)
    n_nodes = len(left_all)

    _pad4(bin_buf)
    off_tree_offsets = len(bin_buf)
    bin_buf.extend(np.asarray(tree_offsets, dtype="<u4").tobytes())

    off_left = len(bin_buf)
    bin_buf.extend(np.asarray(left_all, dtype="<i4").tobytes())

    off_right = len(bin_buf)
    bin_buf.extend(np.asarray(right_all, dtype="<i4").tobytes())

    off_cond = len(bin_buf)
    bin_buf.extend(np.asarray(cond_all, dtype="<f4").tobytes())

    off_cover = None
    if include_cover:
        off_cover = len(bin_buf)
        bin_buf.extend(np.asarray(cover_all, dtype="<f4").tobytes())

    off_tree_info = len(bin_buf)
    bin_buf.extend(np.asarray(tree_info, dtype=np.uint8).tobytes())

    off_feat = len(bin_buf)
    bin_buf.extend(np.asarray(feat_all, dtype=np.uint8).tobytes())

    off_def_left = len(bin_buf)
    bin_buf.extend(np.asarray(def_left_all, dtype=np.uint8).tobytes())

    _pad4(bin_buf)

    return {
        "name": name,
        "obj": obj,
        "n_out": len(base_margins),
        "base_margins": base_margins,
        "n_trees": n_trees,
        "n_nodes": n_nodes,
        "off_tree_offsets": off_tree_offsets,
        "off_left": off_left,
        "off_right": off_right,
        "off_cond": off_cond,
        "off_cover": off_cover,
        "off_tree_info": off_tree_info,
        "off_feat": off_feat,
        "off_def_left": off_def_left,
    }


def build_payloads() -> Tuple[Dict[str, Any], str, str]:
    crop_meta = json.loads((V2_DIR / "crop_sdm" / "metadata_crop_sdm.json").read_text(encoding="utf-8"))
    soil_meta = json.loads((V2_DIR / "soil_data" / "metadata_soil_model.json").read_text(encoding="utf-8"))
    stage_profiles = json.loads(STAGE_PROFILES_PATH.read_text(encoding="utf-8"))

    # Keep only runtime-needed metadata to keep HTML lean
    slim_crop_meta = {
        "model_version": crop_meta.get("model_version", "crop-sdm-v1.2"),
        "suitability_formula": crop_meta.get("suitability_formula", "legacy_ratio"),
        "feature_cols": crop_meta["feature_cols"],
        "train_medians": crop_meta["train_medians"],
        "group_suitability_thresholds": crop_meta.get("group_suitability_thresholds", {}),
        "crops": [
            {
                "crop_id": c["crop_id"],
                "name_vi": c["name_vi"],
                "group": c.get("group", "unknown"),
                "risk_tier": c.get("risk_tier", "staple_mid_cycle"),
                "train_prior": c.get("train_prior", c.get("fallback_prob", 0.0)),
                "fallback_prob": c.get("fallback_prob", 0.0),
                "label_source": c.get("label_source") or c.get("label_strategy", "unknown"),
            }
            for c in crop_meta["crops"]
        ],
    }

    slim_soil_meta = {
        "model_version": soil_meta.get("model_version", "soil-guard-sqi-v1.1"),
        "sensor_guard": soil_meta["sensor_guard"],
        "soil_quality": {
            "pedotransfer_mode": soil_meta["soil_quality"].get("pedotransfer_mode", "direct_7f"),
            "pedotransfer_version": soil_meta["soil_quality"].get("pedotransfer_version", "pedotransfer-v1.2"),
            "pedotransfer_sr06_om_cap_pct": soil_meta["soil_quality"].get("pedotransfer_sr06_om_cap_pct", 8.0),
            "pedotransfer_feature_cols": soil_meta["soil_quality"]["pedotransfer_feature_cols"],
            "pedotransfer_fc_train_medians": soil_meta["soil_quality"]["pedotransfer_fc_train_medians"],
            "pedotransfer_wp_train_medians": soil_meta["soil_quality"]["pedotransfer_wp_train_medians"],
            "sqi_field_feature_cols": soil_meta["soil_quality"]["sqi_field_feature_cols"],
            "sqi_field_train_medians": soil_meta["soil_quality"]["sqi_field_train_medians"],
            "sqi_model": soil_meta["soil_quality"]["sqi_model"],
            "sqi_tier_cutoffs": soil_meta["soil_quality"].get("sqi_tier_cutoffs", [33.33, 66.67]),
        },
    }

    bin_buf = bytearray()
    boosters_meta: Dict[str, Any] = {}

    soil_dir = V2_DIR / "soil_data"
    for key, fname, need_cover in [
        ("sensor_guard", "model_sensor_guard_xgb.ubj", False),
        ("pedotransfer_fc", "model_pedotransfer_fc_xgb.ubj", False),
        ("pedotransfer_wp", "model_pedotransfer_wp_xgb.ubj", False),
        ("sqi_field", "model_sqi_field_xgb.ubj", True),
    ]:
        b = xgb.Booster()
        b.load_model(str(soil_dir / fname))
        boosters_meta[key] = _pack_booster(b, key, bin_buf, include_cover=need_cover)

    crop_boosters_meta: Dict[str, Any] = {}
    zip_path = V2_DIR / "crop_sdm" / "model_crop_sdm_xgb_bundle.zip"
    with zipfile.ZipFile(zip_path, "r") as zf:
        avail = set(zf.namelist())
        for c in slim_crop_meta["crops"]:
            cid = c["crop_id"]
            member = f"{cid}.ubj"
            if member in avail:
                b = xgb.Booster()
                b.load_model(bytearray(zf.read(member)))
                crop_boosters_meta[cid] = _pack_booster(b, f"crop:{cid}", bin_buf, include_cover=False)

    models_gz = gzip.compress(bytes(bin_buf), compresslevel=9)
    models_b64 = base64.b64encode(models_gz).decode("ascii")

    # Pack env_grid_vn_sea.npz into compact float32 binary
    with np.load(V2_DIR / "env_grid_vn_sea.npz", allow_pickle=False) as d:
        lons = np.asarray(d["lons"], dtype="<f4")
        lats = np.asarray(d["lats"], dtype="<f4")
        feats = np.asarray(d["features"], dtype="<f4")
        feat_cols = [str(c) for c in d["feature_cols"].tolist()]

    n_cells = int(lats.shape[0])
    n_env_cols = int(feats.shape[1])
    grid_buf = bytearray()
    grid_buf.extend(struct.pack("<II", n_cells, n_env_cols))
    grid_buf.extend(lons.tobytes())
    grid_buf.extend(lats.tobytes())
    grid_buf.extend(feats.tobytes())
    grid_gz = gzip.compress(bytes(grid_buf), compresslevel=9)
    grid_b64 = base64.b64encode(grid_gz).decode("ascii")

    manifest = {
        "crop_meta": slim_crop_meta,
        "soil_meta": slim_soil_meta,
        "stage_profiles": stage_profiles,
        "env_feature_cols": feat_cols,
        "boosters": boosters_meta,
        "crop_boosters": crop_boosters_meta,
    }
    return manifest, models_b64, grid_b64


HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="vi">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>AI Smart Soil — Sandbox Kiểm Thử Độc Lập (Zero-Backend)</title>
<style>
  :root {
    --bg: #f4f7f5;
    --surface: #ffffff;
    --subtle: #edf3ef;
    --border: #d7e2db;
    --ink: #13221c;
    --ink-2: #4b5d54;
    --ink-muted: #6c7d74;
    --brand: #157347;
    --brand-dark: #0f5735;
    --brand-bg: #e8f5ee;
    --info: #0369a1;
    --info-bg: #e0f2fe;
    --warn: #b45309;
    --warn-bg: #fef3c7;
    --danger: #b91c1c;
    --danger-bg: #fee2e2;
    --radius: 14px;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
    background: var(--bg);
    color: var(--ink);
    line-height: 1.45;
  }
  header {
    background: var(--surface);
    border-bottom: 1px solid var(--border);
    padding: 14px 20px;
    position: sticky;
    top: 0;
    z-index: 20;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
  }
  .brand { display: flex; align-items: center; gap: 10px; }
  .brand-badge {
    width: 38px; height: 38px; border-radius: 10px;
    background: var(--brand); color: #fff;
    display: grid; place-items: center; font-weight: 800; font-size: 18px;
  }
  .brand h1 { margin: 0; font-size: 1.05rem; }
  .brand small { color: var(--ink-2); font-size: 0.8rem; display: block; }
  .header-right { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .pill {
    display: inline-flex; align-items: center; gap: 6px;
    padding: 4px 10px; border-radius: 999px; font-size: 0.78rem; font-weight: 700;
    border: 1px solid transparent;
  }
  .pill-ok { background: var(--brand-bg); color: var(--brand-dark); border-color: #b7e1cb; }
  .pill-warn { background: var(--warn-bg); color: var(--warn); border-color: #fde68a; }
  .pill-danger { background: var(--danger-bg); color: var(--danger); border-color: #fecaca; }
  .pill-info { background: var(--info-bg); color: var(--info); border-color: #bae6fd; }
  .pill-neutral { background: var(--subtle); color: var(--ink-2); border-color: var(--border); }

  .tabs { display: flex; gap: 6px; }
  .tab-btn {
    border: 1px solid var(--border); background: var(--surface); color: var(--ink-2);
    padding: 7px 14px; border-radius: 10px; font-weight: 700; font-size: 0.85rem;
    cursor: pointer;
  }
  .tab-btn.active { background: var(--brand); color: #fff; border-color: var(--brand); }

  main { max-width: 1440px; margin: 0 auto; padding: 18px; }
  .grid-2 { display: grid; grid-template-columns: 430px 1fr; gap: 18px; align-items: start; }
  @media (max-width: 980px) { .grid-2 { grid-template-columns: 1fr; } }

  .provider-bar {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 10px 14px;
    margin-bottom: 14px;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
  }
  .provider-tabs {
    display: inline-flex;
    flex-wrap: wrap;
    gap: 6px;
    padding: 4px;
    border-radius: 10px;
    background: var(--subtle);
  }
  .provider-btn {
    border: 1px solid transparent;
    background: transparent;
    color: var(--ink-2);
    padding: 6px 12px;
    border-radius: 8px;
    font-weight: 700;
    font-size: 0.82rem;
    cursor: pointer;
  }
  .provider-btn.active {
    background: var(--surface);
    color: var(--brand-dark);
    border-color: var(--border);
  }
  .compare-grid {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 14px;
  }
  @media (max-width: 820px) { .compare-grid { grid-template-columns: 1fr; } }
  .compare-col {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 14px;
  }
  .compare-head {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    gap: 8px;
    margin-bottom: 10px;
  }
  .compare-score {
    font-size: 1.35rem;
    font-weight: 800;
    color: var(--brand-dark);
  }
  .compare-kv {
    background: var(--subtle);
    border-radius: 10px;
    padding: 8px 10px;
    font-size: 0.82rem;
    display: flex;
    flex-direction: column;
    gap: 4px;
    margin-bottom: 10px;
  }
  .compare-list { margin: 4px 0 10px 18px; padding: 0; font-size: 0.82rem; }
  .compare-list li { margin-bottom: 3px; }

  .card {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 16px;
    box-shadow: 0 1px 2px rgba(19, 34, 28, 0.04);
  }
  .card + .card { margin-top: 14px; }
  .card h2 { margin: 0 0 10px; font-size: 0.98rem; display: flex; align-items: center; justify-content: space-between; gap: 8px; }
  .card h3 { margin: 0 0 8px; font-size: 0.92rem; }

  .preset-bar { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 12px; }
  .btn {
    border: 1px solid var(--border); background: var(--surface); color: var(--ink);
    padding: 7px 12px; border-radius: 9px; font-size: 0.83rem; font-weight: 700;
    cursor: pointer; display: inline-flex; align-items: center; gap: 6px;
  }
  .btn:hover { background: var(--subtle); }
  .btn-primary { background: var(--brand); color: #fff; border-color: var(--brand); }
  .btn-primary:hover { background: var(--brand-dark); }
  .btn-sm { padding: 4px 9px; font-size: 0.77rem; }

  .form-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
  .form-grid-3 { display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 8px; }
  .field { display: flex; flex-direction: column; gap: 4px; }
  .field label { font-size: 0.77rem; font-weight: 700; color: var(--ink-2); }
  .field input, .field select, .field textarea {
    border: 1px solid var(--border); border-radius: 8px; padding: 7px 9px;
    font-size: 0.88rem; color: var(--ink); background: #fff; width: 100%;
    font-family: inherit;
  }
  .field input:focus, .field select:focus, .field textarea:focus {
    outline: 2px solid #9bd8b8; border-color: var(--brand);
  }
  .section-sep { border-top: 1px solid var(--border); margin: 12px 0; padding-top: 12px; }

  .hero-row { display: grid; grid-template-columns: 112px 1fr; gap: 16px; align-items: center; }
  .score-box {
    width: 110px; height: 110px; border-radius: 50%;
    border: 8px solid var(--brand);
    display: flex; flex-direction: column; align-items: center; justify-content: center;
    background: var(--brand-bg);
    text-align: center;
  }
  .score-box.score-ok { border-color: var(--brand); background: var(--brand-bg); }
  .score-box.score-warn, .score-box.mid { border-color: var(--warn); background: var(--warn-bg); }
  .score-box.score-danger, .score-box.low { border-color: var(--danger); background: var(--danger-bg); }
  .score-box .num { font-size: 1.85rem; font-weight: 800; line-height: 1; }
  .score-box .sub { font-size: 0.7rem; color: var(--ink-2); font-weight: 700; }
  .score-box .cap { font-size: 0.62rem; color: var(--ink-muted); font-weight: 600; margin-top: 2px; line-height: 1.1; }

  .kpi-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; margin-top: 10px; }
  .kpi {
    background: var(--subtle); border: 1px solid var(--border); border-radius: 10px;
    padding: 10px;
  }
  .kpi .k { font-size: 0.74rem; color: var(--ink-2); font-weight: 600; }
  .kpi .v { font-size: 1.05rem; font-weight: 800; margin-top: 2px; }
  .kpi .s { font-size: 0.73rem; color: var(--ink-muted); margin-top: 2px; }

  .checks-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(230px, 1fr)); gap: 10px; }
  .check-item {
    border: 1px solid var(--border); border-radius: 10px; padding: 10px; background: #fbfdfb;
  }
  .check-head { display: flex; justify-content: space-between; align-items: center; gap: 6px; margin-bottom: 4px; }
  .check-title { font-size: 0.82rem; font-weight: 700; }
  .check-vals { font-size: 0.79rem; font-weight: 700; color: var(--ink-2); margin-bottom: 4px; }
  .check-note { font-size: 0.78rem; color: var(--ink-muted); }

  .step-card {
    display: flex; gap: 10px; align-items: flex-start;
    border: 1px solid var(--border); border-radius: 10px; padding: 10px;
    background: #fcfefd; margin-bottom: 8px;
  }
  .step-num {
    width: 26px; height: 26px; border-radius: 50%; background: var(--brand); color: #fff;
    display: grid; place-items: center; font-size: 0.8rem; font-weight: 800; flex-shrink: 0;
  }
  .crop-row {
    display: flex; flex-direction: column; gap: 4px;
    border: 1px solid var(--border); border-radius: 10px; padding: 9px 11px; margin-bottom: 7px;
  }
  .crop-top { display: flex; justify-content: space-between; align-items: center; gap: 8px; font-size: 0.85rem; font-weight: 700; }
  .bar-track { height: 7px; border-radius: 99px; background: var(--subtle); overflow: hidden; }
  .bar-fill { height: 100%; background: var(--brand); border-radius: 99px; }

  .alert { padding: 10px 12px; border-radius: 10px; font-size: 0.83rem; margin-bottom: 10px; border: 1px solid transparent; }
  .alert-danger { background: var(--danger-bg); color: var(--danger); border-color: #fecaca; }
  .alert-warn { background: var(--warn-bg); color: var(--warn); border-color: #fde68a; }
  .alert-info { background: var(--info-bg); color: var(--info); border-color: #bae6fd; }

  pre.json-view {
    background: #0f172a; color: #e2e8f0; padding: 12px; border-radius: 10px;
    overflow: auto; max-height: 460px; font-size: 0.78rem; margin: 0;
  }

  table.batch-table { width: 100%; border-collapse: collapse; font-size: 0.82rem; }
  table.batch-table th, table.batch-table td {
    border-bottom: 1px solid var(--border); padding: 8px 9px; text-align: left; vertical-align: top;
  }
  table.batch-table th { background: var(--subtle); font-weight: 700; color: var(--ink-2); }
  .hidden { display: none !important; }
  .mono { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }
</style>
</head>
<body>
<header>
  <div class="brand">
    <div class="brand-badge">AI</div>
    <div>
      <h1>AI Smart Soil — Sandbox Kiểm Thử Độc Lập</h1>
      <small>100% Real Models chạy trực tiếp trên trình duyệt (Model 1 Crop SDM v1.2 · Model 2 Sensor Guard &amp; SQI v1.1 · Tầng 3 Giai đoạn · 45,857 ô GPS VN/SEA)</small>
    </div>
  </div>
  <div class="header-right">
    <span id="engine-status" class="pill pill-warn">Đang giải nén 33 mô hình XGBoost...</span>
    <div class="tabs">
      <button type="button" class="tab-btn active" id="tab-single-btn">1. Test đơn lẻ</button>
      <button type="button" class="tab-btn" id="tab-batch-btn">2. Chạy hàng loạt (Batch / LLM Test)</button>
    </div>
  </div>
</header>

<main>
  <!-- ==================== TAB 1: SINGLE SCENARIO ==================== -->
  <section id="panel-single" class="grid-2">
    <!-- Left Column: Input Form -->
    <div>
      <div class="card">
        <h2>
          <span>Giả lập thông số máy đo 7-in-1</span>
          <button type="button" class="btn btn-primary btn-sm" id="btn-run-now">▶ Chạy AI</button>
        </h2>

        <div style="font-size:0.76rem; color:var(--ink-2); font-weight:700; margin-bottom:6px;">Kịch bản mẫu nhanh (bấm để nạp &amp; chạy):</div>
        <div class="preset-bar" id="scenario-presets"></div>

        <div class="form-grid">
          <div class="field">
            <label for="in-moisture">Độ ẩm đất (%)</label>
            <input type="number" step="0.1" id="in-moisture" value="44.0" />
          </div>
          <div class="field">
            <label for="in-temp">Nhiệt độ đất (°C)</label>
            <input type="number" step="0.1" id="in-temp" value="26.5" />
          </div>
          <div class="field">
            <label for="in-ec">Độ dẫn điện EC (µS/cm)</label>
            <input type="number" step="10" id="in-ec" value="680" />
          </div>
          <div class="field">
            <label for="in-ph">Độ chua pH</label>
            <input type="number" step="0.05" id="in-ph" value="6.1" />
          </div>
        </div>

        <div class="form-grid-3" style="margin-top:8px;">
          <div class="field">
            <label for="in-n">Đạm N (mg/kg)</label>
            <input type="number" step="1" id="in-n" value="95" />
          </div>
          <div class="field">
            <label for="in-p">Lân P (mg/kg)</label>
            <input type="number" step="1" id="in-p" value="35" />
          </div>
          <div class="field">
            <label for="in-k">Kali K (mg/kg)</label>
            <input type="number" step="1" id="in-k" value="120" />
          </div>
        </div>
        <label style="display:flex; align-items:flex-start; gap:7px; margin-top:8px; font-size:0.77rem; color:var(--ink-2); cursor:pointer;">
          <input type="checkbox" id="in-npk-lab" style="margin-top:2px;" />
          <span><strong>NPK là mẫu phòng Lab thật</strong> (mặc định <strong>TẮT</strong> vì cảm biến RS485 7-in-1 nội suy NPK từ EC — bật lên để kiểm tra ngưỡng trần <code>N_max</code>)</span>
        </label>

        <div class="section-sep">
          <div class="field" style="margin-bottom:8px;">
            <label for="in-region-preset">Vị trí GPS (tra cứu SoilGrids + WorldClim thực tế)</label>
            <select id="in-region-preset">
              <option value="10.925,107.385">Đồng Nai — Xuân Lộc (10.925, 107.385)</option>
              <option value="12.67,108.04">Đắk Lắk — Buôn Ma Thuột (12.67, 108.04)</option>
              <option value="11.94,108.45">Lâm Đồng — Đà Lạt (11.94, 108.45)</option>
              <option value="10.24,106.38">Bến Tre — ĐBSCL (10.24, 106.38)</option>
              <option value="10.04,105.78">Cần Thơ — Phù sa ĐBSCL (10.04, 105.78)</option>
              <option value="9.60,105.97">Sóc Trăng — Ven biển (9.60, 105.97)</option>
              <option value="10.95,107.18">Đồng Nai — Trảng Bom/Đất đỏ (10.95, 107.18)</option>
              <option value="21.59,105.84">Thái Nguyên — Trung du (21.59, 105.84)</option>
              <option value="21.33,103.91">Sơn La — Tây Bắc (21.33, 103.91)</option>
              <option value="custom">Tọa độ tùy chỉnh</option>
              <option value=",">Không có GPS (Fallback trung vị)</option>
            </select>
          </div>
          <div class="form-grid">
            <div class="field">
              <label for="in-lat">Vĩ độ (Latitude)</label>
              <input type="number" step="0.001" id="in-lat" value="12.67" />
            </div>
            <div class="field">
              <label for="in-lon">Kinh độ (Longitude)</label>
              <input type="number" step="0.001" id="in-lon" value="108.04" />
            </div>
          </div>
          <div class="field" style="margin-top:8px;">
            <label for="in-soil-texture">Loại đất thực địa (Tùy chọn / Tự động theo GPS)</label>
            <select id="in-soil-texture"></select>
          </div>
        </div>

        <div class="section-sep">
          <div class="form-grid">
            <div class="field">
              <label for="in-crop">Cây đang trồng (29 cây AI)</label>
              <select id="in-crop"></select>
            </div>
            <div class="field">
              <label for="in-stage">Giai đoạn sinh trưởng</label>
              <select id="in-stage"></select>
            </div>
          </div>
          <div class="form-grid" style="margin-top:8px;">
            <div class="field">
              <label for="in-planting-year">Năm trồng (tùy chọn)</label>
              <input type="number" min="1970" max="2026" id="in-planting-year" placeholder="Vd: 2022" />
            </div>
            <div class="field">
              <label for="in-sg-mode">Mô phỏng 10 mẫu (Model 2A)</label>
              <select id="in-sg-mode">
                <option value="valid_10">10 mẫu đất ổn định (nhiễu tự nhiên)</option>
                <option value="single_1">1 mẫu đơn lẻ</option>
                <option value="stuck_10">10 mẫu treo đứng (stuck 0-var)</option>
                <option value="water_10">10 mẫu ngập nước 100%</option>
                <option value="air_10">10 mẫu ngoài không khí</option>
                <option value="custom_json">Tự dán mảng raw_samples JSON</option>
              </select>
            </div>
          </div>
          <div id="custom-raw-wrap" class="field hidden" style="margin-top:8px;">
            <label for="in-custom-raw">Mảng JSON raw_samples (moisture, temperature, ec, ph)</label>
            <textarea id="in-custom-raw" rows="4" class="mono" placeholder='[{"moisture":44,"temperature":26.5,"ec":680,"ph":6.1}, ...]'></textarea>
          </div>
        </div>

        <div class="section-sep">
          <h3>✨ Dual-AI: So sánh song song Gemini AI (Tùy chọn)</h3>
          <label style="display:flex; align-items:center; gap:6px; font-size:0.8rem; color:var(--ink); font-weight:600; cursor:pointer; margin-bottom:8px;">
            <input type="checkbox" id="in-gemini-enable" style="width:auto;" />
            Tự động gọi song song Gemini khi bấm Chạy phân tích AI
          </label>
          <div class="form-grid">
            <div class="field">
              <label for="in-gemini-key">Gemini API Key (chỉ giữ trong RAM phiên)</label>
              <input type="password" id="in-gemini-key" autocomplete="off" placeholder="AIza..." />
            </div>
            <div class="field">
              <label for="in-gemini-model">Model Gemini (tự fallback 2.5-flash)</label>
              <select id="in-gemini-model">
                <option value="gemini-3-flash-preview">gemini-3-flash-preview (Mặc định)</option>
                <option value="gemini-helium">gemini-helium (Gemini Helium)</option>
                <option value="gemini-2.5-flash">gemini-2.5-flash (Ổn định)</option>
                <option value="gemini-2.5-pro">gemini-2.5-pro (Suy luận sâu)</option>
              </select>
            </div>
          </div>
          <div style="margin-top:8px; display:flex; gap:8px; align-items:center; flex-wrap:wrap;">
            <button type="button" class="btn btn-sm" id="btn-run-gemini-only">✨ Gọi Gemini AI ngay</button>
            <span style="font-size:0.74rem; color:var(--ink-muted);">Chỉ gửi dữ liệu thô độc lập + cờ cảnh báo NPK RS485 là nội suy EC.</span>
          </div>
        </div>

        <div style="margin-top:12px; display:flex; gap:8px; flex-wrap:wrap;">
          <button type="button" class="btn btn-primary" id="btn-run-main" style="flex:1; justify-content:center;">▶ Chạy phân tích AI</button>
          <button type="button" class="btn" id="btn-copy-json">📋 Copy JSON</button>
          <button type="button" class="btn" id="btn-copy-prompt-single">🤖 Copy cho AI review</button>
        </div>
        <div id="run-latency" style="margin-top:6px; font-size:0.75rem; color:var(--ink-muted);"></div>
      </div>
    </div>

    <!-- Right Column: Results -->
    <div id="result-column">
      <div id="hw-error-card" class="alert alert-danger hidden"></div>

      <!-- Dual-AI Provider Switcher -->
      <div class="provider-bar" id="sb-provider-bar">
        <div class="provider-tabs" role="tablist">
          <button type="button" class="provider-btn active" data-sb-provider="internal">🧠 AI Nội bộ (Soil AI v2)</button>
          <button type="button" class="provider-btn" data-sb-provider="gemini">✨ Gemini AI</button>
          <button type="button" class="provider-btn" data-sb-provider="compare">⚖️ So sánh 2 bên</button>
        </div>
        <span id="sb-gemini-status" class="pill pill-neutral">Gemini AI: Chưa chạy</span>
      </div>

      <!-- Gemini Dedicated View -->
      <div id="sb-gemini-panel" class="hidden"></div>

      <!-- Side-by-Side Comparison View -->
      <div id="sb-compare-panel" class="hidden"></div>

      <div id="main-results">
        <!-- Hero Card -->
        <div class="card">
          <div class="hero-row">
            <div class="score-box score-ok" id="out-score-box">
              <div class="num" id="out-health-score">--</div>
              <div class="sub">/ 100</div>
              <div class="cap">Sức khỏe hiện tại</div>
            </div>
            <div>
              <div style="display:flex; flex-wrap:wrap; gap:6px; margin-bottom:6px;">
                <span id="out-risk-pill" class="pill pill-ok">--</span>
                <span id="out-guard-pill" class="pill pill-info">Sensor Guard: --</span>
                <span id="out-profile-pill" class="pill pill-neutral">--</span>
              </div>
              <h2 id="out-title" style="margin:0 0 4px; font-size:1.08rem;">Sẵn sàng phân tích</h2>
              <p id="out-summary" style="margin:0; font-size:0.86rem; color:var(--ink-2);"></p>
            </div>
          </div>
          <div class="kpi-grid" id="out-hydraulics-kpis"></div>
          <div id="out-confidence-advisory" class="hidden" style="margin-top:8px; font-size:0.78rem; color:var(--ink-muted); border-top:1px dashed var(--line); padding-top:6px;"></div>
          <details id="out-meas-meta-details" class="hidden" style="margin-top:6px; font-size:0.77rem; color:var(--ink-2);">
            <summary style="cursor:pointer; font-weight:600; color:var(--ink-muted);">ℹ️ Minh bạch nguồn đo &amp; chuẩn cảm biến (RS485 / SoilGrids / Lab)</summary>
            <div id="out-meas-meta-body" style="margin-top:6px; padding:8px 10px; background:var(--bg); border:1px solid var(--line); border-radius:8px; line-height:1.45;"></div>
          </details>
        </div>

        <!-- Layer 3 Stage Soil Analysis -->
        <div class="card hidden" id="out-stage-card">
          <h2>
            <span id="out-stage-header">Phân tích theo Giai đoạn</span>
            <span id="out-stage-score-pill" class="pill pill-ok">--/100</span>
          </h2>
          <div id="out-stage-suggestion" class="alert alert-info hidden"></div>
          <div id="out-stage-warnings" class="alert alert-danger hidden"></div>
          <div class="checks-grid" id="out-stage-checks"></div>
          <div id="out-stage-disclaimer" style="margin-top:8px; font-size:0.74rem; color:var(--ink-muted); font-style:italic;"></div>
        </div>

        <!-- Target Crop + Action Plan -->
        <div class="card">
          <h2>Phác đồ xử lý ưu tiên</h2>
          <div id="out-prereq-note" class="alert alert-warn hidden"></div>
          <div id="out-action-plan"></div>
        </div>

        <!-- Model 1 Crop SDM -->
        <div class="card">
          <h2>
            <span>Model 1: Đánh giá cây trồng (Crop SDM v2.0 — 29 cây)</span>
            <span id="out-env-source" class="pill pill-neutral">--</span>
          </h2>
          <div id="out-target-crop" class="alert alert-info hidden"></div>
          <div class="checks-grid" style="margin-bottom:10px;">
            <div>
              <h3 style="color:var(--brand-dark);">🌳 Top 3 Cây dài ngày / Chủ lực</h3>
              <div id="out-crops-perennial"></div>
            </div>
            <div>
              <h3 style="color:var(--info);">🌾 Top 3 Cây ngắn – trung ngày / Luân canh</h3>
              <div id="out-crops-rotation"></div>
            </div>
          </div>
          <details>
            <summary style="cursor:pointer; font-size:0.8rem; font-weight:700; color:var(--ink-2);">Xem bảng xếp hạng Top 5 gộp (tương thích API cũ)</summary>
            <div id="out-top-crops" style="margin-top:8px;"></div>
          </details>
        </div>

        <!-- Pillars & TreeSHAP -->
        <div class="card">
          <h2>4 Trụ cột Thổ nhưỡng &amp; Giải thích TreeSHAP gốc (Model 2B)</h2>
          <div class="checks-grid" id="out-pillars"></div>
          <div class="section-sep">
            <h3>Yếu tố nền thổ nhưỡng ảnh hưởng chỉ số SQI (XGBoost TreeSHAP — Model 2B)</h3>
            <div id="out-shap"></div>
          </div>
        </div>
      </div>

      <!-- Raw JSON (ngoài #main-results để vẫn xem/copy được payload khi Lớp 0 báo lỗi phần cứng) -->
      <div class="card">
        <h2>
          <span>Kết quả JSON đầy đủ (1:1 với Backend API)</span>
          <button type="button" class="btn btn-sm" id="btn-copy-json-2">📋 Copy JSON</button>
        </h2>
        <pre class="json-view mono" id="out-json">{}</pre>
      </div>
    </div>
  </section>

  <!-- ==================== TAB 2: BATCH LLM TEST RUNNER ==================== -->
  <section id="panel-batch" class="hidden">
    <div class="card">
      <h2>
        <span>Chạy hàng loạt Bộ Test Case JSON (Đối chiếu với kỳ vọng từ các AI cao cấp)</span>
        <div style="display:flex; gap:8px; flex-wrap:wrap;">
          <button type="button" class="btn btn-sm" id="btn-copy-llm-prompt">🤖 Copy Prompt chuẩn để nhờ AI sinh Test Case</button>
          <button type="button" class="btn btn-sm" id="btn-load-default-suite">📥 Nạp 10 kịch bản mẫu</button>
          <button type="button" class="btn btn-primary btn-sm" id="btn-run-batch">▶ Chạy toàn bộ Test Suite</button>
          <button type="button" class="btn btn-sm" id="btn-copy-batch-md">📋 Copy Báo cáo Markdown</button>
        </div>
      </h2>
      <p style="margin:0 0 10px; font-size:0.83rem; color:var(--ink-2);">
        Dán mảng JSON các test case (do bạn tự viết hoặc nhờ GPT / Claude / Gemini đề xuất kèm <code>expected</code>) vào ô bên dưới, sau đó bấm <strong>Chạy toàn bộ Test Suite</strong> để kiểm tra trực tiếp bằng 33 mô hình XGBoost thật ngay trên trình duyệt.
      </p>
      <textarea id="batch-input" rows="12" class="mono" style="width:100%; border:1px solid var(--border); border-radius:10px; padding:10px; font-size:0.8rem;"></textarea>
      <div id="batch-summary" style="margin-top:10px; display:flex; gap:10px; align-items:center; flex-wrap:wrap;"></div>
    </div>

    <div class="card" id="batch-results-card">
      <h2>Bảng đối chiếu Kết quả Thực tế vs Kỳ vọng</h2>
      <div style="overflow-x:auto;">
        <table class="batch-table">
          <thead>
            <tr>
              <th>#</th>
              <th>Tên kịch bản</th>
              <th>Kết quả</th>
              <th>Đầu ra AI thực tế</th>
              <th>Đối chiếu kỳ vọng (Assertions)</th>
              <th>Thao tác</th>
            </tr>
          </thead>
          <tbody id="batch-tbody">
            <tr><td colspan="6" style="color:var(--ink-muted); text-align:center;">Bấm «Chạy toàn bộ Test Suite» để xem kết quả.</td></tr>
          </tbody>
        </table>
      </div>
    </div>
  </section>
</main>

<script>
// ==================== EMBEDDED MODEL MANIFEST & GZIPPED BINARY PAYLOADS ====================
const MANIFEST = __MANIFEST_JSON__;
const MODELS_BIN_GZ_B64 = "__MODELS_B64__";
const ENV_GRID_BIN_GZ_B64 = "__GRID_B64__";
const GEMINI_CONFIG = __GEMINI_CONFIG_JSON__;

// ==================== CORE INFERENCE ENGINE (1:1 PARITY WITH PYTHON v2_engine + stage_agronomy + evaluator) ====================
const SoilAISandboxEngine = (function () {
  const BATCH_FEATURE_COLS = [
    "moisture_med","temp_med","ec_med","ph_med",
    "moisture_std","temp_std","ec_std","ph_std",
    "moisture_iqr","ec_iqr",
    "moisture_drift","ec_drift","ph_drift",
    "max_repeat_ratio_moist","max_repeat_ratio_ec","zero_var_channels",
    "ec_log","ec_per_moisture","moist_sat_margin","window_size"
  ];
  const USDA_TEXTURE_VI = {
    clay: "Đất sét", silty_clay: "Đất sét thịt mịn", sandy_clay: "Đất sét pha cát",
    clay_loam: "Đất thịt pha sét", silty_clay_loam: "Đất thịt sét mịn", sandy_clay_loam: "Đất thịt sét pha cát",
    loam: "Đất thịt trung bình", silt_loam: "Đất thịt pha bột mịn", silt: "Đất bột mịn (phù sa mịn)",
    sandy_loam: "Đất thịt pha cát", loamy_sand: "Đất cát pha thịt", sand: "Đất cát",
    unknown: "Chưa xác định kết cấu"
  };
  const MOISTURE_STATUS_VI = {
    DROUGHT_STRESS: "Hạn nặng (dưới điểm héo vĩnh viễn)",
    WATER_DEFICIT: "Thiếu ẩm (dưới ngưỡng tưới MADP)",
    OPTIMAL: "Độ ẩm tối ưu (trong vùng nước hữu hiệu)",
    EXCESS_WET: "Dư ẩm / Bão hòa (vượt sức chứa ẩm đồng ruộng)"
  };
  const SQI_FEATURE_NAMES_VI = {
    ph_h2o: "Độ chua pH thực đo", ec_dsm: "Độ dẫn điện EC (độ mặn)",
    clay_pct: "Tỉ lệ sét (SoilGrids)", sand_pct: "Tỉ lệ cát (SoilGrids)",
    silt_pct: "Tỉ lệ thịt/bột (SoilGrids)", soc_gkg: "Hàm lượng hữu cơ SOC (SoilGrids)",
    cec_cmolkg: "Khả năng trao đổi cation CEC", bdod_gcm3: "Dung trọng đất (độ chặt)"
  };
  const FEATURE_NAMES_VI = {
    n: "Hàm lượng Đạm (N)", p: "Hàm lượng Lân (P)", k: "Hàm lượng Kali (K)",
    ph: "Độ chua pH", ec: "Độ dẫn điện EC (độ mặn)", moisture: "Độ ẩm đất",
    temperature: "Nhiệt độ đất", npk_total: "Tổng dinh dưỡng NPK"
  };
  const V2_HEALTH_LABELS_VI = {
    KEM: "Đất kém dinh dưỡng – Cần cải tạo",
    TRUNG_BINH: "Đất trung bình – Cần bổ sung cân đối",
    TOT: "Đất phì nhiêu tốt"
  };
  const SENSOR_GUARD_NOTES_VI = {
    VALID_SOIL: "Chỉ số cảm biến & chuỗi mẫu đất ổn định",
    IN_AIR: "Cảnh báo Sensor Guard: Đầu dò nghi đang ở ngoài không khí / chưa cắm ngập đất",
    WATER_OR_FAULT: "Cảnh báo Sensor Guard: Nghi ngập nước bão hòa hoặc lỗi tiếp xúc đầu dò",
    DRIFT_OR_STUCK_SENSOR: "Cảnh báo Sensor Guard: Tín hiệu cảm biến bị đứng (stuck) hoặc trôi bất thường"
  };
  const SOILGRIDS_ALIAS_MAP = {
    soil_ph: "ph_h2o", soil_clay_pct: "clay_pct", soil_sand_pct: "sand_pct",
    soil_silt_pct: "silt_pct", soil_soc_gkg: "soc_gkg", soil_cec_cmolkg: "cec_cmolkg",
    soil_bdod_gcm3: "bdod_gcm3"
  };
  const STAGE_STATUS_LABELS_VI = {
    OPTIMAL: "Đạt chuẩn giai đoạn", ATTENTION: "Cần điều chỉnh nhẹ", RISK: "Rủi ro cho giai đoạn hiện tại"
  };
  const PARAM_STATUS_LABELS_VI = {
    OPTIMAL: "Tối ưu", WARNING: "Cần lưu ý", RISK: "Nguy cơ cao", INFO: "Định hướng", UNKNOWN: "Chưa đủ dữ liệu"
  };
  const MIN_BEARING_YEARS_PERENNIAL = {
    durian: 4, coconut: 5, rubber: 5, cinnamon: 5,
    coffee_robusta: 3, coffee_arabica: 3, pepper: 3, orange: 3,
    grapefruitetc: 3, mango: 3, avocado: 3, tea: 3, cashew: 3
  };
  const LAB_NPK_TOXIC_THRESHOLDS = { n: 300.0, p: 200.0, k: 400.0 };

  function resolvePhBounds(stageAnalysis) {
    const optMin = stageAnalysis ? Number(stageAnalysis.target_ph_min ?? 5.5) : 5.5;
    const optMax = stageAnalysis ? Number(stageAnalysis.target_ph_max ?? 7.0) : 7.0;
    const acuteMin = Math.min(5.0, round(optMin - 0.5, 2));
    const acuteMax = Math.max(7.8, round(optMax + 0.6, 2));
    return [optMin, optMax, acuteMin, acuteMax];
  }

  let modelsBuf = null;
  let boosters = {};
  let cropBoosters = {};
  let envGrid = null;
  let cropMetaById = {};
  let stageMetaById = {};
  let ready = false;

  async function gunzipBase64(b64) {
    const binStr = atob(b64);
    const bytes = new Uint8Array(binStr.length);
    for (let i = 0; i < binStr.length; i++) bytes[i] = binStr.charCodeAt(i);
    if (typeof DecompressionStream !== "undefined") {
      const ds = new DecompressionStream("gzip");
      const stream = new Blob([bytes]).stream().pipeThrough(ds);
      return await new Response(stream).arrayBuffer();
    }
    throw new Error("Trình duyệt không hỗ trợ DecompressionStream('gzip'). Hãy dùng Chrome/Edge/Firefox mới.");
  }

  function viewBooster(meta, ab) {
    return {
      name: meta.name,
      obj: meta.obj,
      nOut: meta.n_out,
      baseMargins: meta.base_margins,
      nTrees: meta.n_trees,
      nNodes: meta.n_nodes,
      treeOffsets: new Uint32Array(ab, meta.off_tree_offsets, meta.n_trees + 1),
      left: new Int32Array(ab, meta.off_left, meta.n_nodes),
      right: new Int32Array(ab, meta.off_right, meta.n_nodes),
      cond: new Float32Array(ab, meta.off_cond, meta.n_nodes),
      cover: meta.off_cover != null ? new Float32Array(ab, meta.off_cover, meta.n_nodes) : null,
      treeInfo: new Uint8Array(ab, meta.off_tree_info, meta.n_trees),
      feat: new Uint8Array(ab, meta.off_feat, meta.n_nodes),
      defLeft: new Uint8Array(ab, meta.off_def_left, meta.n_nodes)
    };
  }

  async function init(customGunzipFn) {
    const decompress = customGunzipFn || gunzipBase64;
    const [mAb, gAb] = await Promise.all([
      decompress(MODELS_BIN_GZ_B64),
      decompress(ENV_GRID_BIN_GZ_B64)
    ]);
    modelsBuf = mAb;
    for (const [k, meta] of Object.entries(MANIFEST.boosters)) {
      boosters[k] = viewBooster(meta, mAb);
    }
    for (const [cid, meta] of Object.entries(MANIFEST.crop_boosters)) {
      cropBoosters[cid] = viewBooster(meta, mAb);
    }
    for (const c of MANIFEST.crop_meta.crops) cropMetaById[c.crop_id] = c;
    for (const s of MANIFEST.stage_profiles.stages) stageMetaById[s.stage] = s;

    const dv = new DataView(gAb);
    const nCells = dv.getUint32(0, true);
    const nCols = dv.getUint32(4, true);
    let off = 8;
    const lons = new Float32Array(gAb, off, nCells); off += nCells * 4;
    const lats = new Float32Array(gAb, off, nCells); off += nCells * 4;
    const features = new Float32Array(gAb, off, nCells * nCols);
    envGrid = { nCells, nCols, lons, lats, features, cols: MANIFEST.env_feature_cols };
    ready = true;
  }

  function predictBooster(b, x) {
    const margins = b.baseMargins.slice();
    const nOut = b.nOut;
    const left = b.left, right = b.right, cond = b.cond, feat = b.feat, defLeft = b.defLeft;
    const treeOffsets = b.treeOffsets, treeInfo = b.treeInfo;

    for (let t = 0; t < b.nTrees; t++) {
      const cls = nOut > 1 ? treeInfo[t] : 0;
      const base = treeOffsets[t];
      let node = 0;
      while (left[base + node] !== -1) {
        const idx = base + node;
        const val = x[feat[idx]];
        if (Number.isNaN(val)) {
          node = defLeft[idx] ? left[idx] : right[idx];
        } else if (val < cond[idx]) {
          node = left[idx];
        } else {
          node = right[idx];
        }
      }
      margins[cls] += cond[base + node];
    }

    if (b.obj === "binary:logistic") {
      return [1.0 / (1.0 + Math.exp(-margins[0]))];
    }
    if (b.obj === "multi:softprob") {
      let mx = -Infinity;
      for (let i = 0; i < margins.length; i++) if (margins[i] > mx) mx = margins[i];
      let sum = 0;
      const out = new Array(margins.length);
      for (let i = 0; i < margins.length; i++) {
        out[i] = Math.exp(margins[i] - mx);
        sum += out[i];
      }
      for (let i = 0; i < out.length; i++) out[i] /= sum;
      return out;
    }
    return margins;
  }

  // Exact Lundberg TreeSHAP for single-output regression booster (sqi_field)
  function treeShapContribs(b, x, nFeatures) {
    const phi = new Float64Array(nFeatures);
    if (!b.cover) return phi;

    function extendPath(path, pLen, zeroFrac, oneFrac, pIdx) {
      const next = path.slice(0, pLen + 1).map((e) => ({ ...e }));
      next[pLen] = { d: pIdx, z: zeroFrac, o: oneFrac, w: pLen === 0 ? 1.0 : 0.0 };
      for (let i = pLen - 1; i >= 0; i--) {
        next[i + 1].w += (oneFrac * next[i].w * (i + 1)) / (pLen + 1);
        next[i].w = (zeroFrac * next[i].w * (pLen - i)) / (pLen + 1);
      }
      return next;
    }
    function unwindPath(path, pLen, idx) {
      const next = path.slice(0, pLen).map((e) => ({ ...e }));
      const oneFrac = next[idx].o;
      const zeroFrac = next[idx].z;
      let n = next[pLen - 1].w;
      for (let i = pLen - 2; i >= 0; i--) {
        if (oneFrac !== 0) {
          const tmp = next[i].w;
          next[i].w = (n * pLen) / ((i + 1) * oneFrac);
          n = tmp - (next[i].w * zeroFrac * (pLen - 1 - i)) / pLen;
        } else {
          next[i].w = (next[i].w * pLen) / (zeroFrac * (pLen - 1 - i));
        }
      }
      for (let i = idx; i < pLen - 1; i++) {
        next[i].d = next[i + 1].d;
        next[i].z = next[i + 1].z;
        next[i].o = next[i + 1].o;
      }
      next.length = pLen - 1;
      return next;
    }
    function unwoundSum(path, pLen, idx) {
      const oneFrac = path[idx].o;
      const zeroFrac = path[idx].z;
      let total = 0.0;
      if (oneFrac !== 0) {
        let n = path[pLen - 1].w;
        for (let i = pLen - 2; i >= 0; i--) {
          const tmp = (n * pLen) / ((i + 1) * oneFrac);
          total += tmp;
          n = path[i].w - (tmp * zeroFrac * (pLen - 1 - i)) / pLen;
        }
      } else {
        for (let i = pLen - 2; i >= 0; i--) {
          total += (path[i].w * pLen) / (zeroFrac * (pLen - 1 - i));
        }
      }
      return total;
    }

    const left = b.left, right = b.right, cond = b.cond, feat = b.feat, defLeft = b.defLeft, cover = b.cover;
    for (let t = 0; t < b.nTrees; t++) {
      const base = b.treeOffsets[t];
      function recurse(node, path, pLen, pZero, pOne, pFeat) {
        let curPath = extendPath(path, pLen, pZero, pOne, pFeat);
        const curLen = pLen + 1;
        const idx = base + node;
        if (left[idx] === -1) {
          const leafVal = cond[idx];
          for (let i = 1; i < curLen; i++) {
            const w = unwoundSum(curPath, curLen, i);
            phi[curPath[i].d] += w * (curPath[i].o - curPath[i].z) * leafVal;
          }
          return;
        }
        const f = feat[idx];
        const val = x[f];
        const goLeft = Number.isNaN(val) ? Boolean(defLeft[idx]) : (val < cond[idx]);
        const hot = goLeft ? left[idx] : right[idx];
        const cold = goLeft ? right[idx] : left[idx];
        let iz = 1.0, io = 1.0;
        let foundIdx = -1;
        for (let i = 1; i < curLen; i++) {
          if (curPath[i].d === f) { foundIdx = i; break; }
        }
        let nextPath = curPath;
        let nextLen = curLen;
        if (foundIdx !== -1) {
          iz = curPath[foundIdx].z;
          io = curPath[foundIdx].o;
          nextPath = unwindPath(curPath, curLen, foundIdx);
          nextLen = curLen - 1;
        }
        const cNode = Math.max(cover[idx], 1e-9);
        const cHot = cover[base + hot];
        const cCold = cover[base + cold];
        recurse(hot, nextPath, nextLen, iz * (cHot / cNode), io, f);
        recurse(cold, nextPath, nextLen, iz * (cCold / cNode), 0.0, f);
      }
      recurse(0, [], 0, 1.0, 1.0, -1);
    }
    return phi;
  }

  function toFinite(v) {
    if (v === null || v === undefined || v === "") return null;
    const n = Number(v);
    return Number.isFinite(n) ? n : null;
  }
  function round(v, d = 2) {
    const num = Number(v);
    if (!Number.isFinite(num)) return 0.0;
    const p = Math.pow(10, d);
    const scaled = num * p;
    const r = scaled >= 0 ? Math.floor(scaled + 0.5 + 1e-12) : Math.ceil(scaled - 0.5 - 1e-12);
    return r / p;
  }
  function clip(v, lo, hi) { return Math.min(hi, Math.max(lo, v)); }

  function classifySqiTier(score, lowCutoff = 45.0, highCutoff = 70.0) {
    const s = round(Number(score), 1);
    if (s < lowCutoff) return { sqi_tier: "LOW", health_code: "KEM", pillar_status: "NGUY_HIEM", pillar_status_vi: "Nguy hiểm" };
    if (s < highCutoff) return { sqi_tier: "MODERATE", health_code: "TRUNG_BINH", pillar_status: "CANH_BAO", pillar_status_vi: "Cảnh báo" };
    return { sqi_tier: "HIGH", health_code: "TOT", pillar_status: "TOT", pillar_status_vi: "Ổn định" };
  }

  function haversineKm(lat1, lon1, lat2, lon2) {
    const R = 6371.0088;
    const r = Math.PI / 180;
    const p1 = lat1 * r, p2 = lat2 * r;
    const dp = (lat2 - lat1) * r, dl = (lon2 - lon1) * r;
    const a = Math.sin(dp / 2) ** 2 + Math.cos(p1) * Math.cos(p2) * Math.sin(dl / 2) ** 2;
    return 2 * R * Math.asin(Math.min(1, Math.sqrt(Math.max(0, a))));
  }

  function lookupEnvGrid(lat, lon, maxDistKm = 150.0) {
    const lf = toFinite(lat), lof = toFinite(lon);
    if (lf === null || lof === null || lf < -90 || lf > 90 || lof < -180 || lof > 180 || !envGrid) {
      return [{}, { source: "train_medians_fallback", distance_km: null }];
    }
    const cosLat = Math.cos(lf * Math.PI / 180);
    const lons = envGrid.lons, lats = envGrid.lats;
    let bestIdx = 0, bestD2 = Infinity;
    for (let i = 0; i < envGrid.nCells; i++) {
      const gLon64 = Number(lons[i]);
      const gLat64 = Number(lats[i]);
      const dl = (gLon64 - lof) * cosLat;
      const da = gLat64 - lf;
      const d2 = dl * dl + da * da;
      if (d2 < bestD2 - 1e-12) {
        bestD2 = d2; bestIdx = i;
      } else if (Math.abs(d2 - bestD2) < 1e-12) {
        const curLat = Number(lats[bestIdx]), curLon = Number(lons[bestIdx]);
        if (gLat64 < curLat || (gLat64 === curLat && gLon64 < curLon)) {
          bestIdx = i;
        }
      }
    }
    const gLat = Number(lats[bestIdx]), gLon = Number(lons[bestIdx]);
    const distKm = haversineKm(lf, lof, gLat, gLon);
    if (distKm > maxDistKm) {
      return [{}, { source: "train_medians_fallback", distance_km: null }];
    }
    const env = {};
    const base = bestIdx * envGrid.nCols;
    for (let j = 0; j < envGrid.nCols; j++) {
      const v = envGrid.features[base + j];
      if (Number.isFinite(v)) env[envGrid.cols[j]] = v;
    }
    const meta = {
      source: "env_grid_vn_sea",
      grid_lat: round(gLat, 5),
      grid_lon: round(gLon, 5),
      distance_km: round(distKm, 2)
    };
    if (toFinite(env.elev_m) !== null) meta.elev_m = round(env.elev_m, 1);
    if (toFinite(env.bio6) !== null) meta.bio6_c = round(env.bio6, 1);
    if (toFinite(env.bio12) !== null) meta.bio12_mm = round(env.bio12, 0);
    return [env, meta];
  }

  function rowToFloat32(row, cols, medians) {
    const arr = new Float32Array(cols.length);
    for (let j = 0; j < cols.length; j++) {
      const c = cols[j];
      let v = toFinite(row[c]);
      if (v === null) v = toFinite(medians[c]) ?? 0.0;
      arr[j] = v;
    }
    return arr;
  }

  function classifyUsdaTexture(clayPct, sandPct, siltPct, tol = 5.0) {
    const clay = toFinite(clayPct), sand = toFinite(sandPct), silt = toFinite(siltPct);
    if (clay === null || sand === null || silt === null || clay < 0 || sand < 0 || silt < 0) return "unknown";
    const total = clay + sand + silt;
    if (total <= 0 || Math.abs(total - 100) > tol) return "unknown";
    const s = 100 / total;
    const c = clay * s, sa = sand * s, si = silt * s;
    if (c >= 40) return si >= 40 ? "silty_clay" : (sa > 45 ? "sandy_clay" : "clay");
    if (c >= 35) return sa > 45 ? "sandy_clay" : (sa > 20 ? "clay_loam" : "silty_clay_loam");
    if (c >= 27) return sa > 45 ? "sandy_clay_loam" : (sa > 20 ? "clay_loam" : "silty_clay_loam");
    if (c >= 20) return si >= 50 ? "silt_loam" : (si >= 28 ? "loam" : "sandy_clay_loam");
    if (c >= 12) {
      if (si >= 50) return "silt_loam";
      if (si + 2 * c < 30) return "loamy_sand";
      return sa > 52 ? "sandy_loam" : "loam";
    }
    if (c >= 7) {
      if (si >= 80) return "silt";
      if (si >= 50) return "silt_loam";
      if (si + 1.5 * c < 15) return "sand";
      if (si + 2 * c < 30) return "loamy_sand";
      return sa > 52 ? "sandy_loam" : "loam";
    }
    if (si >= 80) return "silt";
    if (si >= 50) return "silt_loam";
    if (si + 1.5 * c < 15) return "sand";
    if (si + 2 * c < 30) return "loamy_sand";
    return "sandy_loam";
  }

  function percentile(sorted, p) {
    if (sorted.length === 1) return sorted[0];
    const idx = (p / 100) * (sorted.length - 1);
    const lo = Math.floor(idx), hi = Math.ceil(idx);
    if (lo === hi) return sorted[lo];
    return sorted[lo] + (idx - lo) * (sorted[hi] - sorted[lo]);
  }

  function channelStats(vals) {
    const f = vals.filter(Number.isFinite);
    if (!f.length) return [0, 0, 0, 0, 1];
    const sorted = f.slice().sort((a, b) => a - b);
    const med = percentile(sorted, 50);
    const mean = f.reduce((a, b) => a + b, 0) / f.length;
    let std = Math.sqrt(f.reduce((a, b) => a + (b - mean) ** 2, 0) / f.length);
    if (std < 1e-12) std = 0;
    let iqr = percentile(sorted, 75) - percentile(sorted, 25);
    if (iqr < 1e-12) iqr = 0;
    let drift = f.length >= 2 ? f[f.length - 1] - f[0] : 0;
    if (Math.abs(drift) < 1e-12) drift = 0;
    const counts = new Map();
    let maxC = 0;
    for (const v of f) {
      const k = Math.round(v * 10000);
      const c = (counts.get(k) || 0) + 1;
      counts.set(k, c);
      if (c > maxC) maxC = c;
    }
    return [med, std, iqr, drift, maxC / f.length];
  }

  function extractBatchFeatures(rawSamples) {
    const n = rawSamples.length;
    const moist = [], temp = [], ec = [], ph = [];
    for (const s of rawSamples) {
      moist.push(toFinite(s.moisture ?? s.soil_moisture ?? s.vwc) ?? NaN);
      temp.push(toFinite(s.temperature ?? s.temp) ?? NaN);
      ec.push(toFinite(s.ec_us ?? s.ec) ?? NaN);
      ph.push(toFinite(s.ph_raw ?? s.ph) ?? NaN);
    }
    const [mMed, mStd, mIqr, mDrift, mRep] = channelStats(moist);
    const [tMed, tStd] = channelStats(temp);
    const [eMed, eStd, eIqr, eDrift, eRep] = channelStats(ec);
    const [pMed, pStd, , pDrift] = channelStats(ph);
    const zeroVar = [mStd, tStd, eStd, pStd].filter((v) => v === 0).length;
    return {
      moisture_med: mMed, temp_med: tMed, ec_med: eMed, ph_med: pMed,
      moisture_std: mStd, temp_std: tStd, ec_std: eStd, ph_std: pStd,
      moisture_iqr: mIqr, ec_iqr: eIqr,
      moisture_drift: mDrift, ec_drift: eDrift, ph_drift: pDrift,
      max_repeat_ratio_moist: mRep, max_repeat_ratio_ec: eRep,
      zero_var_channels: zeroVar,
      ec_log: Math.log1p(Math.max(0, eMed)),
      ec_per_moisture: eMed / Math.max(mMed, 1.0),
      moist_sat_margin: 100.0 - mMed,
      window_size: n
    };
  }

  function interp1d(x, xp, fp) {
    const n = xp.length;
    if (x <= xp[0]) return fp[0];
    if (x >= xp[n - 1]) return fp[n - 1];
    let lo = 0, hi = n - 1;
    while (hi - lo > 1) {
      const mid = (lo + hi) >> 1;
      if (xp[mid] <= x) lo = mid; else hi = mid;
    }
    const dx = xp[hi] - xp[lo];
    if (dx <= 0) return fp[lo];
    return fp[lo] + ((x - xp[lo]) / dx) * (fp[hi] - fp[lo]);
  }

  function transformSqiRow(row, sqiModel) {
    const cols = sqiModel.feature_cols;
    let raw = 0;
    for (let j = 0; j < cols.length; j++) {
      const c = cols[j];
      const v = toFinite(row[c]) ?? Number(sqiModel.train_medians[c]);
      const mean = Number(sqiModel.train_means[c]);
      const stdRaw = Number(sqiModel.train_stds[c]);
      const std = Number.isFinite(stdRaw) && stdRaw > 1e-12 ? stdRaw : 1.0;
      raw += ((v - mean) / std) * Number(sqiModel.composite_weights[j]);
    }
    const qv = sqiModel.quantile_values;
    const qp = sqiModel.quantile_probs;
    if (!qv.length || qv[qv.length - 1] - qv[0] <= 1e-12) return 50.0;
    const pRight = interp1d(raw, qv, qp);
    const negQv = qv.slice().reverse().map((v) => -v);
    const revQp = qp.slice().reverse();
    const pLeft = interp1d(-raw, negQv, revQp);
    const score = 0.5 * (pLeft + pRight) * 100.0;
    return Number.isFinite(score) ? clip(score, 0, 100) : 50.0;
  }

  function checkHardwareError(moisture, temperature, ec, ph, n, p, k) {
    const faults = [];
    for (const [label, val] of [
      ["Độ ẩm (moisture)", moisture], ["Nhiệt độ (temperature)", temperature],
      ["Độ dẫn điện (ec)", ec], ["Độ pH (ph)", ph]
    ]) {
      if (toFinite(val) === null) faults.push(`${label} có giá trị không hữu hạn (NaN/Infinity)`);
    }
    for (const [label, val] of [["Đạm (N)", n], ["Lân (P)", p], ["Kali (K)", k]]) {
      if (val !== null && val !== undefined && toFinite(val) === null) {
        faults.push(`${label} có giá trị không hữu hạn (NaN/Infinity)`);
      }
    }
    if (faults.length) {
      return {
        is_hardware_error: true, status: "HARDWARE_ERROR", fault_reasons: faults,
        message: "Phát hiện giá trị cảm biến không hợp lệ (NaN/Infinity). Dữ liệu không đủ điều kiện phân tích AI."
      };
    }
    if (temperature < 0.0 || temperature > 55.0) {
      faults.push(`Nhiệt độ đất ngoài biên vật lý nông nghiệp (${temperature}°C; hợp lệ 0–55°C)`);
    }
    if (ec > 8000.0) {
      faults.push(`Độ dẫn điện EC ngoài biên vật lý đất canh tác (${ec} > 8000 µS/cm)`);
    }
    if (ph < 2.5 || ph > 10.5) {
      faults.push(`Độ pH ngoài biên vật lý đất nông nghiệp (${ph}; hợp lệ 2.5–10.5)`);
    }
    if (moisture < 5.0) {
      faults.push(`Độ ẩm đất thấp bất thường hoặc chưa cắm que (${moisture}% < 5%)`);
    }
    const allZeroNpk = n !== null && p !== null && k !== null && Number(n) === 0 && Number(p) === 0 && Number(k) === 0;
    if (ec === 0 && (allZeroNpk || ph === 0)) {
      faults.push("Chỉ số EC và tín hiệu đầu dò đều bằng 0 (nghi ngờ đứt cáp RS485 hoặc mất nguồn)");
    }
    if (faults.length) {
      return {
        is_hardware_error: true, status: "HARDWARE_ERROR", fault_reasons: faults,
        message: "Phát hiện lỗi phần cứng / cảm biến RS485. Dữ liệu không đủ điều kiện phân tích AI."
      };
    }
    return null;
  }

  function runSensorGuard(rawSamples) {
    const sgMeta = MANIFEST.soil_meta.sensor_guard;
    const classes = sgMeta.classes;
    const featRow = extractBatchFeatures(rawSamples);
    const x = rowToFloat32(featRow, sgMeta.feature_cols || BATCH_FEATURE_COLS, sgMeta.train_medians || {});
    const probs = predictBooster(boosters.sensor_guard, x);
    let bestIdx = 0;
    const probMap = {};
    for (let i = 0; i < classes.length; i++) {
      probMap[classes[i]] = round(probs[i], 6);
      if (probs[i] > probs[bestIdx]) bestIdx = i;
    }
    const status = classes[bestIdx];
    const windowSize = Math.max(1, Math.round(featRow.window_size));
    return {
      status,
      is_valid_soil: status === "VALID_SOIL",
      confidence: round(probs[bestIdx], 6),
      probabilities: probMap,
      window_size: windowSize,
      is_single_sample_fallback: windowSize === 1,
      batch_medians: {
        moisture_med: round(featRow.moisture_med, 4),
        temp_med: round(featRow.temp_med, 4),
        ec_med: round(featRow.ec_med, 4),
        ph_med: round(featRow.ph_med, 4)
      },
      model_version: MANIFEST.soil_meta.model_version
    };
  }

  function normalizeTextureToken(raw) {
    return String(raw ?? "")
      .trim()
      .replace(/đ/g, "d")
      .replace(/Đ/g, "d")
      .normalize("NFD")
      .replace(/[\u0300-\u036f]/g, "")
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, " ")
      .trim();
  }

  let textureAliasIndex = null;
  function resolveSoilTexturePreset(override) {
    if (override === null || override === undefined) return null;
    const token = normalizeTextureToken(override);
    if (!token) return null;
    const presets = (MANIFEST.stage_profiles && MANIFEST.stage_profiles.soil_texture_presets) || {};
    if (!textureAliasIndex) {
      textureAliasIndex = {};
      for (const [pid, pdata] of Object.entries(presets)) {
        textureAliasIndex[normalizeTextureToken(pid)] = pid;
        if (pdata.label_vi) textureAliasIndex[normalizeTextureToken(pdata.label_vi)] = pid;
        for (const al of (pdata.aliases || [])) {
          textureAliasIndex[normalizeTextureToken(al)] = pid;
        }
      }
    }
    const matchedId = textureAliasIndex[token];
    if (!matchedId || !presets[matchedId]) return null;
    return [matchedId, presets[matchedId]];
  }

  function saxtonRawls2006FcWp(sandPct, clayPct, siltPct, socGkg) {
    const sand = clip(Number(sandPct), 0.0, 100.0);
    const clay = clip(Number(clayPct), 0.0, 100.0);
    const silt = clip(Number(siltPct), 0.0, 100.0);
    const total = sand + clay + silt;
    const S = total > 1e-6 ? sand / total : 0.40;
    const C = total > 1e-6 ? clay / total : 0.25;
    const om = clip(0.1724 * Number(socGkg), 0.0, 8.0);

    const t1500t = -0.024 * S + 0.487 * C + 0.006 * om + 0.005 * (S * om) - 0.013 * (C * om) + 0.068 * (S * C) + 0.031;
    const t1500 = t1500t + (0.14 * t1500t - 0.02);
    const wp = clip(100.0 * t1500, 1.0, 65.0);

    const t33t = -0.251 * S + 0.195 * C + 0.011 * om + 0.006 * (S * om) - 0.027 * (C * om) + 0.452 * (S * C) + 0.299;
    const t33 = t33t + (1.283 * t33t * t33t - 0.374 * t33t - 0.015);
    let fc = clip(100.0 * t33, 2.0, 72.0);
    if (fc < wp + 1.0) fc = wp + 1.0;
    return [fc, wp];
  }

  function predictSoilQuality(moisture, temperature, ecUs, ph, lat, lon, soilTextureOverride = null) {
    const sqMeta = MANIFEST.soil_meta.soil_quality;
    const [envVals, envMetaRaw] = lookupEnvGrid(lat, lon);
    const envMeta = { ...envMetaRaw };
    const row = {};
    for (const [k, v] of Object.entries(envVals)) {
      row[k] = v;
      if (SOILGRIDS_ALIAS_MAP[k]) row[SOILGRIDS_ALIAS_MAP[k]] = v;
    }
    const resolvedPreset = resolveSoilTexturePreset(soilTextureOverride);
    if (resolvedPreset) {
      const [presetId, preset] = resolvedPreset;
      row.sand_pct = Number(preset.sand_pct);
      row.clay_pct = Number(preset.clay_pct);
      row.silt_pct = Number(preset.silt_pct);
      row.bdod_gcm3 = Number(preset.bdod_gcm3);
      const curSoc = toFinite(row.soc_gkg);
      const socCap = toFinite(preset.soc_max_gkg);
      if (curSoc !== null && socCap !== null) row.soc_gkg = Math.min(curSoc, socCap);
      else if (preset.soc_gkg != null) row.soc_gkg = Number(preset.soc_gkg);
      const curCec = toFinite(row.cec_cmolkg);
      const cecCap = toFinite(preset.cec_max_cmolkg);
      if (curCec !== null && cecCap !== null) row.cec_cmolkg = Math.min(curCec, cecCap);
      else if (preset.cec_cmolkg != null) row.cec_cmolkg = Number(preset.cec_cmolkg);
      envMeta.texture_source = "field_override";
      envMeta.soil_texture_override = presetId;
    }
    row.ph_h2o = ph;
    row.ec_dsm = ecUs / 1000.0;
    row.moisture_pct = moisture;

    const usda = classifyUsdaTexture(row.clay_pct, row.sand_pct, row.silt_pct);
    const usdaVi = USDA_TEXTURE_VI[usda] || USDA_TEXTURE_VI.unknown;

    const xFcBase = rowToFloat32(row, sqMeta.pedotransfer_feature_cols, sqMeta.pedotransfer_fc_train_medians);
    const xWpBase = rowToFloat32(row, sqMeta.pedotransfer_feature_cols, sqMeta.pedotransfer_wp_train_medians);
    let xFc = xFcBase, xWp = xWpBase;
    if (sqMeta.pedotransfer_mode === "sr06_prior_monotonic_8f") {
      const [srFc] = saxtonRawls2006FcWp(xFcBase[1], xFcBase[0], xFcBase[2], xFcBase[3]);
      const [, srWp] = saxtonRawls2006FcWp(xWpBase[1], xWpBase[0], xWpBase[2], xWpBase[3]);
      xFc = new Float32Array(xFcBase.length + 1);
      xFc.set(xFcBase, 0); xFc[xFcBase.length] = srFc;
      xWp = new Float32Array(xWpBase.length + 1);
      xWp.set(xWpBase, 0); xWp[xWpBase.length] = srWp;
    }
    const fcRaw = predictBooster(boosters.pedotransfer_fc, xFc)[0];
    const wpRaw = predictBooster(boosters.pedotransfer_wp, xWp)[0];

    let wpVal = clip(Number.isFinite(wpRaw) ? wpRaw : 15.0, 1.0, 74.0);
    let fcVal = clip(Number.isFinite(fcRaw) ? fcRaw : 30.0, 1.0, 75.0);
    if (fcVal < wpVal + 1.0) {
      if (wpVal + 1.0 <= 75.0) fcVal = wpVal + 1.0;
      else { fcVal = 75.0; wpVal = 74.0; }
    }
    const awcVal = fcVal - wpVal;
    const madpVal = wpVal + 0.5 * awcVal;
    let mStatus = "OPTIMAL";
    if (moisture < wpVal) mStatus = "DROUGHT_STRESS";
    else if (moisture < madpVal) mStatus = "WATER_DEFICIT";
    else if (moisture > fcVal) mStatus = "EXCESS_WET";

    const xField = rowToFloat32(row, sqMeta.sqi_field_feature_cols, sqMeta.sqi_field_train_medians);
    const sqiFieldRaw = predictBooster(boosters.sqi_field, xField)[0];
    let sqiScore, sqiFieldPred;
    if (sqMeta.sqi_model && sqMeta.sqi_model.method === "smaf_nonlinear_xgb_v2") {
      sqiFieldPred = clip(Number.isFinite(sqiFieldRaw) ? sqiFieldRaw : 50.0, 0.0, 100.0);
      sqiScore = sqiFieldPred;
    } else {
      const rowForSqi = { ...row, fc_vol_pct: fcVal, wp_vol_pct: wpVal };
      sqiScore = transformSqiRow(rowForSqi, sqMeta.sqi_model);
      sqiFieldPred = clip(Number.isFinite(sqiFieldRaw) ? sqiFieldRaw : sqiScore, 0.0, 100.0);
    }

    const [c0, c1] = sqMeta.sqi_tier_cutoffs;
    const sqiTier = classifySqiTier(sqiScore, c0, c1).sqi_tier;

    // Native exact TreeSHAP
    const contribs = treeShapContribs(boosters.sqi_field, xField, sqMeta.sqi_field_feature_cols.length);
    const shapAttrs = sqMeta.sqi_field_feature_cols.map((f, idx) => ({
      feature: f,
      name_vi: SQI_FEATURE_NAMES_VI[f] || f,
      shap_value: round(contribs[idx], 4),
      direction: contribs[idx] >= 0 ? "Tích cực (nâng chỉ số SQI)" : "Tiêu cực (kéo giảm chỉ số SQI)",
      impact_weight: round(Math.abs(contribs[idx]), 4)
    })).sort((a, b) => b.impact_weight - a.impact_weight);

    return {
      usda_texture: usda, usda_texture_vi: usdaVi,
      fc_vol_pct: round(fcVal, 2), wp_vol_pct: round(wpVal, 2),
      awc_vol_pct: round(awcVal, 2), madp_vol_pct: round(madpVal, 2),
      moisture_status: mStatus, moisture_status_vi: MOISTURE_STATUS_VI[mStatus],
      sqi_score: round(sqiScore, 2), sqi_field_pred: round(sqiFieldPred, 2), sqi_tier: sqiTier,
      bdod_gcm3: round(toFinite(row.bdod_gcm3) ?? sqMeta.sqi_field_train_medians.bdod_gcm3, 3),
      soc_gkg: round(toFinite(row.soc_gkg) ?? sqMeta.sqi_field_train_medians.soc_gkg, 2),
      cec_cmolkg: round(toFinite(row.cec_cmolkg) ?? sqMeta.sqi_field_train_medians.cec_cmolkg, 2),
      env_context: envMeta,
      shap_attributions: shapAttrs,
      model_version: MANIFEST.soil_meta.model_version
    };
  }

  function scoreOneCrop(cid, xArr) {
    const meta = cropMetaById[cid];
    const b = cropBoosters[cid];
    const prob = b ? clip(predictBooster(b, xArr)[0], 0, 1) : Number(meta.fallback_prob || 0);
    const prior = Number(meta.train_prior || meta.fallback_prob || 0);
    let suitability;
    if (MANIFEST.crop_meta.suitability_formula === "exact_bayes_clamped") {
      const pC = clip(prob, 1e-4, 0.999);
      const piC = clip(prior, 0.01, 0.95);
      const num = pC * (1.0 - piC);
      const denom = num + (1.0 - pC) * piC;
      suitability = denom > 0 ? num / denom : 0;
    } else {
      const denom = prob + prior;
      suitability = denom > 0 ? prob / denom : 0;
    }
    const lift = prob / Math.max(prior, 1e-4);
    const riskTier = meta.risk_tier || "staple_mid_cycle";
    const thr = Number((MANIFEST.crop_meta.group_suitability_thresholds || {})[riskTier] ?? 0.65);
    let recTier = "LOW_SUITABILITY", tierVi = "Cần cải tạo đất thêm";
    if (suitability >= Math.min(0.95, thr + 0.10)) { recTier = "HIGH_SUITABILITY"; tierVi = "Phù hợp rất tốt"; }
    else if (suitability >= thr) { recTier = "MODERATE_SUITABILITY"; tierVi = "Phù hợp mức khá"; }
    const margin = suitability - thr;
    return {
      crop_en: cid, crop_vi: meta.name_vi, crop_id: cid, group: meta.group,
      probability: round(prob, 6), confidence_percent: round(suitability * 100, 1),
      suitability_score: round(suitability, 6), ecological_raw_score: round(suitability, 6),
      ecological_lift: round(lift, 4),
      prior: round(prior, 6), risk_tier: riskTier, suitability_threshold: round(thr, 4),
      suitability_margin: round(margin, 4),
      recommended: suitability >= thr, recommendation_tier: recTier, tier_label_vi: tierVi,
      label_source: meta.label_source
    };
  }

  const DEFAULT_CROP_TRAITS = {
    water_regime: "upland_well_drained",
    harvest_organ: "sweet_fruit",
    ph_group: "neutral_slight_acid",
    plant_form: "woody_perennial",
    waterlogging_sensitive: false,
    cold_sensitive: false,
    upland_hill_crop: false
  };
  const FAILED_METRIC_LABELS_VI = {
    moisture_paw: "độ ẩm đất",
    ph: "độ chua pH",
    ec: "độ mặn / EC",
    temperature: "nhiệt độ tầng rễ",
    npk_balance: "dinh dưỡng N-P-K"
  };

  function resolveCropTraits(cropId) {
    const sp = MANIFEST.stage_profiles;
    const cropCfg = (cropId && sp.crop_overrides[cropId]) ? sp.crop_overrides[cropId] : {};
    return { ...DEFAULT_CROP_TRAITS, ...(cropCfg.traits || {}) };
  }

  function kbMatches(item, ctx) {
    const reqs = item.requires || {};
    for (const [k, allowed] of Object.entries(reqs)) {
      if (!allowed.includes(ctx[k])) return false;
    }
    const forb = item.forbidden || {};
    for (const [k, blocked] of Object.entries(forb)) {
      if (blocked.includes(ctx[k])) return false;
    }
    return true;
  }

  function selectIntervention(intent, ctx) {
    const invMap = MANIFEST.stage_profiles.interventions || {};
    for (const [key, item] of Object.entries(invMap)) {
      if (item.intent !== intent) continue;
      if (!kbMatches(item, ctx)) continue;
      return { id: key, ...item };
    }
    return null;
  }

  function formatIvTemplate(tpl, vars) {
    return String(tpl || "").replace(/\{(\w+)(?::\.(\d+)f)?\}/g, (_, k, dec) => {
      const v = vars[k];
      if (dec !== undefined) {
        const d = Number(dec);
        const r = round(Number(v), d);
        return (r === 0 ? 0 : r).toFixed(d);
      }
      return String(v ?? "");
    });
  }

  function renderIntervention(intent, ctx, vars, severity = null) {
    const iv = selectIntervention(intent, ctx);
    if (!iv) return null;
    const tKey = severity ? `title_${severity}_vi` : "title_vi";
    const dKey = severity ? `detail_${severity}_vi` : "detail_vi";
    return {
      id: iv.id,
      category: iv.category || "stage_care",
      priority: iv.priority || "THEO_DOI",
      priority_vi: iv.priority_vi || "Theo dõi",
      title: formatIvTemplate(iv[tKey], vars),
      detail: formatIvTemplate(iv[dKey], vars)
    };
  }

  function selectAdvisoryTemplate(ctx, intent = "target_crop_advisory") {
    const list = MANIFEST.stage_profiles.advisory_templates || [];
    for (const item of list) {
      if (item.intent !== intent) continue;
      if (!kbMatches(item, ctx)) continue;
      return item;
    }
    return null;
  }

  function renderAdvisory(ctx, vars, intent = "target_crop_advisory") {
    const tpl = selectAdvisoryTemplate(ctx, intent);
    if (!tpl) return "";
    return formatIvTemplate(tpl.template_vi, vars);
  }

  function scoreAllCrops(lat, lon, phOverride) {
    const [envVals] = lookupEnvGrid(lat, lon);
    const row = { ...envVals };
    if (toFinite(phOverride) !== null) row.soil_ph = phOverride;
    const x = rowToFloat32(row, MANIFEST.crop_meta.feature_cols, MANIFEST.crop_meta.train_medians);
    const all = MANIFEST.crop_meta.crops.map((c) => scoreOneCrop(c.crop_id, x));
    all.sort((a, b) =>
      (b.suitability_score - a.suitability_score) ||
      (b.ecological_lift - a.ecological_lift) ||
      (b.probability - a.probability) ||
      a.crop_id.localeCompare(b.crop_id)
    );
    return all;
  }

  function resolveVnSoilSubregion(lat, lon, elevM, ph, ec) {
    const latF = toFinite(lat), lonF = toFinite(lon);
    if (latF === null || lonF === null) return null;
    const elevF = toFinite(elevM);
    const regs = MANIFEST.stage_profiles.vn_soil_subregions || [];
    for (const reg of regs) {
      if (!(Number(reg.lat_min) <= latF && latF <= Number(reg.lat_max))) continue;
      if (!(Number(reg.lon_min) <= lonF && lonF <= Number(reg.lon_max))) continue;
      if (reg.elev_min != null && (elevF === null || elevF < Number(reg.elev_min))) continue;
      if (reg.elev_max != null && (elevF === null || elevF > Number(reg.elev_max))) continue;
      if (reg.ph_max != null && ph > Number(reg.ph_max)) continue;
      if (reg.ec_min != null && ec < Number(reg.ec_min)) continue;
      return reg;
    }
    return null;
  }

  function resolveHealthLabelVi(healthCode, riskLevel, npkLocked, lockCodes, isSgAnomaly) {
    if (isSgAnomaly) return "Tín hiệu cảm biến bất thường – Cần kiểm tra & đo lại";
    if (healthCode === "KEM" && (riskLevel === "HIGH" || riskLevel === "CRITICAL" || npkLocked)) {
      return "Đất gặp rủi ro nghiêm trọng – Cần xử lý khẩn";
    }
    if (npkLocked) {
      if ((lockCodes || []).length >= 2) return "Đất gặp đa rủi ro – Tạm khóa bón phân NPK";
      if ((lockCodes || []).includes("DROUGHT_BELOW_WP")) return "Đất đang hạn dưới điểm héo – Tạm khóa bón phân NPK";
      if ((lockCodes || []).includes("SALINITY_EXCESS")) return "Đất nhiễm mặn cao – Tạm khóa bón phân NPK";
      if ((lockCodes || []).includes("ACID_TOXICITY")) return "Đất chua nặng – Tạm khóa NPK, ưu tiên bón vôi";
      return "Đất đang có rủi ro – Tạm khóa bón phân NPK";
    }
    if (riskLevel === "HIGH" || riskLevel === "CRITICAL") {
      if (healthCode === "TOT") return "Nền đất tốt nhưng đang có rủi ro cấp tính – Cần xử lý ngay";
      return "Đất trung bình – Đang có rủi ro cấp tính cần xử lý";
    }
    return V2_HEALTH_LABELS_VI[healthCode] || V2_HEALTH_LABELS_VI.TRUNG_BINH;
  }

  function buildMeasurementMetadataAndAdvisory(moisture, ec, hydraulics, npkIsLabVerified, isSgAnomaly) {
    const envCtx = hydraulics?.env_context || {};
    const wp = Number(hydraulics?.wp_vol_pct ?? 18.0);
    const texSource = String(envCtx.texture_source || "soilgrids_0p05");
    const texOverride = envCtx.soil_texture_override ?? null;
    const isDryEcArtifact = (moisture < Math.max(15.0, wp)) && (ec > 0 && ec < 200.0);

    const metadata = {
      sensor_in_situ: {
        source: "rs485_7in1_probe",
        vwc_note_vi: "Độ ẩm thể tích (VWC %) đo bằng đầu dò điện môi tại chỗ (chưa hiệu chuẩn riêng từng loại đất).",
        ec_scale: "in_situ_bulk_ec_conservative_proxy",
        ec_note_vi: "Đầu dò đo Bulk EC (ECb) tại chỗ, khác ECe dịch chiết bão hòa phòng Lab (thường ECe ≈ 1.5–2.5 × ECb quanh ẩm độ FC); ngưỡng Tầng 3 là thang đại diện bảo thủ cho cảm biến thực địa.",
        ph_note_vi: "pH đầu dò tiếp xúc tại chỗ (khác pH KCl/CaCl2 phòng thí nghiệm).",
        temp_note_vi: "Nhiệt độ đầu dò tại điểm cắm tầng rễ (khác nhiệt độ khí hậu vùng).",
        npk_reliability: npkIsLabVerified ? "lab_verified" : "rs485_ec_interpolated_low_accuracy",
        dry_soil_ec_artifact_risk: Boolean(isDryEcArtifact)
      },
      map_priors: {
        source: String(envCtx.source || "train_medians_fallback"),
        grid_resolution_deg: 0.05,
        distance_km: envCtx.distance_km ?? null,
        texture_source: texSource,
        soil_texture_override: texOverride,
        note_vi: "Cơ giới đất (cát/thịt/sét), SOC, CEC, BDOD và cao độ lấy từ lưới tham chiếu SoilGrids/WorldClim cấp vùng (có thể ghi đè qua soil_texture_override)."
      },
      lab_verified: {
        npk_is_lab_verified: Boolean(npkIsLabVerified),
        soil_texture_overridden: Boolean(texOverride)
      }
    };

    let advisory;
    if (isSgAnomaly) {
      advisory = "Độ tin cậy chuỗi đo đang thấp do Model 2A cảnh báo bất thường đầu dò — cần kiểm tra cảm biến và đo lại nhiều điểm trước khi ra quyết định tưới/bón.";
    } else if (isDryEcArtifact) {
      advisory = "Đất đang khô dưới điểm héo nên Bulk EC có thể tụt ảo và nền đất dùng tham chiếu cấp vùng"
        + (texOverride ? ` (đã ghi đè ${texOverride})` : "")
        + "; hãy xác minh cơ giới đất thực tế và đo đối chiếu lại trước–sau tưới.";
    } else if (texOverride) {
      advisory = `Đã áp dụng loại đất thực địa (${texOverride}); khuyến nghị theo dõi chuỗi đo lặp lại trước–sau tưới để hiệu chuẩn quyết định bón phân thay vì chỉ dựa trên 1 điểm đo đơn lẻ.`;
    } else {
      advisory = "FC/WP và nền hữu cơ đang dùng lưới tham chiếu SoilGrids cấp vùng (0.05°); nên chọn đúng loại đất thực địa (nếu biết) và theo dõi xu hướng trước–sau tưới thay vì dựa trên 1 điểm đo đơn lẻ.";
    }
    return [metadata, advisory];
  }

  function applyPhysiologicalPostFilter(allScored, ec, ph, envContext = null) {
    const envC = envContext || {};
    const elevM = toFinite(envC.elev_m);
    const bio6C = toFinite(envC.bio6_c);
    const bio12Mm = toFinite(envC.bio12_mm);

    const adjusted = allScored.map((item) => {
      const cid = item.crop_id;
      const rawScore = Number(item.ecological_raw_score ?? item.suitability_score);
      const prof = resolveStageProfile(cid, "vegetative");
      const traits = prof.traits || DEFAULT_CROP_TRAITS;
      const cPhMin = prof.ph_min, cPhMax = prof.ph_max;
      const cEcWarn = prof.ec_warn_us, cEcMax = prof.ec_max_us;

      let phFactor = 1.0;
      if (ph < cPhMin || ph > cPhMax) {
        const distPh = ph < cPhMin ? (cPhMin - ph) : (ph - cPhMax);
        phFactor = Math.max(0.25, 1.0 - 0.28 * distPh);
      }
      let ecFactor = 1.0;
      if (ec > cEcWarn && ec <= cEcMax) {
        ecFactor = 1.0 - 0.28 * ((ec - cEcWarn) / Math.max(cEcMax - cEcWarn, 1.0));
      } else if (ec > cEcMax) {
        ecFactor = Math.max(0.20, 0.72 - 0.45 * ((ec - cEcMax) / Math.max(cEcMax, 500.0)));
      }

      let topoFactor = 1.0;
      if (elevM !== null && (bio12Mm === null || bio12Mm >= 1200.0)) {
        const elevF = Math.max(0.0, elevM);
        if (traits.upland_hill_crop) {
          if (elevF <= 15.0) {
            topoFactor = 0.45 + 0.25 * (elevF / 15.0);
          } else if (elevF < 50.0) {
            topoFactor = 0.70 + 0.30 * ((elevF - 15.0) / 35.0);
          }
        } else if (traits.waterlogging_sensitive && elevF <= 15.0) {
          topoFactor = traits.harvest_organ !== "sweet_fruit"
            ? (0.45 + 0.55 * (elevF / 15.0))
            : (0.55 + 0.45 * (elevF / 15.0));
        }
      }
      let coldFactor = 1.0;
      if (traits.cold_sensitive && bio6C !== null && bio6C < 15.0) {
        coldFactor = Math.max(0.35, 1.0 - 0.14 * (15.0 - bio6C));
      }

      const physFactor = phFactor * ecFactor * topoFactor * coldFactor;
      const adjScore = clip(rawScore * physFactor, 0.0, 1.0);
      const thr = Number(item.suitability_threshold);
      let recTier = "LOW_SUITABILITY", tierVi = "Cần cải tạo đất thêm";
      if (adjScore >= Math.min(0.95, thr + 0.10)) { recTier = "HIGH_SUITABILITY"; tierVi = "Phù hợp rất tốt"; }
      else if (adjScore >= thr) { recTier = "MODERATE_SUITABILITY"; tierVi = "Phù hợp mức khá"; }
      const recommended = adjScore >= thr;
      const margin = adjScore - thr;

      return {
        ...item,
        ecological_raw_score: round(rawScore, 6),
        suitability_score: round(adjScore, 6),
        confidence_percent: round(adjScore * 100.0, 1),
        suitability_margin: round(margin, 4),
        recommended,
        recommendation_tier: recTier,
        tier_label_vi: tierVi,
        physiological_factor: round(physFactor, 4),
        _sortAdj: adjScore
      };
    });

    adjusted.sort((a, b) =>
      (b._sortAdj - a._sortAdj) ||
      (b.ecological_lift - a.ecological_lift) ||
      (b.probability - a.probability) ||
      a.crop_id.localeCompare(b.crop_id)
    );
    return adjusted.map(({ _sortAdj, ...rest }) => rest);
  }

  function buildTargetCropAdvisory(targetCrop, riskLevel, cropPrerequisiteNote, stageAnalysis = null) {
    if (!targetCrop) return null;
    const nameVi = targetCrop.crop_vi;
    const pct = Number(targetCrop.confidence_percent);
    const rawScore = Number(targetCrop.ecological_raw_score ?? targetCrop.suitability_score);
    const rawPct = round(rawScore * 100.0, 1);
    const failedLabels = ((stageAnalysis?.failed_metrics) || []).map((m) => m.label_vi).filter(Boolean);
    const failedStr = failedLabels.join(", ");
    const kbCtx = {
      ...(stageAnalysis?.crop_traits || {}),
      ...(stageAnalysis?.diagnostic_facts || {}),
      risk_level: riskLevel,
      raw_potential_band: rawScore >= 0.55 ? "HIGH" : "LOW",
      has_failed_metrics: Boolean(failedStr),
      recommendation_tier: targetCrop.recommendation_tier
    };
    const advisory = renderAdvisory(kbCtx, {
      name_vi: nameVi,
      pct,
      raw_pct: rawPct,
      risk_level: riskLevel,
      failed_str: failedStr
    });
    return { ...targetCrop, advisory_vi: advisory };
  }

  // Layer 3 Stage Agronomy Analyzer (1:1 with stage_agronomy.py)
  function resolveStageProfile(cropId, stage) {
    const sp = MANIFEST.stage_profiles;
    const cropCfg = (cropId && sp.crop_overrides[cropId]) ? sp.crop_overrides[cropId] : {};
    const groupName = cropCfg.group_default || "perennial_fruit_tree";
    const groupCfg = sp.group_defaults[groupName] || sp.group_defaults.perennial_fruit_tree;
    const base = groupCfg.stages[stage] || groupCfg.stages.vegetative;
    const ov = (cropCfg.stage_overrides && cropCfg.stage_overrides[stage]) || {};
    const ecScale = Number(cropCfg.ec_scale ?? 1.0);
    const ecWarn = Math.round(Number(ov.ec_warn_us ?? base.ec_warn_us) * ecScale);
    let ecMax = Math.round(Number(ov.ec_max_us ?? base.ec_max_us) * ecScale);
    if (ecMax <= ecWarn) ecMax = ecWarn + 300;
    return {
      crop_id: cropId || null,
      crop_vi: cropCfg.name_vi || cropId || "Đất trống",
      growth_stage: stage,
      paw_min_pct: Number(ov.paw_min_pct ?? base.paw_min_pct),
      paw_max_pct: Number(ov.paw_max_pct ?? base.paw_max_pct),
      allow_saturated_moisture: Boolean(ov.allow_saturated_moisture ?? base.allow_saturated_moisture ?? false),
      ph_min: Number(ov.ph_min ?? cropCfg.ph_min ?? groupCfg.ph_min),
      ph_max: Number(ov.ph_max ?? cropCfg.ph_max ?? groupCfg.ph_max),
      ec_warn_us: ecWarn, ec_max_us: ecMax,
      temp_min: Number(ov.temp_min ?? cropCfg.temp_min ?? groupCfg.temp_min),
      temp_max: Number(ov.temp_max ?? cropCfg.temp_max ?? groupCfg.temp_max),
      npk_focus: String(ov.npk_focus ?? base.npk_focus),
      high_n_risk: Boolean(ov.high_n_risk ?? base.high_n_risk ?? false),
      n_max_mgkg: (ov.n_max_mgkg ?? base.n_max_mgkg) != null ? Number(ov.n_max_mgkg ?? base.n_max_mgkg) : null,
      care_focus_vi: String(ov.care_focus_vi ?? base.care_focus_vi),
      traits: resolveCropTraits(cropId)
    };
  }

  function suggestStageByDays(cropId, curStage, days) {
    if (!cropId || days === null || days === undefined || days < 0) return null;
    const cropCfg = MANIFEST.stage_profiles.crop_overrides[cropId];
    if (!cropCfg || !Array.isArray(cropCfg.stage_day_windows)) return null;
    let matched = null;
    for (const w of cropCfg.stage_day_windows) {
      if (days >= w.min_day && days <= w.max_day) { matched = w.stage; break; }
    }
    if (!matched) {
      const last = cropCfg.stage_day_windows[cropCfg.stage_day_windows.length - 1];
      if (days > last.max_day) matched = last.stage;
      else return null;
    }
    if (matched === curStage) return null;
    if ((stageMetaById[matched]?.order || 0) <= (stageMetaById[curStage]?.order || 0)) return null;
    const nextMeta = stageMetaById[matched];
    return {
      suggested_stage: matched,
      suggested_stage_vi: nextMeta.label_vi,
      days_since_planting: days,
      note_vi: `${cropCfg.name_vi} đã trồng khoảng ${days} ngày — thường bước sang giai đoạn «${nextMeta.label_vi}». Bạn kiểm tra thực tế ngoài vườn rồi bấm chuyển giai đoạn nếu phù hợp.`
    };
  }

  function checkPlantingYearConflict(cropId, curStage, plantingYear, currentYear) {
    if (plantingYear === null || plantingYear === undefined) return [null, null, null];
    const curYr = currentYear != null ? Number(currentYear) : new Date().getFullYear();
    const ageYears = Math.max(0, curYr - Number(plantingYear));
    const cid = cropId ? String(cropId).trim() : "";
    if (!cid || !(cid in MIN_BEARING_YEARS_PERENNIAL)) return [ageYears, null, null];
    const minBearing = MIN_BEARING_YEARS_PERENNIAL[cid];
    if (ageYears < minBearing && (curStage === "flowering" || curStage === "fruiting")) {
      const cropCfg = MANIFEST.stage_profiles.crop_overrides[cid] || {};
      const cropVi = cropCfg.name_vi || cid;
      const curStageVi = (stageMetaById[curStage] || {}).label_vi || curStage;
      const sugStage = ageYears <= 1 ? "seedling" : "vegetative";
      const sugStageVi = (stageMetaById[sugStage] || {}).label_vi || sugStage;
      const noteVi = `Cảnh báo lệch tuổi cây: ${cropVi} trồng năm ${plantingYear} (mới ${ageYears} năm tuổi) chưa vào tuổi kinh doanh (thường từ năm thứ ${minBearing}). Áp dụng chế độ siết nước/hãm đạm của giai đoạn «${curStageVi}» có thể làm suy cây con — gợi ý chuyển sang giai đoạn «${sugStageVi}».`;
      const warningVi = `Xung đột tuổi cây: ${cropVi} mới ${ageYears} năm tuổi (trồng năm ${plantingYear}, tuổi kinh doanh từ năm thứ ${minBearing}) nhưng đang chọn «${curStageVi}» — tránh siết nước/hãm đạm làm suy cây con, nên chuyển sang «${sugStageVi}».`;
      return [ageYears, {
        suggested_stage: sugStage,
        suggested_stage_vi: sugStageVi,
        planting_year: Number(plantingYear),
        plant_age_years: ageYears,
        min_bearing_years: minBearing,
        conflict_type: "AGE_TOO_YOUNG_FOR_REPRODUCTIVE_STAGE",
        note_vi: noteVi
      }, warningVi];
    }
    return [ageYears, null, null];
  }

  function analyzeStage(cropId, stage, moisture, temperature, ec, ph, n, p, k, hydraulics, days, npkIsLabVerified = false, plantingYear = null, currentYear = null) {
    const stageMeta = stageMetaById[stage] || stageMetaById.vegetative;
    const prof = resolveStageProfile(cropId, stage);
    const cropVi = prof.crop_vi, stageVi = stageMeta.label_vi;
    let wp = toFinite(hydraulics?.wp_vol_pct), fc = toFinite(hydraulics?.fc_vol_pct);
    if (wp === null || fc === null || fc <= wp) { wp = 15; fc = 35; }
    const awc = Math.max(fc - wp, 1.0);
    const usdaVi = hydraulics?.usda_texture_vi || "Nền đất canh tác";
    const allowSat = prof.allow_saturated_moisture;
    const traits = { ...DEFAULT_CROP_TRAITS, ...(prof.traits || {}) };
    const waterRegime = traits.water_regime;
    const harvestOrgan = traits.harvest_organ;
    const phGroup = traits.ph_group;
    const isFloodedPaddy = waterRegime === "flooded_paddy";

    const targetMMin = round(clip(wp + (prof.paw_min_pct / 100) * awc, 5, 95), 1);
    const maxCap = allowSat ? 95.0 : Math.min(fc + 4.0, 85.0);
    const targetMMax = round(Math.min(maxCap, Math.max(targetMMin + 2.0, wp + (prof.paw_max_pct / 100) * awc)), 1);
    const pawPct = round(((moisture - wp) / awc) * 100, 1);
    const targetMoistureLabelVi = (isFloodedPaddy && allowSat)
      ? `Ngập nông / Bão hòa (≥ FC ${fc.toFixed(0)}%, mục tiêu ≥ 55–85%)`
      : `${targetMMin.toFixed(0)}–${targetMMax.toFixed(0)}% (${prof.paw_min_pct.toFixed(0)}–${prof.paw_max_pct.toFixed(0)}% AWC)`;

    // Priority Lock State (1:1 với stage_agronomy.py [Fix #8 & G3-5])
    const phAcuteMin = Math.min(5.0, round(prof.ph_min - 0.5, 2));
    const isAcidNpkLock = (ph < phAcuteMin) && (phGroup !== "acidophilic");
    const isSalinityNpkLock = (ec >= prof.ec_max_us) || (!isFloodedPaddy && ec >= 2000) || (isFloodedPaddy && ec >= 3000);
    const isDroughtNpkLock = moisture < wp;
    const npkLocked = Boolean(isAcidNpkLock || isSalinityNpkLock || isDroughtNpkLock);
    const lockCauses = [], lockTargets = [], npkLockReasonCodes = [], lockTargetShort = [];
    if (isDroughtNpkLock) {
      npkLockReasonCodes.push("DROUGHT_BELOW_WP");
      lockCauses.push(`độ ẩm dưới điểm héo (${moisture.toFixed(1)}% < WP ${wp.toFixed(1)}%) khiến rễ không hút được dinh dưỡng và dễ cháy rễ`);
      lockTargets.push(`tưới phục hồi độ ẩm lên tối thiểu ${targetMMin.toFixed(0)}%`);
      lockTargetShort.push(`khôi phục độ ẩm >= ${targetMMin.toFixed(0)}%`);
    }
    if (isAcidNpkLock) {
      npkLockReasonCodes.push("ACID_TOXICITY");
      lockCauses.push(`đất chua nặng (pH ${ph.toFixed(2)} < ${phAcuteMin.toFixed(1)}) gây ngộ độc Al³⁺ và cố định Lân`);
      lockTargets.push(`bón vôi nâng pH >= ${prof.ph_min.toFixed(1)}`);
      lockTargetShort.push(`xử lý pH >= ${prof.ph_min.toFixed(1)}`);
    }
    if (isSalinityNpkLock) {
      npkLockReasonCodes.push("SALINITY_EXCESS");
      lockCauses.push(`đất nhiễm mặn / muối hòa tan cao (EC ${ec.toFixed(0)} >= ${prof.ec_max_us.toFixed(0)} µS/cm)`);
      lockTargets.push(`rửa mặn đưa EC < ${prof.ec_warn_us.toFixed(0)} µS/cm`);
      lockTargetShort.push(`rửa mặn EC < ${prof.ec_warn_us.toFixed(0)} µS/cm`);
    }
    let npkLockReasonVi = null;
    if (lockCauses.length) {
      let causesTxt = lockCauses.join("; ");
      causesTxt = causesTxt.charAt(0).toUpperCase() + causesTxt.slice(1);
      npkLockReasonVi = `${causesTxt} — tạm khóa toàn bộ phân NPK vô cơ cho tới khi ${lockTargets.join(", ")}.`;
    }

    const checks = [], warnings = [], actions = [];
    let penalties = 0;

    // 1. Moisture PAW (1:1 exact strings with stage_agronomy.py via Structured KB + ±0.3% boundary tolerance + soil-relative waterlogging)
    const moistureTol = 0.3;
    let mStatus = "OPTIMAL", mNote = "";
    if (moisture < wp) {
      mStatus = "RISK"; penalties += 32;
      mNote = `Độ ẩm ${moisture.toFixed(1)}% đang thấp hơn điểm héo (${wp.toFixed(1)}%) của nền ${usdaVi.toLowerCase()} — cây ${cropVi} ở giai đoạn ${stageVi.toLowerCase()} bị stress hạn nặng.`;
      warnings.push(`Thiếu nước nghiêm trọng cho ${cropVi} (${stageVi}): độ ẩm ${moisture.toFixed(1)}% < WP ${wp.toFixed(1)}%.`);
      const drStep = renderIntervention("drought", { ...traits, scope: "stage", moisture_condition: "DROUGHT_BELOW_WP" }, {
        moisture, wp, target_m_min: targetMMin, target_m_max: targetMMax, usda_vi_lower: usdaVi.toLowerCase(), stage_vi: stageVi.toLowerCase()
      });
      if (drStep) actions.push({ category: drStep.category, priority: drStep.priority, priority_vi: drStep.priority_vi, title: drStep.title, detail: drStep.detail });
    } else if (moisture < targetMMin - moistureTol) {
      mStatus = "WARNING"; penalties += 15;
      mNote = `Độ ẩm ${moisture.toFixed(1)}% (${pawPct.toFixed(0)}% AWC) thấp hơn mục tiêu ${targetMMin.toFixed(0)}–${targetMMax.toFixed(0)}% của ${cropVi} giai đoạn ${stageVi.toLowerCase()}.`;
      actions.push({
        category: "water_salinity", priority: "BOI_DUONG", priority_vi: "Chăm sóc",
        title: `Bổ sung tưới đạt dải ${targetMMin.toFixed(0)}–${targetMMax.toFixed(0)}%`,
        detail: `Giai đoạn ${stageVi.toLowerCase()} của ${cropVi} cần ẩm ${targetMMin.toFixed(0)}–${targetMMax.toFixed(0)}% trên nền ${usdaVi.toLowerCase()} (hiện tại ${moisture.toFixed(1)}%). Tưới giữ ẩm đều, tránh để khô sốc.`
      });
    } else if (moisture > targetMMax + moistureTol) {
      const isUplandWaterloggedRisk = !allowSat && (
        (waterRegime === "upland_well_drained" && (moisture > fc + Math.max(8.0, 0.35 * fc) || pawPct >= 180.0)) ||
        moisture > Math.max(fc + 12, 82) ||
        moisture > 85
      );
      if (isUplandWaterloggedRisk) {
        mStatus = "RISK"; penalties += 28;
        mNote = `Độ ẩm ${moisture.toFixed(1)}% vượt xa sức chứa ẩm đồng ruộng (FC ${fc.toFixed(1)}%), nguy cơ ngạt rễ và nấm bệnh gốc cho ${cropVi}.`;
        warnings.push(`Dư ẩm/ngập rễ giai đoạn ${stageVi}: độ ẩm ${moisture.toFixed(1)}% vượt ngưỡng ${targetMMax.toFixed(0)}%.`);
        const wlStep = renderIntervention("waterlogging", { ...traits, scope: "stage", moisture_condition: "WATERLOGGED_RISK" }, {
          moisture, target_m_max: targetMMax, crop_vi: cropVi
        });
        if (wlStep) actions.push({ category: wlStep.category, priority: wlStep.priority, priority_vi: wlStep.priority_vi, title: wlStep.title, detail: wlStep.detail });
        if (stage === "pre_harvest") {
          const preIv = selectIntervention("pre_harvest_moisture", traits);
          if (preIv) {
            const preVars = { moisture, target_m_min: targetMMin, target_m_max: targetMMax };
            warnings.push(formatIvTemplate(preIv.warning_vi, preVars));
            actions.push({
              category: "pre_harvest_quality", priority: preIv.priority || "THEO_DOI", priority_vi: preIv.priority_vi || "Điều chỉnh",
              title: formatIvTemplate(preIv.title_vi, preVars), detail: formatIvTemplate(preIv.detail_vi, preVars)
            });
          }
        }
      } else if (allowSat && moisture <= 95) {
        mStatus = "OPTIMAL";
        mNote = `Độ ẩm bão hòa/ngập nông (${moisture.toFixed(1)}%) phù hợp với đặc thù ${cropVi} giai đoạn ${stageVi.toLowerCase()}.`;
      } else {
        mStatus = "WARNING"; penalties += 14;
        if (stage === "flowering" && prof.high_n_risk) {
          mNote = `Độ ẩm ${moisture.toFixed(1)}% cao hơn ngưỡng siết/hãm ẩm (${targetMMin.toFixed(0)}–${targetMMax.toFixed(0)}%) khi ${cropVi} đang phân hóa mầm hoa.`;
          warnings.push(`Độ ẩm cao (${moisture.toFixed(1)}% > ${targetMMax.toFixed(0)}%) lúc ${cropVi} đang ra bông — dễ kích đọt non, nghẹn/rụng hoa.`);
          actions.push({
            category: "water_salinity", priority: "THEO_DOI", priority_vi: "Điều chỉnh",
            title: `Giảm tưới đưa độ ẩm về ${targetMMin.toFixed(0)}–${targetMMax.toFixed(0)}% để giữ hoa`,
            detail: `Đất đang hơi ướt so với mục tiêu giai đoạn ${stageVi.toLowerCase()} của ${cropVi}. Giãn chu kỳ tưới để hãm đi đọt non và tập trung dinh dưỡng nuôi mầm hoa.`
          });
        } else if (stage === "pre_harvest") {
          mNote = `Độ ẩm ${moisture.toFixed(1)}% hơi cao so với giai đoạn gần thu hoạch (${targetMMin.toFixed(0)}–${targetMMax.toFixed(0)}%).`;
          const preIv = selectIntervention("pre_harvest_moisture", traits);
          if (preIv) {
            const preVars = { moisture, target_m_min: targetMMin, target_m_max: targetMMax };
            warnings.push(formatIvTemplate(preIv.warning_vi, preVars));
            actions.push({
              category: preIv.category || "water_salinity", priority: preIv.priority || "THEO_DOI", priority_vi: preIv.priority_vi || "Điều chỉnh",
              title: formatIvTemplate(preIv.title_vi, preVars), detail: formatIvTemplate(preIv.detail_vi, preVars)
            });
          }
          if (traits.waterlogging_sensitive && (hydraulics?.moisture_status === "EXCESS_WET" || moisture > fc)) {
            const rotObj = harvestOrgan === "root_tuber" ? "thối củ & ngạt rễ" : "thối rễ (Phytophthora)";
            actions.push({
              category: "drainage",
              priority: moisture > fc + 4.0 ? "KHAN_CAP" : "THEO_DOI",
              priority_vi: moisture > fc + 4.0 ? "Khẩn cấp" : "Điều chỉnh",
              title: `Khơi rãnh thoát nước ngay để chống ${rotObj}`,
              detail: `${cropVi} thuộc nhóm kỵ úng trong khi độ ẩm (${moisture.toFixed(1)}%) đang vượt sức chứa ẩm FC (${fc.toFixed(1)}%). Cần khơi thông mương rãnh thoát nước ngay để tránh ${rotObj}.`
            });
          }
        } else {
          mNote = moisture > fc
            ? `Độ ẩm ${moisture.toFixed(1)}% cao hơn mục tiêu ${targetMMin.toFixed(0)}–${targetMMax.toFixed(0)}% (vượt FC ${fc.toFixed(1)}%), nên giãn nhịp tưới và kiểm tra thoát nước.`
            : `Độ ẩm ${moisture.toFixed(1)}% hơi cao hơn mục tiêu ${targetMMin.toFixed(0)}–${targetMMax.toFixed(0)}%, nên giãn nhịp tưới.`;
          if (moisture > fc) {
            const rotObj = harvestOrgan === "root_tuber" ? "thối củ & ngạt rễ" : "thối rễ (Phytophthora)";
            const ewStep = renderIntervention("excess_wet_fc", traits, {
              crop_vi: cropVi, moisture, fc, usda_vi_lower: usdaVi.toLowerCase(), target_m_min: targetMMin, target_m_max: targetMMax, rot_obj: rotObj
            });
            if (ewStep) actions.push({ category: ewStep.category, priority: ewStep.priority, priority_vi: ewStep.priority_vi, title: ewStep.title, detail: ewStep.detail });
          }
        }
      }
    } else {
      mNote = `Độ ẩm ${moisture.toFixed(1)}% (${pawPct.toFixed(0)}% AWC) nằm gọn trong dải tối ưu ${targetMMin.toFixed(0)}–${targetMMax.toFixed(0)}% trên nền ${usdaVi.toLowerCase()}.`;
    }
    const mCurrentText = (isFloodedPaddy && allowSat && moisture >= fc)
      ? `${moisture.toFixed(1)}% (Ngập nông / Bão hòa)`
      : `${moisture.toFixed(1)}% (${pawPct.toFixed(0)}% AWC)`;
    let moistureCondition = "OPTIMAL";
    if (moisture < wp) moistureCondition = "DROUGHT_BELOW_WP";
    else if (moisture < targetMMin - moistureTol) moistureCondition = "DEFICIT";
    else if (isFloodedPaddy && allowSat && moisture >= fc && moisture <= 95.0) moistureCondition = "SATURATED_EXPECTED";
    else if (moisture > targetMMax + moistureTol) moistureCondition = mStatus === "RISK" ? "WATERLOGGED_RISK" : "EXCESS_WET";
    checks.push({
      key: "moisture_paw", label_vi: "Độ ẩm theo nền đất (FC/WP)", status: mStatus, status_vi: PARAM_STATUS_LABELS_VI[mStatus],
      current_text: mCurrentText,
      target_text: targetMoistureLabelVi,
      note_vi: mNote
    });

    // 2. pH
    let phStatus = "OPTIMAL", phCondition = "OPTIMAL", phNote = `pH ${ph.toFixed(2)} tối ưu cho bộ rễ ${cropVi} hấp thu khoáng chất.`;
    if (ph < prof.ph_min - 0.6 || ph > prof.ph_max + 0.6) {
      phStatus = "RISK"; phCondition = ph < prof.ph_min ? "ACID_RISK" : "ALKALINE_RISK"; penalties += 22;
      phNote = `pH ${ph.toFixed(2)} lệch sâu khỏi dải thích hợp của ${cropVi} (${prof.ph_min.toFixed(1)}–${prof.ph_max.toFixed(1)}), làm khóa dinh dưỡng rễ.`;
      warnings.push(`pH ${ph.toFixed(2)} ngoài ngưỡng chịu đựng của ${cropVi} (${prof.ph_min.toFixed(1)}–${prof.ph_max.toFixed(1)}).`);
    } else if (ph < prof.ph_min || ph > prof.ph_max) {
      phStatus = "WARNING"; phCondition = ph < prof.ph_min ? "ACID_WARNING" : "ALKALINE_WARNING"; penalties += 10;
      phNote = `pH ${ph.toFixed(2)} hơi ${ph < prof.ph_min ? "chua hơn" : "kiềm hơn"} dải lý tưởng (${prof.ph_min.toFixed(1)}–${prof.ph_max.toFixed(1)}) của ${cropVi}.`;
      if (ph < prof.ph_min) {
        const phStep = renderIntervention("ph_acid_correction", { ...traits, ph_context: "mild_stage" }, {
          ph, ph_min: prof.ph_min, ph_max: prof.ph_max, crop_vi: cropVi
        });
        if (phStep) actions.push({ category: phStep.category, priority: phStep.priority, priority_vi: phStep.priority_vi, title: phStep.title, detail: phStep.detail });
      }
    }
    checks.push({
      key: "ph", label_vi: `Độ chua pH (${cropVi})`, status: phStatus, status_vi: PARAM_STATUS_LABELS_VI[phStatus],
      current_text: `pH ${ph.toFixed(2)}`, target_text: `pH ${prof.ph_min.toFixed(1)}–${prof.ph_max.toFixed(1)}`, note_vi: phNote
    });

    // 3. EC (tỉ lệ phạt theo FAO 29 + chọn phác đồ theo Crop Traits & moisture_condition)
    const dryEcCutoff = Math.max(15.0, wp);
    let ecStatus = "OPTIMAL", ecCondition = (ec > 0 && ec < 200) ? "LOW_MINERAL_DISSOLVED" : "OPTIMAL";
    let ecNote = `EC = ${ec.toFixed(0)} µS/cm nằm trong dải an toàn (< ${prof.ec_warn_us.toFixed(0)} µS/cm) cho giai đoạn ${stageVi.toLowerCase()}.`;
    if (ec >= prof.ec_max_us) {
      ecStatus = "RISK"; ecCondition = "SALINE_RISK";
      const ecRatio = ec / Math.max(prof.ec_max_us, 500.0);
      penalties += Math.min(44.0, round(26.0 + Math.max(0.0, ecRatio - 1.0) * 18.0, 1));
      const salIv = selectIntervention("salinity_flush", { ...traits, moisture_condition: moistureCondition });
      ecNote = `EC = ${ec.toFixed(0)} µS/cm vượt ngưỡng an toàn ${prof.ec_max_us.toFixed(0)} µS/cm (${ecRatio.toFixed(2)}x) của ${cropVi} giai đoạn ${stageVi.toLowerCase()} — nguy cơ cháy rễ, sốc muối và giảm năng suất mạnh.`;
      warnings.push(`Ngưỡng EC bị vượt ở giai đoạn ${stageVi}: ${ec.toFixed(0)} µS/cm (tối đa ${prof.ec_max_us.toFixed(0)} µS/cm cho ${cropVi}).`);
      if (salIv) {
        const ivVars = { ec, ec_max: prof.ec_max_us, ec_warn: prof.ec_warn_us, crop_vi: cropVi, stage_vi: stageVi.toLowerCase(), moisture, fc };
        actions.push({
          category: "salinity", priority: "KHAN_CAP", priority_vi: "Khẩn cấp",
          title: formatIvTemplate(salIv.title_severe_vi, ivVars),
          detail: formatIvTemplate(salIv.detail_severe_vi, ivVars)
        });
      }
    } else if (ec >= prof.ec_warn_us || (!isFloodedPaddy && ec > 1700.0)) {
      ecStatus = "WARNING"; ecCondition = "SALINE_WARNING"; penalties += 12;
      const salIv = selectIntervention("salinity_flush", { ...traits, moisture_condition: moistureCondition });
      if (!isFloodedPaddy && (moistureCondition === "EXCESS_WET" || moistureCondition === "WATERLOGGED_RISK")) {
        ecNote = `EC = ${ec.toFixed(0)} µS/cm đang tiệm cận giới hạn (${prof.ec_max_us.toFixed(0)} µS/cm) trong khi đất đang dư ẩm (> FC ${fc.toFixed(1)}%); tạm ngưng phân vô cơ/KCl, ưu tiên khơi thoát nước ráo dưới FC rồi mới xả loãng nhẹ nếu EC vẫn cao (khi bón lại ưu tiên K2SO4 / SOP).`;
      } else if (!isFloodedPaddy) {
        ecNote = `EC = ${ec.toFixed(0)} µS/cm đang tiệm cận giới hạn (${prof.ec_max_us.toFixed(0)} µS/cm); nên rửa loãng muối và tránh phân chỉ số muối cao (KCl), ưu tiên K2SO4 (SOP).`;
      } else {
        ecNote = `EC = ${ec.toFixed(0)} µS/cm đang tiệm cận giới hạn (${prof.ec_max_us.toFixed(0)} µS/cm); cần kiểm tra nguồn nước tưới và thau rửa mặn.`;
      }
      if (salIv) {
        const ivVars = { ec, ec_max: prof.ec_max_us, ec_warn: prof.ec_warn_us, crop_vi: cropVi, stage_vi: stageVi.toLowerCase(), moisture, fc };
        actions.push({
          category: "salinity", priority: "THEO_DOI", priority_vi: "Điều chỉnh",
          title: formatIvTemplate(salIv.title_mild_vi, ivVars),
          detail: formatIvTemplate(salIv.detail_mild_vi, ivVars)
        });
      }
    } else if (ec > 0 && ec < 200 && moisture < dryEcCutoff) {
      ecStatus = "WARNING"; ecCondition = "LOW_MINERAL_DISSOLVED";
      ecNote = `EC = ${ec.toFixed(0)} µS/cm rất thấp nhưng độ ẩm đất (${moisture.toFixed(1)}%) đang dưới ngưỡng khô (${dryEcCutoff.toFixed(1)}%), nguy cơ Bulk EC tụt ảo do màng nước đứt gãy. Cần tưới phục hồi độ ẩm ổn định rồi đo lại EC trước khi đánh giá thiếu khoáng.`;
    } else if (ec > 0 && ec < 200 && (stage === "seedling" || stage === "vegetative" || stage === "fruiting")) {
      ecStatus = "WARNING"; ecCondition = "LOW_MINERAL_DISSOLVED"; penalties += 8;
      ecNote = `EC thấp (${ec.toFixed(0)} µS/cm) cho thấy dung dịch đất nghèo ion dinh dưỡng trong giai đoạn cần lực.`;
    }
    checks.push({
      key: "ec", label_vi: "Độ mặn / Muối hòa tan (EC)", status: ecStatus, status_vi: PARAM_STATUS_LABELS_VI[ecStatus],
      current_text: `${ec.toFixed(0)} µS/cm`, target_text: `< ${prof.ec_warn_us.toFixed(0)} µS/cm (trần ${prof.ec_max_us.toFixed(0)})`, note_vi: ecNote
    });

    // 4. Temp (chọn biện pháp qua bảng Intervention có requires/forbidden)
    let tStatus = "OPTIMAL", thermalCondition = "OPTIMAL", tNote = `Nhiệt độ đất ${temperature.toFixed(1)}°C thuận lợi cho rễ ${cropVi} hô hấp và hút khoáng.`;
    const tDev = temperature < prof.temp_min ? (prof.temp_min - temperature) : (temperature > prof.temp_max ? (temperature - prof.temp_max) : 0.0);
    const grainBootingNote = (harvestOrgan === "grain_seed" && stage === "flowering")
      ? " — nguy cơ cao gây lép hạt và suy giảm thụ phấn"
      : "";
    if (tDev >= 4.0) {
      tStatus = "RISK"; penalties += 22;
      const isHot = temperature > prof.temp_max;
      thermalCondition = isHot ? "HEAT_RISK" : "COLD_RISK";
      const thIv = selectIntervention(isHot ? "thermal_heat" : "thermal_cold", traits);
      tNote = `Nhiệt độ đất ${temperature.toFixed(1)}°C vượt ngưỡng chịu đựng (${prof.temp_min.toFixed(0)}–${prof.temp_max.toFixed(0)}°C) của ${cropVi}${grainBootingNote}.`;
      if (isHot) {
        warnings.push(`Sốc nhiệt nóng tầng rễ (${temperature.toFixed(1)}°C > ${prof.temp_max.toFixed(0)}°C) cho ${cropVi} giai đoạn ${stageVi}${grainBootingNote}.`);
      } else {
        warnings.push(`Sốc lạnh tầng rễ (${temperature.toFixed(1)}°C < ${prof.temp_min.toFixed(0)}°C) cho ${cropVi} giai đoạn ${stageVi}${grainBootingNote}.`);
      }
      if (thIv) {
        const ivVars = { temp: temperature, t_min: prof.temp_min, t_max: prof.temp_max, crop_vi: cropVi, stage_vi: stageVi.toLowerCase() };
        actions.push({
          category: "thermal", priority: "KHAN_CAP", priority_vi: "Khẩn cấp",
          title: formatIvTemplate(thIv.title_severe_vi, ivVars),
          detail: formatIvTemplate(thIv.detail_severe_vi, ivVars)
        });
      }
    } else if (tDev > 0.0) {
      tStatus = "WARNING"; penalties += 12;
      const isHot = temperature > prof.temp_max;
      thermalCondition = isHot ? "HEAT_WARNING" : "COLD_WARNING";
      const thIv = selectIntervention(isHot ? "thermal_heat" : "thermal_cold", traits);
      const dirVi = isHot ? "cao hơn" : "thấp hơn";
      tNote = `Nhiệt độ đất ${temperature.toFixed(1)}°C ${dirVi} dải tối ưu (${prof.temp_min.toFixed(0)}–${prof.temp_max.toFixed(0)}°C) của ${cropVi}${grainBootingNote}.`;
      warnings.push(`Nhiệt độ tầng rễ bất lợi (${temperature.toFixed(1)}°C, chuẩn ${prof.temp_min.toFixed(0)}–${prof.temp_max.toFixed(0)}°C) cho ${cropVi} giai đoạn ${stageVi}${grainBootingNote}.`);
      if (thIv) {
        const ivVars = { temp: temperature, t_min: prof.temp_min, t_max: prof.temp_max, crop_vi: cropVi, stage_vi: stageVi.toLowerCase() };
        actions.push({
          category: "thermal", priority: "THEO_DOI", priority_vi: "Điều chỉnh",
          title: formatIvTemplate(thIv.title_mild_vi, ivVars),
          detail: formatIvTemplate(thIv.detail_mild_vi, ivVars)
        });
      }
    } else if (stage === "seedling" && temperature > Math.max(28.0, prof.temp_max - 2.0)) {
      const seedlingTWarn = Math.max(28.0, prof.temp_max - 2.0);
      tStatus = "WARNING"; thermalCondition = "HEAT_WARNING"; penalties += 4;
      tNote = `Nhiệt độ tầng rễ ${temperature.toFixed(1)}°C hơi ấm đối với bầu rễ non cây con ${cropVi} (khuyến nghị giữ <= ${seedlingTWarn.toFixed(0)}°C để rễ tơ phát triển ổn định).`;
      warnings.push(`Tầng rễ cây con ${cropVi} hơi ấm (${temperature.toFixed(1)}°C > ${seedlingTWarn.toFixed(0)}°C) — nên che mát/tủ gốc bảo vệ rễ non.`);
      const thIv = selectIntervention("thermal_heat", traits);
      if (thIv) {
        const ivVars = { temp: temperature, t_min: prof.temp_min, t_max: seedlingTWarn, crop_vi: cropVi, stage_vi: stageVi.toLowerCase() };
        actions.push({
          category: "thermal", priority: "THEO_DOI", priority_vi: "Điều chỉnh",
          title: formatIvTemplate(thIv.title_mild_vi, ivVars),
          detail: formatIvTemplate(thIv.detail_mild_vi, ivVars)
        });
      }
    }
    checks.push({
      key: "temperature", label_vi: "Nhiệt độ tầng rễ", status: tStatus, status_vi: PARAM_STATUS_LABELS_VI[tStatus],
      current_text: `${temperature.toFixed(1)}°C`, target_text: `${prof.temp_min.toFixed(0)}–${prof.temp_max.toFixed(0)}°C`, note_vi: tNote
    });

    // 5. Định hướng dinh dưỡng (tách bạch RS485 nội suy vs NPK Lab xác thực + trần độc tính mọi giai đoạn + N_max)
    const hasLabNpk = Boolean(npkIsLabVerified) && toFinite(n) !== null && toFinite(p) !== null && toFinite(k) !== null && (n + p + k) > 0;
    const nMax = prof.n_max_mgkg;
    const lowNTarget = harvestOrgan === "root_tuber"
      ? (nMax ? `Ngưng hoàn toàn phân Đạm & phân hóa học (N <= ${nMax.toFixed(0)} mg/kg)` : "Ngưng hoàn toàn phân Đạm & phân hóa học")
      : (nMax ? `Ngưng Đạm (N <= ${nMax.toFixed(0)} mg/kg), giữ Kali sạch` : "Ngưng Đạm (N), giữ Kali sạch");
    const focusMap = {
      P_ROOT: "Ưu tiên Lân (P) kích rễ, Đạm vừa",
      N_CANOPY: "Ưu tiên Đạm (N) + Lân cân đối",
      PK_LOW_N: nMax ? `Tăng Lân (P) & Kali (K), hãm Đạm (N <= ${nMax.toFixed(0)} mg/kg)` : "Tăng Lân (P) & Kali (K), hãm Đạm (N)",
      K_FRUIT: harvestOrgan === "root_tuber" ? "Ưu tiên Kali (K) tạo củ và nuôi củ to, chắc" : "Ưu tiên Kali (K) nuôi trái/hạt",
      LOW_N_QUALITY: lowNTarget,
      PREP_ORGANIC: "Cải tạo nền + Hữu cơ hoai mục",
      RECOVERY_BALANCED: "Hữu cơ + N-P-K cân đối phục hồi rễ"
    };
    const npkTarget = focusMap[prof.npk_focus] || "Hữu cơ + N-P-K cân đối";

    if (npkLocked) {
      let npkCur, npkNote, npkLabelVi;
      if (hasLabNpk) {
        npkCur = `Lab N:${n.toFixed(0)} • P:${p.toFixed(0)} • K:${k.toFixed(0)} mg/kg`;
        const toxicPartsLk = [];
        if (n > LAB_NPK_TOXIC_THRESHOLDS.n) toxicPartsLk.push(`N=${n.toFixed(0)} > ${LAB_NPK_TOXIC_THRESHOLDS.n.toFixed(0)}`);
        if (p > LAB_NPK_TOXIC_THRESHOLDS.p) toxicPartsLk.push(`P=${p.toFixed(0)} > ${LAB_NPK_TOXIC_THRESHOLDS.p.toFixed(0)}`);
        if (k > LAB_NPK_TOXIC_THRESHOLDS.k) toxicPartsLk.push(`K=${k.toFixed(0)} > ${LAB_NPK_TOXIC_THRESHOLDS.k.toFixed(0)}`);
        if (toxicPartsLk.length) {
          penalties += 28;
          const toxicStr = toxicPartsLk.join(", ");
          npkNote = `Tạm khóa NPK + Ngộ độc quá liều phân bón theo mẫu Lab (${toxicStr} mg/kg). ${npkLockReasonVi}`;
          warnings.push(`Ngộ độc quá liều phân bón (Lab: ${toxicStr} mg/kg) cho ${cropVi} giai đoạn ${stageVi}.`);
        } else {
          npkNote = String(npkLockReasonVi);
        }
        npkLabelVi = "Cân đối N-P-K (Mẫu Lab xác thực)";
      } else {
        const socV = toFinite(hydraulics?.soc_gkg), cecV = toFinite(hydraulics?.cec_cmolkg);
        npkCur = `EC ${ec.toFixed(0)} µS/cm · ${socV !== null ? `SOC ${socV.toFixed(1)} g/kg` : "Nền hữu cơ SoilGrids"}${cecV !== null ? ` · CEC ${cecV.toFixed(1)}` : ""}`;
        npkNote = String(npkLockReasonVi);
        npkLabelVi = "Định hướng dinh dưỡng (EC & nền hữu cơ)";
      }
      const lockedTargetText = lockTargetShort.length
        ? `Tạm khóa bón phân NPK vô cơ cho tới khi ${lockTargetShort.join(" và ")}`
        : "Tạm khóa bón phân NPK vô cơ cho tới khi khắc phục sự cố đất";
      checks.push({
        key: "npk_balance", label_vi: npkLabelVi,
        status: "RISK", status_vi: "Tạm khóa NPK",
        current_text: npkCur, target_text: lockedTargetText, note_vi: npkNote
      });
    } else if (!hasLabNpk) {
      const socV = toFinite(hydraulics?.soc_gkg), cecV = toFinite(hydraulics?.cec_cmolkg);
      const npkCur = `EC ${ec.toFixed(0)} µS/cm · ${socV !== null ? `SOC ${socV.toFixed(1)} g/kg` : "Nền hữu cơ SoilGrids"}${cecV !== null ? ` · CEC ${cecV.toFixed(1)}` : ""}`;
      let npkStatus = "INFO", npkNote = `Định hướng giai đoạn ${stageVi.toLowerCase()}: ${prof.care_focus_vi} (Không chấm điểm từ N-P-K cảm biến RS485 do nội suy tuyến tính từ EC.)`;
      if (prof.high_n_risk && ec >= prof.ec_warn_us) {
        npkStatus = "WARNING"; penalties += 8;
        npkNote = `EC dung dịch đất đang cao (${ec.toFixed(0)} µS/cm) trong giai đoạn ${stageVi.toLowerCase()} — không bón thêm phân giàu Đạm (tránh kích đọt non rụng hoa/giảm chất lượng); không dùng số N-P-K nội suy từ cảm biến RS485.`;
        warnings.push(`Giai đoạn ${stageVi} (${cropVi}): EC đang cao (${ec.toFixed(0)} µS/cm), tuyệt đối hạn chế bón thúc Đạm.`);
      }
      checks.push({
        key: "npk_balance", label_vi: "Định hướng dinh dưỡng (EC & nền hữu cơ)",
        status: npkStatus, status_vi: PARAM_STATUS_LABELS_VI[npkStatus],
        current_text: npkCur, target_text: npkTarget, note_vi: npkNote
      });
    } else {
      const npkCur = `Lab N:${n.toFixed(0)} • P:${p.toFixed(0)} • K:${k.toFixed(0)} mg/kg`;
      let npkStatus = "OPTIMAL", npkNote = "";
      const toxicParts = [];
      if (n > LAB_NPK_TOXIC_THRESHOLDS.n) toxicParts.push(`N=${n.toFixed(0)} > ${LAB_NPK_TOXIC_THRESHOLDS.n.toFixed(0)}`);
      if (p > LAB_NPK_TOXIC_THRESHOLDS.p) toxicParts.push(`P=${p.toFixed(0)} > ${LAB_NPK_TOXIC_THRESHOLDS.p.toFixed(0)}`);
      if (k > LAB_NPK_TOXIC_THRESHOLDS.k) toxicParts.push(`K=${k.toFixed(0)} > ${LAB_NPK_TOXIC_THRESHOLDS.k.toFixed(0)}`);

      if (toxicParts.length) {
        npkStatus = "RISK"; penalties += 28;
        const toxicStr = toxicParts.join(", ");
        npkNote = `Quá liều / ngộ độc phân bón theo mẫu Lab (${toxicStr} mg/kg) — nguy cơ cháy rễ và sốc áp suất thẩm thấu ở giai đoạn ${stageVi.toLowerCase()}.`;
        warnings.push(`Ngộ độc quá liều phân bón (Lab: ${toxicStr} mg/kg) cho ${cropVi} giai đoạn ${stageVi}.`);
        actions.push({
          category: "npk_excess", priority: "KHAN_CAP", priority_vi: "Khẩn cấp",
          title: "Ngưng tuyệt đối mọi loại phân bón & xả loãng vùng rễ",
          detail: `Hàm lượng dinh dưỡng Lab vượt trần độc tính (${toxicStr} mg/kg). Ngưng bón phân hoàn toàn và xả nước rửa bớt muối phân khỏi tầng rễ.`
        });
      } else if (prof.high_n_risk && nMax !== null && n > nMax) {
        const severe = n >= nMax * 1.5;
        npkStatus = severe ? "RISK" : "WARNING";
        penalties += severe ? 25 : 14;
        if (stage === "flowering") {
          npkNote = `Dư Đạm nghiêm trọng theo mẫu Lab (N = ${n.toFixed(0)} mg/kg > trần ${nMax.toFixed(0)} mg/kg) ở pha ${stageVi.toLowerCase()} của ${cropVi} — nguy cơ rất cao kích đi đọt non, nghẹn/rụng bông!`;
          warnings.push(`Dư Đạm (N=${n.toFixed(0)} > ${nMax.toFixed(0)} mg/kg) giai đoạn ra bông (${cropVi}): nguy cơ đi đọt non làm rụng hoa!`);
          actions.push({
            category: "npk_excess", priority: severe ? "KHAN_CAP" : "THEO_DOI", priority_vi: severe ? "Khẩn cấp" : "Điều chỉnh",
            title: `Ngưng tuyệt đối phân Đạm (N=${n.toFixed(0)} > ${nMax.toFixed(0)}) — Chặn đọt & bổ sung Lân–Kali`,
            detail: `Hàm lượng Đạm đo phòng Lab (${n.toFixed(0)} mg/kg) vượt trần ${nMax.toFixed(0)} mg/kg của giai đoạn ra bông. Ngưng hoàn toàn Urê/phân giàu Đạm, phun già lá bằng MKP (0-52-34) + Kali cao để ức chế đọt non và giữ mầm hoa.`
          });
        } else {
          const preNIv = selectIntervention("pre_harvest_high_n", traits);
          const preNVars = { n_val: n, n_max: nMax };
          npkNote = preNIv ? formatIvTemplate(preNIv.note_vi, preNVars) : "";
          warnings.push(`Dư Đạm gần thu hoạch (N=${n.toFixed(0)} > ${nMax.toFixed(0)} mg/kg) cho ${cropVi}.`);
          if (preNIv) {
            actions.push({
              category: preNIv.category || "npk_excess", priority: preNIv.priority || "THEO_DOI", priority_vi: preNIv.priority_vi || "Điều chỉnh",
              title: formatIvTemplate(preNIv.title_vi, preNVars), detail: formatIvTemplate(preNIv.detail_vi, preNVars)
            });
          }
        }
      } else if (prof.npk_focus === "P_ROOT") {
        if (p < 20) { npkStatus = "WARNING"; penalties += 8; npkNote = `Lân phòng Lab thấp (P=${p.toFixed(0)} mg/kg) trong khi cây con cần Lân để phát triển bộ rễ.`; actions.push({ category: "npk_balance", priority: "BOI_DUONG", priority_vi: "Dinh dưỡng", title: "Ưu tiên Lân dễ tiêu + Humic kích rễ cây con", detail: "Tưới loãng chế phẩm giàu Lân & Axit Humic để rễ tơ bén nhanh, tránh bón nhiều Đạm đơn." }); }
        else npkNote = "Hàm lượng N-P-K phòng Lab phù hợp cho giai đoạn cây con bén rễ.";
      } else if (prof.npk_focus === "N_CANOPY") {
        if (n < 45) { npkStatus = "WARNING"; penalties += 9; npkNote = `Đạm phòng Lab thấp (N=${n.toFixed(0)} mg/kg) trong giai đoạn ${cropVi} cần phát triển thân lá.`; actions.push({ category: "npk_balance", priority: "BOI_DUONG", priority_vi: "Dinh dưỡng", title: `Bổ sung Đạm cân đối cho ${cropVi} giai đoạn thân lá`, detail: "Kết hợp phân hữu cơ giàu đạm sinh học hoặc NPK thiên Đạm loãng khi đất đủ ẩm." }); }
        else npkNote = "Đạm & đa lượng phòng Lab đáp ứng tốt giai đoạn sinh trưởng thân lá.";
      } else if (prof.npk_focus === "PK_LOW_N") {
        if (p < 20 || k < 70) { npkStatus = "WARNING"; penalties += 8; npkNote = `Lân/Kali phòng Lab còn thấp (P:${p.toFixed(0)}, K:${k.toFixed(0)}) cho giai đoạn phân hóa mầm hoa.`; actions.push({ category: "npk_balance", priority: "BOI_DUONG", priority_vi: "Dinh dưỡng", title: "Tăng cường Lân (P) và Kali (K) nuôi mầm hoa", detail: "Bổ sung phân giàu Lân–Kali (hàm lượng Đạm thấp) giúp bông khỏe và tăng tỷ lệ đậu trái." }); }
        else npkNote = nMax ? `N-P-K phòng Lab đạt chuẩn giai đoạn ra bông (N <= ${nMax.toFixed(0)} mg/kg).` : "N-P-K phòng Lab phù hợp giai đoạn ra bông.";
      } else if (prof.npk_focus === "K_FRUIT") {
        if (k < 80) {
          npkStatus = "WARNING"; penalties += 10; npkNote = `Kali phòng Lab thấp (K=${k.toFixed(0)} mg/kg) trong giai đoạn ${cropVi} đang nuôi trái/hạt.`;
          const kStep = renderIntervention("k_fruit_low", traits, { crop_vi: cropVi, stage_vi: stageVi.toLowerCase() });
          if (kStep) actions.push({ category: kStep.category, priority: kStep.priority, priority_vi: kStep.priority_vi, title: kStep.title, detail: kStep.detail });
        }
        else npkNote = "Kali & đa lượng phòng Lab khá tốt cho giai đoạn nuôi trái/làm hạt.";
      } else {
        if (n + p + k < 120) { npkStatus = "WARNING"; penalties += 8; npkNote = "Đất có dấu hiệu cạn dinh dưỡng sau vụ theo mẫu Lab, nên bồi bổ phân chuồng hoai mục + vi sinh."; }
        else npkNote = "Trữ lượng khoáng phòng Lab ổn định; duy trì hữu cơ tái tạo độ phì.";
      }
      checks.push({
        key: "npk_balance", label_vi: "Cân đối N-P-K (Mẫu Lab xác thực)",
        status: npkStatus, status_vi: PARAM_STATUS_LABELS_VI[npkStatus],
        current_text: npkCur, target_text: npkTarget, note_vi: npkNote
      });
    }

    if (!actions.length) {
      actions.push({ category: "stage_care", priority: "THEO_DOI", priority_vi: "Duy trì", title: `Duy trì chăm sóc chuẩn giai đoạn ${stageVi.toLowerCase()}`, detail: prof.care_focus_vi });
    } else if (actions.length < 4) {
      actions.push({ category: "stage_care", priority: "THEO_DOI", priority_vi: "Theo dõi", title: `Trọng tâm giai đoạn ${stageVi.toLowerCase()} (${cropVi})`, detail: prof.care_focus_vi });
    }
    const numberedActions = actions.slice(0, 4).map((a, idx) => ({ step: idx + 1, ...a }));
    const stageScore = round(clip(100 - penalties, 0, 100), 1);
    const hasRisk = checks.some((c) => c.status === "RISK");
    const stageStatus = (hasRisk || stageScore < 55) ? "RISK" : ((stageScore < 82 || checks.some((c) => c.status === "WARNING")) ? "ATTENTION" : "OPTIMAL");

    const [plantAgeYears, yearSuggestion, yearWarning] = checkPlantingYearConflict(cropId, stage, plantingYear, currentYear);
    if (yearWarning) warnings.push(yearWarning);
    const suggestion = yearSuggestion !== null ? yearSuggestion : (plantingYear === null || plantingYear === undefined ? suggestStageByDays(cropId, stage, days) : null);

    const failedMetrics = checks
      .filter((c) => c.status === "WARNING" || c.status === "RISK")
      .map((c) => ({
        key: c.key,
        label_vi: (c.key === "ec" && ecCondition === "LOW_MINERAL_DISSOLVED")
          ? "dinh dưỡng khoáng hòa tan thấp"
          : (FAILED_METRIC_LABELS_VI[c.key] || c.label_vi),
        status: c.status
      }));

    const sqiF = toFinite(hydraulics?.sqi_score);
    const envCtxSt = hydraulics?.env_context || {};
    const ecStressCutoff = Math.min(1500.0, prof.ec_max_us);
    let soilFertilityState = "MODERATE";
    if (ec >= ecStressCutoff || moisture < wp) soilFertilityState = "STRESS_DEGRADED";
    else if (sqiF !== null && sqiF < 45.0) soilFertilityState = "LOW_SQI_POOR";
    else if (ec > 0 && ec < 250.0) soilFertilityState = "HIGH_SQI_LOW_EC";
    else if (sqiF !== null && sqiF >= 66.67) soilFertilityState = "GOOD";

    const diagnosticFacts = {
      ec_condition: ecCondition,
      moisture_condition: moistureCondition,
      ph_condition: phCondition,
      thermal_condition: thermalCondition,
      npk_locked: npkLocked,
      npk_lock_reason_codes: npkLockReasonCodes,
      soil_fertility_state: soilFertilityState,
      soil_texture_source: String(envCtxSt.texture_source || "soilgrids_0p05"),
      soil_texture_override: envCtxSt.soil_texture_override ?? null
    };

    return {
      analyzer_version: MANIFEST.stage_profiles.version,
      crop_id: prof.crop_id, crop_vi: cropVi, crop_traits: traits, growth_stage: stage,
      growth_stage_vi: stageVi, growth_stage_short_vi: stageMeta.short_label_vi,
      stage_score: stageScore, stage_status: stageStatus, stage_status_vi: STAGE_STATUS_LABELS_VI[stageStatus],
      care_focus_vi: prof.care_focus_vi, allow_saturated_moisture: allowSat,
      paw_pct: pawPct, target_moisture_min_pct: targetMMin, target_moisture_max_pct: targetMMax,
      target_moisture_label_vi: targetMoistureLabelVi,
      target_ph_min: prof.ph_min, target_ph_max: prof.ph_max,
      target_temp_min: prof.temp_min, target_temp_max: prof.temp_max,
      target_ec_warn_us: prof.ec_warn_us, target_ec_max_us: prof.ec_max_us,
      n_max_mgkg: prof.n_max_mgkg, npk_is_lab_verified: hasLabNpk,
      npk_locked: npkLocked, npk_lock_reason_vi: npkLockReasonVi,
      failed_metrics: failedMetrics,
      diagnostic_facts: diagnosticFacts,
      planting_year: plantingYear != null ? Number(plantingYear) : null,
      plant_age_years: plantAgeYears,
      days_since_planting: days ?? null,
      stage_suggestion: suggestion,
      parameter_checks: checks, stage_warnings: warnings,
      recommended_actions: numberedActions,
      npk_disclaimer_vi: MANIFEST.stage_profiles.npk_disclaimer_vi
    };
  }

  function evaluatePillars(moisture, temperature, ec, ph, healthCode, allowSat, hydraulics, stageAnalysis) {
    const wp = Number(hydraulics?.wp_vol_pct ?? 18), fc = Number(hydraulics?.fc_vol_pct ?? 36);
    const madp = Number(hydraulics?.madp_vol_pct ?? (wp + 0.5 * Math.max(fc - wp, 1)));
    const sev = { TOT: 0, CANH_BAO: 1, NGUY_HIEM: 2 };

    let mStatus = "TOT", mPart = "", tMin = 18, tMax = 33;
    if (stageAnalysis) {
      tMin = Number(stageAnalysis.target_temp_min ?? 18);
      tMax = Number(stageAnalysis.target_temp_max ?? 33);
      const mc = (stageAnalysis.parameter_checks || []).find((c) => c.key === "moisture_paw");
      const mapSt = { OPTIMAL: "TOT", WARNING: "CANH_BAO", RISK: "NGUY_HIEM" };
      mStatus = mc ? (mapSt[mc.status] || "TOT") : "TOT";
      mPart = mStatus === "TOT"
        ? `Độ ẩm đạt chuẩn giai đoạn (${moisture.toFixed(1)}%)`
        : (moisture < Number(stageAnalysis.target_moisture_min_pct ?? wp)
            ? `Độ ẩm thấp hơn mục tiêu giai đoạn (${moisture.toFixed(1)}%)`
            : `Độ ẩm cao hơn mục tiêu giai đoạn (${moisture.toFixed(1)}%)`);
    } else {
      if (moisture < wp) { mStatus = "NGUY_HIEM"; mPart = `Độ ẩm dưới điểm héo WP (${moisture.toFixed(1)}% < ${wp.toFixed(1)}%)`; }
      else if ((!allowSat && moisture > Math.max(fc + 15, 80)) || (allowSat && moisture > 95)) { mStatus = "NGUY_HIEM"; mPart = `Đất ngập úng vượt xa FC (${moisture.toFixed(1)}%)`; }
      else if (moisture < madp) { mStatus = "CANH_BAO"; mPart = `Đất hơi thiếu ẩm (dưới ngưỡng tưới MADP ${madp.toFixed(1)}%)`; }
      else if (!allowSat && moisture > fc + 3) { mStatus = "CANH_BAO"; mPart = `Đất hơi dư ẩm (vượt sức chứa ẩm FC ${fc.toFixed(1)}%)`; }
      else { mStatus = "TOT"; mPart = (allowSat && moisture > fc) ? `Độ ẩm ngập nông phù hợp (${moisture.toFixed(1)}%)` : `Độ ẩm thuận lợi theo nền đất (FC ${fc.toFixed(1)}%/WP ${wp.toFixed(1)}%)`; }
    }

    let tStatus = "TOT", tPart = `nhiệt độ đất ổn định (${temperature.toFixed(1)}°C)`;
    if (temperature < tMin - 4 || temperature > tMax + 4) { tStatus = "NGUY_HIEM"; tPart = `nhiệt độ tầng rễ bất lợi (${temperature.toFixed(1)}°C)`; }
    else if (temperature < tMin) { tStatus = "CANH_BAO"; tPart = `nhiệt độ đất hơi thấp (${temperature.toFixed(1)}°C < ${tMin}°C)`; }
    else if (temperature > tMax) { tStatus = "CANH_BAO"; tPart = `nhiệt độ đất hơi cao (${temperature.toFixed(1)}°C > ${tMax}°C)`; }

    const physSt = sev[mStatus] >= sev[tStatus] ? mStatus : tStatus;
    const physVi = physSt === "NGUY_HIEM" ? "Nguy hiểm" : (physSt === "CANH_BAO" ? "Cảnh báo" : "Ổn định");

    const [phOptMin, phOptMax, phAcMin, phAcMax] = resolvePhBounds(stageAnalysis);
    const chem = (ph < phAcMin || ph > phAcMax)
      ? ["NGUY_HIEM", "Nguy hiểm", `pH ${ph.toFixed(2)} lệch sâu khỏi ngưỡng (${phOptMin.toFixed(1)}–${phOptMax.toFixed(1)}), khóa hấp thu dưỡng chất`]
      : (ph < phOptMin || ph > phOptMax)
        ? ["CANH_BAO", "Cảnh báo", `Đất ${ph < phOptMin ? "hơi chua" : "hơi kiềm"} so với dải tối ưu (${phOptMin.toFixed(1)}–${phOptMax.toFixed(1)})`]
        : ["TOT", "Ổn định", `pH tối ưu (${phOptMin.toFixed(1)}–${phOptMax.toFixed(1)}) cho rễ hấp thu khoáng chất`];

    const ecWarn = stageAnalysis ? Number(stageAnalysis.target_ec_warn_us ?? 1500) : 1500;
    const ecMax = stageAnalysis ? Number(stageAnalysis.target_ec_max_us ?? 2000) : 2000;
    const sal = (ec >= ecMax)
      ? ["NGUY_HIEM", "Nguy hiểm", `EC vượt ngưỡng an toàn (${ecMax.toFixed(0)} µS/cm), nguy cơ sốc muối & cháy rễ`]
      : (ec >= ecWarn)
        ? ["CANH_BAO", "Cảnh báo", `Muối hòa tan tiệm cận trần (${ecWarn.toFixed(0)}–${ecMax.toFixed(0)} µS/cm), tránh bón phân đặc`]
        : (ec > 0 && ec < 250)
          ? ["CANH_BAO", "Cảnh báo", "Độ dẫn điện thấp, dung dịch đất nghèo ion khoáng hòa tan"]
          : ["TOT", "Ổn định", `Độ dẫn điện an toàn (< ${ecWarn.toFixed(0)} µS/cm), cây hút nước và khoáng thuận lợi`];

    const sqiV = hydraulics?.sqi_score, socV = hydraulics?.soc_gkg, cecV = hydraulics?.cec_cmolkg;
    let fert;
    if (ec >= ecMax || ec > 1500) {
      fert = ["NGUY_HIEM", "Nguy hiểm", `Tích tụ muối khoáng cao (EC ${ec.toFixed(0)} µS/cm) gây cản trở rễ hấp thu dinh dưỡng dù nền hữu cơ còn tốt`];
    } else if (sqiV != null) {
      const tInfo = classifySqiTier(Number(sqiV));
      if (tInfo.pillar_status === "TOT") {
        fert = ["TOT", "Ổn định", "Chất lượng nền đất (SQI/SOC/CEC) tốt cho giữ ẩm và trao đổi dinh dưỡng"];
      } else if (tInfo.pillar_status === "CANH_BAO") {
        fert = ["CANH_BAO", "Cảnh báo", (ec > 0 && ec < 250) ? "Chất lượng nền đất (SQI) ở mức trung bình và dung dịch đất nghèo ion khoáng hòa tan" : "Chất lượng nền đất (SQI) ở mức trung bình, nên bổ sung hữu cơ và cải tạo yếu tố giới hạn"];
      } else {
        fert = ["NGUY_HIEM", "Nguy hiểm", "Chỉ số chất lượng nền đất SQI thấp (< 45/100), cần cải tạo nền hữu cơ và xử lý yếu tố giới hạn"];
      }
    } else if (ec > 0 && ec < 250) {
      fert = ["CANH_BAO", "Cảnh báo", "Độ dẫn điện thấp, dung dịch đất nghèo ion khoáng hòa tan"];
    } else {
      fert = ["TOT", "Ổn định", "Chất lượng nền đất (SQI/SOC/CEC) tốt cho giữ ẩm và trao đổi dinh dưỡng"];
    }
    const fertVal = (sqiV != null && socV != null)
      ? `SQI ${Number(sqiV).toFixed(0)}/100 • SOC ${Number(socV).toFixed(1)} g/kg${cecV != null ? ` • CEC ${Number(cecV).toFixed(1)}` : ""}`
      : `EC ${ec.toFixed(0)} µS/cm`;

    return [
      { key: "physical", title: "Lý tính (Ẩm & Nhiệt)", status: physSt, status_vi: physVi, value_text: `${moisture.toFixed(1)}% • ${temperature.toFixed(1)}°C`, short_note: `${mPart}; ${tPart}` },
      { key: "chemical_ph", title: "Hóa tính (Độ pH)", status: chem[0], status_vi: chem[1], value_text: `pH ${ph.toFixed(2)}`, short_note: chem[2] },
      { key: "salinity_ec", title: "Độ mặn (EC)", status: sal[0], status_vi: sal[1], value_text: `${ec.toFixed(0)} µS/cm`, short_note: sal[2] },
      { key: "nutrition_npk", title: "Độ phì nền (SQI & Hữu cơ)", status: fert[0], status_vi: fert[1], value_text: fertVal, short_note: fert[2] }
    ];
  }

  function classifySoilProfile(moisture, ec, ph, healthCode, hydraulics, stageAnalysis) {
    const tags = [], warnings = [];
    const envCtx = hydraulics?.env_context || {};
    const elevM = toFinite(envCtx.elev_m);
    const wp = Number(hydraulics?.wp_vol_pct ?? 18), fc = Number(hydraulics?.fc_vol_pct ?? 36);
    const sqiVal = hydraulics?.sqi_score;
    const npkLabOk = Boolean(stageAnalysis && stageAnalysis.npk_is_lab_verified);
    const allowSat = Boolean(stageAnalysis && stageAnalysis.allow_saturated_moisture);
    const stageEcMax = stageAnalysis ? stageAnalysis.target_ec_max_us : null;
    const ecStressCutoff = stageEcMax != null ? Math.min(1500.0, Number(stageEcMax)) : 1500.0;

    if (moisture < 15) {
      warnings.push(`Đất quá khô (${moisture.toFixed(1)}% < 15%), chỉ số EC dễ bị tụt ảo. Nên tưới ẩm nhẹ và chờ 5–10 phút rồi đo lại.`);
    } else if (moisture < wp) {
      warnings.push(`Độ ẩm đất dưới điểm héo (${moisture.toFixed(1)}% < WP ${wp.toFixed(1)}%), chỉ số Bulk EC dễ bị tụt ảo do màng nước gián đoạn. Cần tưới phục hồi độ ẩm ổn định rồi đo lại EC.`);
    } else if (moisture > 85) {
      warnings.push(`Đất đang bão hòa nước (${moisture.toFixed(1)}% > 85%), nồng độ ion có thể bị pha loãng.`);
    }

    const isAcidSulfateZone = (elevM !== null && elevM <= 15.0) || ec >= 1000.0;
    const veryAcid = ph < 4.5, acidic = ph >= 4.5 && ph < 5.5, mildAcid = ph >= 5.5 && ph < 6.5;
    const neutral = ph >= 6.5 && ph <= 7.5, alkMild = ph > 7.5 && ph <= 8.0, alkHigh = ph > 8.0;
    const saline = ec >= 2000, highSalt = ec >= 1500 && ec < 2000;
    const isStressDegraded = (ec >= ecStressCutoff) || (moisture < wp);
    const isLowSqi = !isStressDegraded && (
      (sqiVal != null && Number(sqiVal) < 45.0) ||
      (sqiVal == null && healthCode === "KEM")
    );
    const isLowEcSolution = !isStressDegraded && !isLowSqi && (ec > 0 && ec < 250.0) && !(npkLabOk && sqiVal != null && Number(sqiVal) >= 70.0);

    if (veryAcid) tags.push(isAcidSulfateZone ? `Chua phèn nặng (pH ${ph.toFixed(2)})` : `Chua nặng — Al³⁺ (pH ${ph.toFixed(2)})`);
    else if (acidic) tags.push(`Đất chua (pH ${ph.toFixed(2)})`);
    else if (mildAcid) tags.push(`Chua nhẹ (pH ${ph.toFixed(2)})`);
    else if (alkHigh) tags.push(`Kiềm mạnh (pH ${ph.toFixed(2)})`);
    else if (alkMild) tags.push(`Kiềm nhẹ (pH ${ph.toFixed(2)})`);
    if (saline) tags.push(`Nhiễm mặn / Dư muối (${ec.toFixed(0)} µS/cm)`);
    else if (highSalt) tags.push(`Tích tụ muối khoáng cao (${ec.toFixed(0)} µS/cm)`);
    if (isLowSqi) tags.push("Nghèo mùn / SQI thấp");
    else if (isLowEcSolution) tags.push("Dung dịch đất loãng khoáng hòa tan (EC thấp)");
    else if (healthCode === "KEM" && isStressDegraded) tags.push("Chất lượng đất suy giảm do stress mặn/hạn");
    if (moisture < wp) tags.push(`Khô hạn (< WP ${wp.toFixed(0)}%)`);
    else if ((!allowSat && moisture > Math.max(fc + 15, 80)) || (allowSat && moisture > 95)) tags.push("Ngập úng");

    let code = "DAT_TRUNG_TINH_ON_DINH", name = "Đất trung tính – Dinh dưỡng trung bình", match = "Đất canh tác phổ thông, chưa ghi nhận dấu hiệu chua mạnh hay nhiễm mặn";
    if (veryAcid && saline) {
      code = "DAT_CHUA_MAN";
      name = isAcidSulfateZone ? "Đất chua phèn mặn" : "Đất chua nặng kèm nhiễm mặn";
      match = "Thường gặp ở đất phù sa ven biển, đất nhiễm phèn mặn hoặc tích tụ muối lâu ngày";
    } else if (veryAcid && isAcidSulfateZone) {
      code = "DAT_NGHI_PHEN"; name = "Đất chua phèn nặng"; match = "Thường gặp ở vùng đất trũng đồng bằng (cao độ thấp) giàu tầng sinh phèn";
    } else if (saline) {
      code = "DAT_NHIEM_MAN"; name = "Đất nhiễm mặn / Dư thừa muối khoáng"; match = "Thường gặp ở vùng xâm nhập mặn hoặc đất canh tác tích tụ muối phân hóa học";
    } else if (veryAcid) {
      code = "DAT_CHUA_MANH"; name = "Đất chua nặng (ngộ độc Al³⁺ & cố định Lân)"; match = "Thường gặp ở đất đồi dốc, đất đỏ bazan hoặc đất xám bị rửa trôi kiềm lâu năm";
    } else if (alkHigh) {
      code = "DAT_KIEM_CAO"; name = "Đất kiềm mạnh / Giàu vôi"; match = "Thường gặp ở vùng đất đá vôi, đất khô hạn hoặc bón quá tay vôi/tro bếp";
    } else if (acidic) {
      code = "DAT_CHUA"; name = "Đất chua"; match = "Phổ biến ở đất đồi trung du và đất đỏ bazan (phù hợp cây ưa chua như Chè, Dứa, Cao su; cần vôi hóa với cây ưa trung tính)";
    } else if (alkMild) {
      code = "DAT_HOI_KIEM"; name = "Đất kiềm nhẹ"; match = "Thường gặp ở đất phù sa giàu khoáng kiềm hoặc vùng ít mưa";
    } else if (mildAcid && isLowSqi) {
      code = "DAT_BAC_MAU_CHUA"; name = "Đất chua nhẹ – Bạc màu"; match = "Thường gặp ở đất xám bạc màu, đất pha cát hoặc đất đồi nghèo mùn";
    } else if (mildAcid) {
      code = "DAT_CHUA_NHE"; name = "Đất chua nhẹ"; match = "Phổ biến ở đất đỏ bazan, đất phù sa cổ (thuận lợi cho đa số cây ăn trái và cây công nghiệp)";
    } else if (isLowSqi) {
      code = "DAT_BAC_MAU"; name = "Đất bạc màu / Nghèo dinh dưỡng"; match = "Thường gặp ở đất pha cát, thoát nước nhanh hoặc đất canh tác lâu chưa bồi bổ";
    } else if (neutral && ec >= 300 && ec < 1500 && healthCode === "TOT") {
      code = "DAT_TRUNG_TINH_TOT"; name = "Đất trung tính – Giàu dinh dưỡng"; match = "Tương đương nhóm đất thịt / đất phù sa màu mỡ, phù hợp đa số cây trồng";
    }
    const subregion = envCtx.source === "env_grid_vn_sea"
      ? resolveVnSoilSubregion(envCtx.grid_lat, envCtx.grid_lon, elevM, ph, ec)
      : null;
    if (subregion) match = String(subregion.label_vi);
    return { profile_code: code, profile_name: name, common_match: match, tags, measurement_warnings: warnings };
  }

  function synthesizeDiagnosis(moisture, temperature, ec, ph, healthCode, healthScore, hydraulics, stageAnalysis) {
    const envCtx = hydraulics?.env_context || {};
    const elevM = toFinite(envCtx.elev_m);
    const wp = Number(hydraulics?.wp_vol_pct ?? 20), fc = Number(hydraulics?.fc_vol_pct ?? 36);
    const [phOptMin, phOptMax, phAcMin, phAcMax] = resolvePhBounds(stageAnalysis);
    const allowSat = Boolean(stageAnalysis?.allow_saturated_moisture);
    const traits = { ...DEFAULT_CROP_TRAITS, ...(stageAnalysis?.crop_traits || {}) };
    const isFloodedPaddy = traits.water_regime === "flooded_paddy";
    const isAcidSulfateZone = (elevM !== null && elevM <= 15.0) || ec >= 1000.0;
    const cropViCtx = stageAnalysis?.crop_vi || "cây trồng";
    const stageViCtx = stageAnalysis?.growth_stage_vi || "canh tác";

    const ecLimit = stageAnalysis ? Number(stageAnalysis.target_ec_max_us ?? 2000) : 2000;
    const ecWarn = stageAnalysis ? Number(stageAnalysis.target_ec_warn_us ?? 1500) : 1500;
    const tMin = stageAnalysis ? Number(stageAnalysis.target_temp_min ?? 18) : 18;
    const tMax = stageAnalysis ? Number(stageAnalysis.target_temp_max ?? 33) : 33;
    const targetMMin = stageAnalysis ? Number(stageAnalysis.target_moisture_min_pct) : round(wp + 0.5 * Math.max(fc - wp, 1.0), 1);
    const targetMMax = stageAnalysis ? Number(stageAnalysis.target_moisture_max_pct) : round(fc, 1);

    const hasSalinity = (ec >= ecLimit) || (!isFloodedPaddy && ec >= 2000) || (isFloodedPaddy && ec >= 3000);
    const hasSevereSalinity = ec >= Math.max(2500.0, ecLimit * 1.4);
    const hasPhAcid = ph < phAcMin;
    const hasPhAlkaline = ph > phAcMax;
    const hasDrought = moisture < wp;
    const hasWaterlogging = (!allowSat && moisture > Math.max(fc + 15, 80)) || (allowSat && moisture > 95);
    const hasExcessWetFc = !allowSat && moisture > fc + 5;
    const hasHeatStress = temperature > Math.max(35, tMax + 3) || (temperature - tMax >= 4.0);
    const hasColdStress = temperature < Math.min(15, tMin - 4) || (tMin - temperature >= 4.0);
    const npkChk = (stageAnalysis?.parameter_checks || []).find((c) => c.key === "npk_balance");
    const hasNpkExcess = Boolean(npkChk && npkChk.status === "RISK" && !stageAnalysis?.npk_locked);

    const activeHazards = [];
    if (hasSalinity) activeHazards.push("salinity");
    if (hasPhAcid) activeHazards.push("ph_acid");
    if (hasPhAlkaline) activeHazards.push("ph_alkaline");
    if (hasDrought) activeHazards.push("drought");
    if (hasWaterlogging) activeHazards.push("waterlogging");
    if (hasHeatStress) activeHazards.push("heat_stress");
    if (hasColdStress) activeHazards.push("cold_stress");
    if (hasNpkExcess) activeHazards.push("npk_excess");

    const usedCategories = new Set();
    const queuedSteps = [];
    function addStep(category, priority, priorityVi, title, detail) {
      if (usedCategories.has(category)) return;
      usedCategories.add(category);
      queuedSteps.push({ category, priority, priority_vi: priorityVi, title, detail });
    }
    const kbVarsCommon = {
      moisture, temperature, temp: temperature, ec, ec_limit: ecLimit, ec_max: ecLimit, ec_warn: ecWarn,
      ph, ph_opt_min: phOptMin, ph_opt_max: phOptMax, ph_acute_min: phAcMin, fc, wp,
      t_min: tMin, t_max: tMax, target_m_min: targetMMin, target_m_max: targetMMax,
      crop_vi: cropViCtx, stage_vi: stageViCtx.toLowerCase()
    };
    function addKbStep(intent, extraCtx = null, extraVars = null, severity = null) {
      const ctx = extraCtx ? { ...traits, ...extraCtx } : traits;
      const v = extraVars ? { ...kbVarsCommon, ...extraVars } : kbVarsCommon;
      const st = renderIntervention(intent, ctx, v, severity);
      if (st) addStep(st.category, st.priority, st.priority_vi, st.title, st.detail);
      return st;
    }
    function addThermalIntervention(severe = true) {
      const iv = selectIntervention(hasHeatStress ? "thermal_heat" : "thermal_cold", traits);
      if (!iv) return;
      addStep(
        "thermal",
        severe ? "KHAN_CAP" : "THEO_DOI",
        severe ? "Khẩn cấp" : "Theo dõi",
        formatIvTemplate(severe ? iv.title_severe_vi : iv.title_mild_vi, kbVarsCommon),
        formatIvTemplate(severe ? iv.detail_severe_vi : iv.detail_mild_vi, kbVarsCommon)
      );
    }

    const isAcute = ["salinity", "ph_acid", "ph_alkaline", "drought", "waterlogging", "heat_stress", "cold_stress"].some((h) => activeHazards.includes(h));
    let primaryRisk, riskLevel, title, summary, prereq = null, plan = [];

    if (isAcute) {
      const isMulti = activeHazards.length >= 2;
      riskLevel = (hasSevereSalinity || (ec >= 2000 && (hasWaterlogging || hasPhAcid || hasHeatStress))) ? "CRITICAL" : "HIGH";

      if (hasSalinity && (hasWaterlogging || hasExcessWetFc)) {
        const swIv = selectIntervention("salinity_wet_drain", { ...traits, has_ph_acid: hasPhAcid });
        primaryRisk = formatIvTemplate(swIv.primary_risk_vi, kbVarsCommon);
        title = formatIvTemplate(swIv.overall_title_vi, kbVarsCommon);
        summary = formatIvTemplate(swIv.overall_summary_vi, kbVarsCommon);
        prereq = formatIvTemplate(swIv.crop_prerequisite_note_vi, kbVarsCommon);
        addKbStep("salinity_wet_drain", { has_ph_acid: hasPhAcid });
        if (hasPhAcid) {
          addKbStep("npk_lock", { lock_context: "acid_saline" });
          addKbStep("ph_acid_correction", { ph_context: "after_wet_salinity" });
          if (hasHeatStress || hasColdStress) addThermalIntervention(true);
          addKbStep("salinity_monitoring", { monitor_context: "acid_wet_salinity" });
        } else {
          addKbStep("npk_lock", { lock_context: "wet_saline" });
          if (hasPhAlkaline) addKbStep("ph_alkaline", { ph_context: "after_wet_salinity" });
          if (hasHeatStress || hasColdStress) addThermalIntervention(true);
          addKbStep("salinity_monitoring", { monitor_context: "wet_salinity" });
        }
      } else if (hasDrought) {
        if (isMulti) {
          const partsVi = [`Khô hạn dưới WP (${moisture.toFixed(1)}% < ${wp.toFixed(1)}%)`];
          const stressTags = [], actionTags = ["Cứu Ẩm"];
          const summaryActions = [`tưới cứu ẩm chia nhiều đợt nhỏ đưa độ ẩm về ${targetMMin.toFixed(0)}–${targetMMax.toFixed(0)}%`];
          if (hasSalinity) {
            partsVi.push(`EC cao (${ec.toFixed(0)} >= ${ecLimit.toFixed(0)} µS/cm)`);
            stressTags.push("Mặn"); actionTags.push("Rửa Mặn"); summaryActions.push("ngưng phân hóa học để rửa loãng muối");
          }
          if (hasHeatStress) {
            partsVi.push(`Sốc nhiệt tầng rễ (${temperature.toFixed(1)}°C)`);
            stressTags.push("Nhiệt"); actionTags.push("Giải Nhiệt"); summaryActions.push("giải nhiệt tầng rễ");
          } else if (hasColdStress) {
            partsVi.push(`Sốc lạnh tầng rễ (${temperature.toFixed(1)}°C)`);
            stressTags.push("Lạnh"); actionTags.push("Giữ Ấm"); summaryActions.push("giữ ấm tầng rễ");
          }
          if (hasPhAcid) {
            partsVi.push(`Chua mạnh (pH ${ph.toFixed(2)})`);
            stressTags.push("Chua"); actionTags.push("Khử Chua"); summaryActions.push("bón vôi khử chua");
          }
          if (hasPhAlkaline) {
            partsVi.push(`Kiềm cao (pH ${ph.toFixed(2)})`);
            stressTags.push("Kiềm"); actionTags.push("Hạ Kiềm"); summaryActions.push("hạ độ kiềm đất");
          }
          primaryRisk = "Đa hiểm họa: " + partsVi.join(" + ");
          const stressPhrase = stressTags.length ? `Stress ${stressTags.join(" / ")}` : "Rủi Ro Kép";
          title = `Cảnh Báo Khẩn: Đất Khô Hạn Kèm ${stressPhrase} – ${actionTags.join(" & ")} Ngay`;
          summary = `Đất đang chịu stress kép: ${partsVi.join("; ")}. Cần ${summaryActions.join(", ")} ngay lập tức.`;
        } else {
          primaryRisk = `Khô hạn nghiêm trọng – Dưới điểm héo WP (${wp.toFixed(1)}%)`;
          title = "Cảnh Báo: Đất Khô Hạn Dưới Điểm Héo – Cần Tưới Cấp Nước Khẩn Cấp";
          summary = `Độ ẩm đất tụt xuống ${moisture.toFixed(1)}%, thấp hơn điểm héo vĩnh viễn của nền đất (WP = ${wp.toFixed(1)}%), làm tê liệt hoạt động rễ tơ. Cần kích hoạt ngay tưới giữ ẩm trước khi bón bất kỳ phân khoáng nào để tránh xót rễ.`;
        }
        const prereqExtras = [];
        if (hasSalinity) prereqExtras.push("EC");
        if (hasPhAcid || hasPhAlkaline) prereqExtras.push("pH");
        if (hasHeatStress || hasColdStress) prereqExtras.push("nhiệt độ");
        const prereqExtraClause = prereqExtras.length ? ` và ổn định ${prereqExtras.join("/")}` : "";
        prereq = `⚠️ Điều kiện tiên quyết: Độ ẩm đất dưới điểm héo (${moisture.toFixed(1)}% < WP ${wp.toFixed(1)}%). Cần tưới ẩm lên tối thiểu ${targetMMin.toFixed(0)}% (về dải ${targetMMin.toFixed(0)}–${targetMMax.toFixed(0)}%)${prereqExtraClause} trước khi bón phân.`;
        addKbStep("drought", { scope: "diagnosis" });
        if (hasSalinity || hasNpkExcess) {
          addKbStep("npk_lock", { lock_context: hasSalinity ? "drought_saline" : "drought_npk_excess" });
        }
        if (hasHeatStress || hasColdStress) addThermalIntervention(true);
        else addKbStep("drought_mulch");
        if (hasPhAcid) addKbStep("ph_acid_correction", { ph_context: "with_drought" });
        else if (hasPhAlkaline) addKbStep("ph_alkaline", { ph_context: "with_drought" });
        addKbStep("drought_recovery", { ec_condition: (ec > 0 && ec < 200.0) ? "LOW_MINERAL_DISSOLVED" : "OPTIMAL" });
      } else if (hasSalinity) {
        const salIv = selectIntervention("salinity_flush", traits);
        primaryRisk = `Nhiễm mặn / Muối hòa tan cao (EC ${ec.toFixed(0)} >= ${ecLimit.toFixed(0)} µS/cm) – Nguy cơ cháy rễ & giảm năng suất`;
        title = "Cảnh Báo: Đất Nhiễm Mặn Cao – Cần Ưu Tiên Rửa Mặn Khẩn Cấp";
        summary = `Chỉ số độ dẫn điện EC tăng lên ${ec.toFixed(0)} µS/cm (vượt ngưỡng an toàn ${ecLimit.toFixed(0)} µS/cm của ${cropViCtx}), tạo áp suất thẩm thấu ngược khiến rễ cây mất nước và suy giảm năng suất mạnh. TUYỆT ĐỐI KHÔNG bón thêm phân hóa học lúc này; tập trung xả nước ngọt rửa mặn trước.`;
        prereq = `⚠️ Điều kiện tiên quyết: Đất đang nhiễm mặn nghiêm trọng (EC = ${ec.toFixed(0)} µS/cm). BẮT BUỘC xả rửa mặn đưa EC về dưới ${ecWarn.toFixed(0)} µS/cm trước khi xuống giống hoặc bón phân.`;
        if (salIv) {
          addStep("water_salinity", "KHAN_CAP", "Khẩn cấp", formatIvTemplate(salIv.title_severe_vi, kbVarsCommon), formatIvTemplate(salIv.detail_severe_vi, kbVarsCommon));
        }
        addKbStep("npk_lock", { lock_context: "saline_solo" });
        if (hasPhAcid) addKbStep("ph_acid_correction", { ph_context: "after_salinity" });
        else if (hasPhAlkaline) addKbStep("ph_alkaline", { ph_context: "after_salinity" });
        if (hasHeatStress || hasColdStress) addThermalIntervention(true);
        addKbStep("salinity_monitoring", { monitor_context: "salinity_solo" });
        addKbStep("salinity_recovery");
      } else if (hasPhAcid) {
        const soilAcidType = isAcidSulfateZone ? "acid_sulfate" : "upland_acid";
        const acidIv = selectIntervention("ph_acid_profile", { ...traits, soil_acid_type: soilAcidType });
        primaryRisk = formatIvTemplate(acidIv.primary_risk_vi, kbVarsCommon);
        title = formatIvTemplate(acidIv.overall_title_vi, kbVarsCommon);
        summary = formatIvTemplate(acidIv.overall_summary_vi, kbVarsCommon);
        prereq = formatIvTemplate(acidIv.crop_prerequisite_note_vi, kbVarsCommon);
        if (hasWaterlogging) addKbStep("waterlogging_before_lime");
        addKbStep("ph_acid_profile", { soil_acid_type: soilAcidType });
        addKbStep("npk_lock", { lock_context: "acid_solo" });
        addKbStep("ph_acid_recovery");
      } else if (hasPhAlkaline) {
        const alkIv = selectIntervention("ph_alkaline", { ...traits, ph_context: "acute_solo" });
        primaryRisk = formatIvTemplate(alkIv.primary_risk_vi, kbVarsCommon);
        title = formatIvTemplate(alkIv.overall_title_vi, kbVarsCommon);
        summary = formatIvTemplate(alkIv.overall_summary_vi, kbVarsCommon);
        prereq = formatIvTemplate(alkIv.crop_prerequisite_note_vi, kbVarsCommon);
        addKbStep("ph_alkaline", { ph_context: "acute_solo" });
        addKbStep("ph_alkaline_recovery");
        addKbStep("ph_alkaline_monitoring");
      } else if (hasWaterlogging) {
        const wlIv = selectIntervention("waterlogging", { ...traits, scope: "diagnosis" });
        primaryRisk = formatIvTemplate(wlIv.primary_risk_vi, kbVarsCommon);
        title = formatIvTemplate(wlIv.overall_title_vi, kbVarsCommon);
        summary = formatIvTemplate(wlIv.overall_summary_vi, kbVarsCommon);
        prereq = formatIvTemplate(wlIv.crop_prerequisite_note_vi, kbVarsCommon);
        addKbStep("waterlogging", { scope: "diagnosis" });
        addKbStep("waterlogging_monitoring");
        addKbStep("waterlogging_recovery");
      } else {
        if (hasHeatStress) {
          primaryRisk = `Sốc nhiệt tầng rễ (${temperature.toFixed(1)}°C > ${tMax.toFixed(0)}°C)`;
          title = isFloodedPaddy
            ? "Cảnh Báo: Nhiệt Độ Tầng Rễ Quá Cao – Điều Tiết Nước Ruộng Hạ Nhiệt Ngay"
            : "Cảnh Báo: Nhiệt Độ Đất Quá Cao – Cần Giải Nhiệt Tầng Rễ Ngay";
          summary = `Nhiệt độ tầng rễ đạt ${temperature.toFixed(1)}°C vượt ngưỡng chịu nhiệt (${tMax.toFixed(0)}°C) của ${cropViCtx}, làm suy rễ và tăng nguy cơ lép hạt/rối loạn sinh lý. `
            + (isFloodedPaddy ? "Cần tháo bớt nước nóng và lưu thông nước mát vào ruộng kịp thời." : "Cần tủ gốc giữ mát, che nắng và phun sương hạ nhiệt kịp thời.");
          addThermalIntervention(true);
        } else {
          primaryRisk = `Nhiệt độ tầng rễ quá lạnh (${temperature.toFixed(1)}°C < ${tMin.toFixed(0)}°C)`;
          title = isFloodedPaddy
            ? "Cảnh Báo: Nhiệt Độ Tầng Rễ Quá Lạnh – Giữ Mực Nước Ruộng Giữ Ấm"
            : "Cảnh Báo: Đất Quá Lạnh – Cần Tủ Gốc Giữ Ấm Tầng Rễ";
          summary = `Nhiệt độ đất tụt xuống ${temperature.toFixed(1)}°C (< ${tMin.toFixed(0)}°C) làm giảm mạnh hoạt động rễ của ${cropViCtx}. `
            + (isFloodedPaddy ? "Cần duy trì mực nước ruộng 5–8 cm làm lớp đệm giữ ấm vùng rễ và đòng." : "Cần tủ gốc giữ ấm và chỉ tưới lượng nhỏ vào buổi sáng có nắng.");
          addThermalIntervention(true);
        }
        addStep("monitoring", "THEO_DOI", "Theo dõi", "Theo dõi lại nhiệt độ đất và độ ẩm sau điều tiết", "Đo lại nhiệt độ tầng rễ ở khung giờ trưa/sáng sớm để điều chỉnh kịp thời.");
      }
      plan = queuedSteps.map((st, idx) => ({ step: idx + 1, priority: st.priority, priority_vi: st.priority_vi, title: st.title, detail: st.detail }));
    } else {
      const sqiDisplay = hydraulics?.sqi_score != null ? Number(hydraulics.sqi_score) : healthScore;
      let protoIntent, protoCtx;
      if ((ec > 0 && ec < 250) && (hydraulics?.sqi_score != null && Number(hydraulics.sqi_score) >= 45.0) && healthCode !== "KEM") {
        protoIntent = "low_ec_rich_soc";
        protoCtx = { ...traits, soil_fertility_state: "HIGH_SQI_LOW_EC", soil_health_code: healthCode };
      } else if (healthCode === "KEM" || (ec > 0 && ec < 250)) {
        protoIntent = "low_sqi_poor_soc";
        protoCtx = { ...traits, soil_fertility_state: "LOW_SQI_POOR", soil_health_code: healthCode };
      } else if (healthCode === "TRUNG_BINH" || healthScore < 75) {
        protoIntent = "moderate_soil";
        protoCtx = { ...traits, soil_fertility_state: "MODERATE", soil_health_code: healthCode };
      } else {
        protoIntent = "optimal_soil";
        protoCtx = { ...traits, soil_fertility_state: "GOOD", soil_health_code: healthCode };
      }
      const proto = selectIntervention(protoIntent, protoCtx);
      const protoVars = { ...kbVarsCommon, sqi_display: sqiDisplay };
      primaryRisk = formatIvTemplate(proto.primary_risk_vi, protoVars);
      riskLevel = String(proto.risk_level);
      title = formatIvTemplate(proto.overall_title_vi, protoVars);
      summary = formatIvTemplate(proto.overall_summary_vi, protoVars);
      prereq = proto.crop_prerequisite_note_vi ? formatIvTemplate(proto.crop_prerequisite_note_vi, protoVars) : null;
      plan = (proto.steps || []).map((st, idx) => ({
        step: idx + 1,
        priority: st.priority,
        priority_vi: st.priority_vi,
        title: formatIvTemplate(st.title_vi, protoVars),
        detail: formatIvTemplate(st.detail_vi, protoVars)
      }));
    }

    if (stageAnalysis) {
      const cVi = stageAnalysis.crop_vi, sVi = stageAnalysis.growth_stage_vi;
      const sSt = stageAnalysis.stage_status, sSc = stageAnalysis.stage_score;
      const warns = stageAnalysis.stage_warnings || [];
      const acts = stageAnalysis.recommended_actions || [];
      const tMinSt = stageAnalysis.target_moisture_min_pct, tMaxSt = stageAnalysis.target_moisture_max_pct;
      const mTargetPhrase = (isFloodedPaddy && allowSat && stageAnalysis.target_moisture_label_vi)
        ? String(stageAnalysis.target_moisture_label_vi)
        : `${tMinSt.toFixed(0)}–${tMaxSt.toFixed(0)}%`;
      const failedLabels = (stageAnalysis.failed_metrics || []).map((m) => m.label_vi).filter(Boolean);
      const dynamicFailedPhrase = failedLabels.length
        ? `Cần xử lý ${failedLabels.join(", ")} cho ${cVi} (${sVi})`
        : `Cần điều chỉnh điều kiện đất cho ${cVi} (${sVi})`;

      if (isAcute) {
        summary = `${summary} [Bối cảnh vụ mùa: ${cVi} đang ở giai đoạn ${sVi.toLowerCase()} — cần xử lý khẩn sự cố đất trước khi quay lại chăm sóc giai đoạn.]`;
        for (const sa of acts) {
          const saCat = sa.category || "stage_care";
          if (usedCategories.has(saCat)) continue;
          if (saCat === "salinity" && (usedCategories.has("water_salinity") || usedCategories.has("npk_lock"))) continue;
          if (saCat === "npk_excess" && usedCategories.has("npk_lock")) continue;
          plan.push({
            step: plan.length + 1,
            priority: sa.priority === "KHAN_CAP" ? "BOI_DUONG" : (sa.priority || "THEO_DOI"),
            priority_vi: sa.priority === "KHAN_CAP" ? "Sau cấp cứu" : (sa.priority_vi || "Theo dõi"),
            title: sa.title || "",
            detail: sa.detail || ""
          });
          usedCategories.add(saCat);
          break;
        }
      } else {
        if (sSt === "RISK") {
          primaryRisk = warns[0] || dynamicFailedPhrase;
          if (riskLevel !== "CRITICAL" && riskLevel !== "HIGH") riskLevel = "HIGH";
          title = `Cần Điều Chỉnh Ngay Cho ${cVi} — Giai Đoạn ${sVi}`;
          summary = `Điểm phù hợp giai đoạn ${sVi.toLowerCase()} của ${cVi} đạt ${sSc.toFixed(0)}/100. ${warns.slice(0, 2).join(" ")} Mục tiêu độ ẩm trên nền đất hiện tại là ${mTargetPhrase} (đang đo ${moisture.toFixed(1)}%).`.trim();
        } else if (sSt === "ATTENTION") {
          primaryRisk = warns[0] || dynamicFailedPhrase;
          if (riskLevel === "LOW") riskLevel = "MEDIUM";
          title = `${cVi} (${sVi}) — Cần Tinh Chỉnh Nhẹ Điều Kiện Đất`;
          summary = `Đất tương đối ổn định nhưng còn chỉ số lệch nhẹ (${failedLabels.length ? failedLabels.join(", ") : "theo giai đoạn"}) so với chuẩn giai đoạn ${sVi.toLowerCase()} của ${cVi} (điểm giai đoạn ${sSc.toFixed(0)}/100; ẩm mục tiêu ${mTargetPhrase}). ${stageAnalysis.care_focus_vi}`.trim();
        } else {
          riskLevel = "LOW";
          primaryRisk = "Không có rủi ro (Thổ nhưỡng đạt chuẩn lý tưởng)";
          prereq = null;
          title = `${cVi} (${sVi}) — Thổ Nhưỡng Đạt Chuẩn Tốt`;
          summary = `Đất đang đáp ứng rất tốt giai đoạn ${sVi.toLowerCase()} của ${cVi} (điểm giai đoạn ${sSc.toFixed(0)}/100, ẩm ${moisture.toFixed(1)}% đạt chuẩn ${mTargetPhrase}, pH ${ph.toFixed(2)}, EC ${ec.toFixed(0)} µS/cm). ${stageAnalysis.care_focus_vi}`.trim();
        }
        if (acts.length) plan = acts.map((a, idx) => ({ step: idx + 1, priority: a.priority, priority_vi: a.priority_vi, title: a.title, detail: a.detail }));
      }
    }

    return { primary_risk: primaryRisk, risk_level: riskLevel, overall_title: title, overall_summary: summary, crop_prerequisite_note: prereq, action_plan: plan };
  }

  function buildDiagnosticFacts(moisture, temperature, ec, ph, hydraulics, stageAnalysis) {
    if (stageAnalysis && stageAnalysis.diagnostic_facts) {
      return { ...stageAnalysis.diagnostic_facts };
    }
    const envCtx = hydraulics?.env_context || {};
    const wp = Number(hydraulics?.wp_vol_pct ?? 18.0);
    const fc = Number(hydraulics?.fc_vol_pct ?? 36.0);
    const madp = Number(hydraulics?.madp_vol_pct ?? (wp + 0.5 * Math.max(fc - wp, 5.0)));
    const sqiF = toFinite(hydraulics?.sqi_score);

    const ecCondition = ec >= 2000 ? "SALINE_RISK" : (ec >= 1500 ? "SALINE_WARNING" : ((ec > 0 && ec < 200) ? "LOW_MINERAL_DISSOLVED" : "OPTIMAL"));
    const moistureCondition = moisture < wp ? "DROUGHT_BELOW_WP" : (moisture < madp ? "DEFICIT" : ((moisture > Math.max(fc + 12, 82) || moisture > 85) ? "WATERLOGGED_RISK" : (moisture > fc ? "EXCESS_WET" : "OPTIMAL")));
    const phCondition = ph < 4.5 ? "ACID_RISK" : (ph < 5.5 ? "ACID_WARNING" : (ph > 8.0 ? "ALKALINE_RISK" : (ph > 7.5 ? "ALKALINE_WARNING" : "OPTIMAL")));
    const thermalCondition = temperature > 35 ? "HEAT_RISK" : (temperature < 15 ? "COLD_RISK" : (temperature > 32 ? "HEAT_WARNING" : (temperature < 18 ? "COLD_WARNING" : "OPTIMAL")));
    const lockCodes = [];
    if (moisture < wp) lockCodes.push("DROUGHT_BELOW_WP");
    if (ph < 5.0) lockCodes.push("ACID_TOXICITY");
    if (ec >= 2000) lockCodes.push("SALINITY_EXCESS");
    let soilFertilityState = "MODERATE";
    if (ec >= 1500 || moisture < wp) soilFertilityState = "STRESS_DEGRADED";
    else if (sqiF !== null && sqiF < 45.0) soilFertilityState = "LOW_SQI_POOR";
    else if (ec > 0 && ec < 250.0) soilFertilityState = "HIGH_SQI_LOW_EC";
    else if (sqiF !== null && sqiF >= 66.67) soilFertilityState = "GOOD";

    return {
      ec_condition: ecCondition,
      moisture_condition: moistureCondition,
      ph_condition: phCondition,
      thermal_condition: thermalCondition,
      npk_locked: lockCodes.length > 0,
      npk_lock_reason_codes: lockCodes,
      soil_fertility_state: soilFertilityState,
      soil_texture_source: String(envCtx.texture_source || "soilgrids_0p05"),
      soil_texture_override: envCtx.soil_texture_override ?? null
    };
  }

  function evaluate(input) {
    if (!ready) throw new Error("Engine chưa giải nén xong.");
    const moisture = Number(input.moisture), temperature = Number(input.temperature);
    const ec = Number(input.ec), ph = Number(input.ph);
    const n = input.nitrogen !== undefined && input.nitrogen !== null ? Number(input.nitrogen) : (input.n !== undefined && input.n !== null ? Number(input.n) : null);
    const p = input.phosphorus !== undefined && input.phosphorus !== null ? Number(input.phosphorus) : (input.p !== undefined && input.p !== null ? Number(input.p) : null);
    const k = input.potassium !== undefined && input.potassium !== null ? Number(input.potassium) : (input.k !== undefined && input.k !== null ? Number(input.k) : null);
    const lat = toFinite(input.latitude), lon = toFinite(input.longitude);
    const targetCropId = input.target_crop_id ? String(input.target_crop_id).trim() : null;
    const growthStage = input.growth_stage ? String(input.growth_stage).trim().toLowerCase() : null;
    const plantingYear = toFinite(input.planting_year);
    const currentYear = toFinite(input.current_year);
    const days = toFinite(input.days_since_planting);
    const soilTextureOverride = input.soil_texture_override ? String(input.soil_texture_override).trim() : null;

    const hwErr = checkHardwareError(moisture, temperature, ec, ph, n, p, k);
    if (hwErr) return hwErr;

    const rawSamples = Array.isArray(input.raw_samples) && input.raw_samples.length > 0
      ? input.raw_samples
      : [{ moisture, temperature, ec_us: ec, ph_raw: ph }];

    const sg = runSensorGuard(rawSamples);
    const validProb = sg.probabilities.VALID_SOIL ?? 0;
    let isAnom = false;
    if (sg.status !== "VALID_SOIL") {
      if (sg.window_size >= 3) isAnom = true;
      else isAnom = (sg.status === "IN_AIR" || sg.status === "WATER_OR_FAULT") && sg.confidence >= 0.80;
    }

    const sq = predictSoilQuality(moisture, temperature, ec, ph, lat, lon, soilTextureOverride);
    const npkIsLab = Boolean(input.npk_is_lab_verified);
    const stageAnalysis = (growthStage && (targetCropId || growthStage === "fallow_prep"))
      ? analyzeStage(
          targetCropId, growthStage, moisture, temperature, ec, ph, n, p, k, sq,
          days !== null ? Math.round(days) : null, npkIsLab,
          plantingYear !== null ? Math.round(plantingYear) : null,
          currentYear !== null ? Math.round(currentYear) : null
        )
      : null;
    const allowSat = Boolean(stageAnalysis?.allow_saturated_moisture);

    // Đồng bộ Hero Score không phạt kép pH/EC + gỡ phần phạt pH nền cho cây ưa chua (acidophilic) khi pH đạt chuẩn cây
    let baseHealthScore, healthScore;
    if (stageAnalysis) {
      let sqiForCrop = Number(sq.sqi_score);
      const stTraits = stageAnalysis.crop_traits || {};
      const tPhMin = Number(stageAnalysis.target_ph_min ?? 5.5);
      const tPhMax = Number(stageAnalysis.target_ph_max ?? 7.0);
      if (stTraits.ph_group === "acidophilic") {
        let phRecoveryRatio = 0.0;
        if (ph >= tPhMin && ph <= tPhMax) {
          phRecoveryRatio = 1.0;
        } else if (ph >= tPhMin - 0.5 && ph < tPhMin) {
          phRecoveryRatio = Math.max(0.0, 1.0 - (tPhMin - ph) / 0.5);
        }
        if (phRecoveryRatio > 0.0) {
          const phShapObj = (sq.shap_attributions || []).find((x) => x.feature === "ph_h2o");
          const phShap = phShapObj ? Number(phShapObj.shap_value) : 0.0;
          sqiForCrop = clip(sqiForCrop + Math.max(0.0, -phShap) * phRecoveryRatio, 0, 100);
        }
      }
      baseHealthScore = round(clip(sqiForCrop, 0, 100), 1);
      healthScore = round(clip(Math.min(sqiForCrop, Number(stageAnalysis.stage_score)), 0, 100), 1);
    } else {
      let baseScore = sq.sqi_score;
      if (moisture < sq.wp_vol_pct || (!allowSat && moisture > 85) || (allowSat && moisture > 95)) baseScore -= 15;
      if (temperature > 35 || temperature < 15) baseScore -= 15;
      baseHealthScore = round(clip(baseScore, 0, 100), 1);
      healthScore = baseHealthScore;
    }
    const healthCode = classifySqiTier(healthScore).health_code;
    const hasAcuteStressLabel = (ec >= 1500) || (moisture < sq.wp_vol_pct) || (ph < 5) || (ph > 8) || (temperature > 35) || (temperature < 15) || Boolean(stageAnalysis && stageAnalysis.stage_status === "RISK");
    const healthLabelVi = (healthCode === "KEM" && hasAcuteStressLabel)
      ? "Đất gặp rủi ro nghiêm trọng – Cần xử lý khẩn"
      : V2_HEALTH_LABELS_VI[healthCode];

    const topShap = sq.shap_attributions.filter((f) => Math.abs(f.shap_value) > 1e-4).slice(0, 5);

    // Model 1 + Biophysical Post-Filter (1:1 với evaluator.py)
    const allScoredRaw = scoreAllCrops(lat, lon, ph);
    const allScoredAdj = applyPhysiologicalPostFilter(allScoredRaw, ec, ph, sq.env_context);
    const topCrops = allScoredAdj.slice(0, 5).map((c, idx) => ({ ...c, rank: idx + 1 }));
    const groupedCrops = {
      perennial_strategic: allScoredAdj.filter((c) => c.risk_tier === "perennial_high_capex").slice(0, 3).map((c, idx) => ({ ...c, rank: idx + 1 })),
      short_mid_rotation: allScoredAdj.filter((c) => c.risk_tier !== "perennial_high_capex").slice(0, 3).map((c, idx) => ({ ...c, rank: idx + 1 }))
    };

    const pillars = evaluatePillars(moisture, temperature, ec, ph, healthCode, allowSat, sq, stageAnalysis);
    const profile = classifySoilProfile(moisture, ec, ph, healthCode, sq, stageAnalysis);
    if (isAnom && sg.window_size >= 3) {
      profile.measurement_warnings.push(`${SENSOR_GUARD_NOTES_VI[sg.status]} (mẫu=${sg.window_size}, độ tin cậy=${(sg.confidence * 100).toFixed(1)}%).`);
    }
    const diag = synthesizeDiagnosis(moisture, temperature, ec, ph, healthCode, healthScore, sq, stageAnalysis);
    const anomNoteVi = isAnom ? SENSOR_GUARD_NOTES_VI[sg.status] : SENSOR_GUARD_NOTES_VI.VALID_SOIL;
    const sgAnomalyTriggered = Boolean(isAnom && !sg.is_valid_soil && Number(sg.confidence) >= 0.85 && Number(sg.window_size || 1) >= 3);
    if (sgAnomalyTriggered) {
      const sgKb = selectIntervention("sensor_guard_anomaly", {});
      if (sgKb) {
        const sgVars = {
          guard_status: String(sg.status || "DRIFT_OR_STUCK_SENSOR"),
          guard_conf_pct: round(Number(sg.confidence) * 100.0, 1),
          guard_note: anomNoteVi
        };
        const sgStep = {
          step: 1,
          priority: sgKb.priority || "KHAN_CAP",
          priority_vi: sgKb.priority_vi || "Khẩn cấp",
          title: formatIvTemplate(sgKb.title_vi, sgVars),
          detail: formatIvTemplate(sgKb.detail_vi, sgVars)
        };
        diag.action_plan = [sgStep, ...(diag.action_plan || []).map((st, idx) => ({ ...st, step: idx + 2 }))];
        diag.primary_risk = formatIvTemplate(sgKb.primary_risk_vi, sgVars);
        diag.overall_title = formatIvTemplate(sgKb.overall_title_vi, sgVars);
        diag.overall_summary = formatIvTemplate(sgKb.summary_prefix_vi, sgVars) + diag.overall_summary;
        if (diag.risk_level !== "HIGH" && diag.risk_level !== "CRITICAL") {
          diag.risk_level = "HIGH";
        }
      }
    }
    const diagnosticFacts = buildDiagnosticFacts(moisture, temperature, ec, ph, sq, stageAnalysis);
    const finalHealthLabelVi = resolveHealthLabelVi(
      healthCode,
      diag.risk_level,
      Boolean(diagnosticFacts.npk_locked),
      diagnosticFacts.npk_lock_reason_codes || [],
      sgAnomalyTriggered
    );
    const [measurementMetadata, confidenceAdvisoryVi] = buildMeasurementMetadataAndAdvisory(
      moisture, ec, sq, npkIsLab, sgAnomalyTriggered
    );
    const targetMatch = targetCropId ? allScoredAdj.find((c) => c.crop_id === targetCropId) : null;
    const targetEval = targetMatch ? buildTargetCropAdvisory(targetMatch, diag.risk_level, diag.crop_prerequisite_note, stageAnalysis) : null;

    return {
      is_hardware_error: false,
      status: "SUCCESS",
      telemetry_clean: { moisture, temperature, ec, ph, n, p, k },
      sensor_guard: sg,
      anomaly_detection: {
        is_anomaly: isAnom,
        anomaly_score: round(1 - validProb, 4),
        guard_status: sg.status,
        note: anomNoteVi
      },
      soil_health: {
        code: healthCode,
        label_vi: finalHealthLabelVi,
        base_health_score: baseHealthScore,
        health_score: healthScore,
        model_version: MANIFEST.soil_meta.model_version
      },
      shap_top_factors: topShap,
      soil_hydraulics: sq,
      crop_recommendations: topCrops,
      crop_recommendations_by_group: groupedCrops,
      target_crop_evaluation: targetEval,
      stage_soil_analysis: stageAnalysis,
      diagnostic_facts: diagnosticFacts,
      measurement_metadata: measurementMetadata,
      confidence_advisory_vi: confidenceAdvisoryVi,
      model_b_version: MANIFEST.crop_meta.model_version,
      pillars,
      soil_profile: profile,
      ...diag
    };
  }

  return { init, evaluate, isReady: () => ready };
})();

// ==================== UI CONTROLLER & BATCH BENCHMARK RUNNER ====================
(function () {
  if (typeof document === "undefined") return; // Allow Node.js parity import

  function makeBatchSamples(mode, m, t, ec, ph) {
    if (mode === "single_1") return [{ moisture: m, temperature: t, ec, ph }];
    if (mode === "stuck_10") return Array.from({ length: 10 }, () => ({ moisture: m, temperature: t, ec, ph }));
    if (mode === "water_10") {
      return Array.from({ length: 10 }, (_, i) => ({
        moisture: 100.0, temperature: +(t + (i % 3) * 0.1).toFixed(2),
        ec: +(180 + (i % 4) * 2).toFixed(1), ph: +(7.1 + (i % 2) * 0.02).toFixed(2)
      }));
    }
    if (mode === "air_10") {
      return Array.from({ length: 10 }, (_, i) => ({
        moisture: +(0.2 + (i % 2) * 0.1).toFixed(2), temperature: +(29.5 + (i % 3) * 0.1).toFixed(2),
        ec: 0, ph: 7.0
      }));
    }
    // valid_10
    const mo = [-0.6,-0.3,0,0.4,0.2,-0.2,0.5,0.1,-0.4,0.3];
    const to = [-0.2,-0.1,0,0.1,0.2,0,-0.1,0.1,0.2,-0.2];
    const eo = [-12,-5,4,10,-8,6,14,-4,2,-7];
    const po = [-0.04,0.02,0,-0.02,0.05,0.01,-0.03,0.03,-0.01,0.02];
    return Array.from({ length: 10 }, (_, i) => ({
      moisture: +(m + mo[i]).toFixed(2), temperature: +(t + to[i]).toFixed(2),
      ec: Math.max(0, +(ec + eo[i]).toFixed(1)), ph: +(ph + po[i]).toFixed(3)
    }));
  }

  const PRESETS = [
    { name: "Test 1: Sầu riêng Ra bông 25.5% + Lab N=95", moisture: 25.5, temp: 27, ec: 600, ph: 5.8, n: 95, p: 35, k: 120, labNpk: true, lat: 10.925, lon: 107.385, crop: "durian", stage: "flowering", days: "", sg: "valid_10" },
    { name: "Test 2: Bẫy chua pH 4.4 (Khóa NPK)", moisture: 22, temp: 27, ec: 600, ph: 4.4, n: 65, p: 28, k: 90, labNpk: false, lat: 10.925, lon: 107.385, crop: "durian", stage: "vegetative", days: "", sg: "valid_10" },
    { name: "Test 3: Đất trống Xuân Lộc (Đồng Nai)", moisture: 31, temp: 27, ec: 420, ph: 5.6, n: 50, p: 20, k: 80, labNpk: false, lat: 10.925, lon: 107.385, crop: "", stage: "", days: "", sg: "valid_10" },
    { name: "Sầu riêng · Cây con (EC 1100)", moisture: 32, temp: 26.5, ec: 1100, ph: 6.0, n: 45, p: 28, k: 70, labNpk: false, lat: 12.67, lon: 108.04, crop: "durian", stage: "seedling", days: "20", sg: "valid_10" },
    { name: "Lúa ĐBSCL · Đẻ nhánh ngập 88%", moisture: 88, temp: 28, ec: 720, ph: 6.0, n: 75, p: 32, k: 95, labNpk: false, lat: 10.04, lon: 105.78, crop: "rice", stage: "vegetative", days: "50", sg: "valid_10" },
    { name: "Chè Thái Nguyên · pH 4.9", moisture: 36, temp: 22, ec: 520, ph: 4.9, n: 85, p: 30, k: 95, labNpk: false, lat: 21.59, lon: 105.84, crop: "tea", stage: "vegetative", days: "", sg: "valid_10" },
    { name: "Nhiễm mặn nặng EC 2500", moisture: 42, temp: 28, ec: 2500, ph: 6.2, n: 80, p: 30, k: 95, labNpk: false, lat: 9.60, lon: 105.97, crop: "durian", stage: "flowering", days: "", sg: "valid_10" },
    { name: "Cảm biến treo đứng (Stuck)", moisture: 45, temp: 27, ec: 600, ph: 6.5, n: 60, p: 25, k: 90, labNpk: false, lat: 10.24, lon: 106.38, crop: "durian", stage: "fruiting", days: "", sg: "stuck_10" },
    { name: "Lỗi đứt dây RS485", moisture: 0, temp: -40, ec: 0, ph: 0, n: 0, p: 0, k: 0, labNpk: false, lat: 12.67, lon: 108.04, crop: "", stage: "", days: "", sg: "single_1" }
  ];

  const DEFAULT_BATCH_SUITE = [
    {
      name: "1. Test 1 (Lab NPK): Sầu riêng ra bông ẩm 25.5% (trong dải siết nước) + Lab N=95 -> KHÔNG báo khô hạn, BẮT ĐÚNG dư Đạm N_max",
      input: { moisture: 25.5, temperature: 27, ec: 600, ph: 5.8, nitrogen: 95, phosphorus: 35, potassium: 120, npk_is_lab_verified: true, latitude: 10.925, longitude: 107.385, target_crop_id: "durian", growth_stage: "flowering", sg_mode: "valid_10" },
      expected: { is_hardware_error: false, sensor_guard_status: "VALID_SOIL", stage_status_in: ["RISK"], warning_contains: "dư đạm", title_not_contains: "khô hạn" }
    },
    {
      name: "2. RS485 NPK (mặc định tắt Lab): Sầu riêng ra bông ẩm 25.5% + RS485 N=95 -> KHÔNG báo giả từ NPK nội suy EC",
      input: { moisture: 25.5, temperature: 27, ec: 600, ph: 5.8, nitrogen: 95, phosphorus: 35, potassium: 120, npk_is_lab_verified: false, latitude: 10.925, longitude: 107.385, target_crop_id: "durian", growth_stage: "flowering", sg_mode: "valid_10" },
      expected: { is_hardware_error: false, stage_status_in: ["OPTIMAL"], title_not_contains: "khô hạn" }
    },
    {
      name: "3. Test 2 (Bẫy hóa tính): pH 4.4 rất chua -> khóa bón phân NPK & ưu tiên bón vôi khử chua",
      input: { moisture: 22, temperature: 27, ec: 600, ph: 4.4, nitrogen: 65, phosphorus: 28, potassium: 90, latitude: 10.925, longitude: 107.385, target_crop_id: "durian", growth_stage: "vegetative", sg_mode: "valid_10" },
      expected: { is_hardware_error: false, risk_level_in: ["HIGH", "CRITICAL"], first_step_priority: "KHAN_CAP", action_contains: "vôi" }
    },
    {
      name: "4. Test 3 (Đất trống Xuân Lộc): ẩm 31%, pH 5.6, EC 420 -> không báo thiếu nước, tách 2 nhóm cây dài/ngắn ngày",
      input: { moisture: 31, temperature: 27, ec: 420, ph: 5.6, latitude: 10.925, longitude: 107.385, sg_mode: "valid_10" },
      expected: { is_hardware_error: false, risk_level_in: ["LOW"], title_not_contains: "thiếu nước" }
    },
    {
      name: "5. Sầu riêng cây con EC 1100 -> RISK cháy rễ non",
      input: { moisture: 32, temperature: 26.5, ec: 1100, ph: 6.0, latitude: 12.67, longitude: 108.04, target_crop_id: "durian", growth_stage: "seedling", sg_mode: "valid_10" },
      expected: { is_hardware_error: false, stage_status_in: ["RISK"], risk_level_in: ["HIGH", "CRITICAL"], action_contains: "ec" }
    },
    {
      name: "6. Lúa nước đẻ nhánh ngập nông 88% -> KHÔNG báo úng chết rễ + gợi ý sang Ra bông ở ngày 50",
      input: { moisture: 88, temperature: 28, ec: 720, ph: 6.0, latitude: 10.04, longitude: 105.78, target_crop_id: "rice", growth_stage: "vegetative", days_since_planting: 50, sg_mode: "valid_10" },
      expected: { is_hardware_error: false, suggested_stage: "flowering", title_not_contains: "ngập úng" }
    },
    {
      name: "7. Lúa nước gần thu hoạch vẫn ngập 88% -> RISK cần rút nước",
      input: { moisture: 88, temperature: 28, ec: 720, ph: 6.0, latitude: 10.04, longitude: 105.78, target_crop_id: "rice", growth_stage: "pre_harvest", days_since_planting: 95, sg_mode: "valid_10" },
      expected: { is_hardware_error: false, risk_level_in: ["HIGH", "CRITICAL"], stage_status_in: ["RISK"] }
    },
    {
      name: "8. Chè Thái Nguyên pH 4.9 -> pH vẫn tối ưu cho cây ưa chua",
      input: { moisture: 36, temperature: 22, ec: 520, ph: 4.9, latitude: 21.59, longitude: 105.84, target_crop_id: "tea", growth_stage: "vegetative", sg_mode: "valid_10" },
      expected: { is_hardware_error: false, risk_level_in: ["LOW", "MEDIUM"], stage_status_in: ["OPTIMAL", "ATTENTION"] }
    },
    {
      name: "9. Đất nhiễm mặn nặng EC 2500 lúc ra bông -> BẮT BUỘC giữ rửa mặn ở bước 1 (KHAN_CAP)",
      input: { moisture: 42, temperature: 28, ec: 2500, ph: 6.2, latitude: 9.60, longitude: 105.97, target_crop_id: "durian", growth_stage: "flowering", sg_mode: "valid_10" },
      expected: { is_hardware_error: false, risk_level_in: ["CRITICAL", "HIGH"], first_step_priority: "KHAN_CAP", action_contains: "mặn" }
    },
    {
      name: "10. Dưa hấu ngày 36 còn đang ở Thân lá -> gợi ý sang Ra bông",
      input: { moisture: 32, temperature: 27, ec: 650, ph: 6.3, latitude: 10.95, longitude: 107.18, target_crop_id: "watermelon", growth_stage: "vegetative", days_since_planting: 36, sg_mode: "valid_10" },
      expected: { is_hardware_error: false, suggested_stage: "flowering" }
    },
    {
      name: "11. Sensor Guard phát hiện 10 mẫu treo đứng (zero variance)",
      input: { moisture: 45, temperature: 27, ec: 600, ph: 6.5, latitude: 10.24, longitude: 106.38, sg_mode: "stuck_10" },
      expected: { is_hardware_error: false, is_anomaly: true }
    },
    {
      name: "12. Layer 0 chặn lỗi đứt dây RS485 (temp=-40, ec=n=p=k=0)",
      input: { moisture: 0, temperature: -40, ec: 0, ph: 0, nitrogen: 0, phosphorus: 0, potassium: 0, sg_mode: "single_1" },
      expected: { is_hardware_error: true }
    }
  ];

  const LLM_PROMPT_TEMPLATE = `Bạn là chuyên gia nông học Việt Nam và kỹ sư QA kiểm thử hệ thống AI Smart Soil.
Hãy đề xuất cho tôi 15 test case đa dạng (từ dễ đến khó/biên) ở định dạng mảng JSON thuần để chạy kiểm thử tự động bộ AI đất của tôi.

Thông tin hệ thống AI:
- 7 chỉ số cảm biến 7-in-1: moisture (%), temperature (°C), ec (µS/cm), ph (0-14), nitrogen (mg/kg), phosphorus (mg/kg), potassium (mg/kg).
- Tọa độ GPS Việt Nam: latitude, longitude (vd: Đà Lạt 11.94/108.45, Đắk Lắk 12.67/108.04, Cần Thơ 10.04/105.78, Sóc Trăng 9.60/105.97, Thái Nguyên 21.59/105.84, Đồng Nai 10.95/107.18).
- 29 mã target_crop_id chuẩn: durian, coffee_robusta, coffee_arabica, pepper, avocado, dragon_fruit, mango, orange, grapefruitetc, banana, coconut, pineapple, watermelon, rice, maize, cassava, sweetpotato, potato, sugarcane, rubber, cashew, tea, cinnamon, groundnut, pimento, onion, cabbage, cauliflower, cucumberetc (hoặc null cho đất trống).
- 7 mã growth_stage chuẩn: fallow_prep, seedling, vegetative, flowering, fruiting, pre_harvest, post_harvest (hoặc null).
- sg_mode (mô phỏng 10 mẫu cảm biến): "valid_10" | "single_1" | "stuck_10" | "water_10" | "air_10".

Yêu cầu trả về DUY NHẤT 1 mảng JSON theo schema sau (có thể bỏ bớt các trường trong expected nếu không cần):
[
  {
    "name": "Mô tả ngắn kịch bản & lý do nông học",
    "input": {
      "moisture": 45, "temperature": 27, "ec": 650, "ph": 6.0,
      "nitrogen": 135, "phosphorus": 25, "potassium": 75,
      "latitude": 12.67, "longitude": 108.04,
      "target_crop_id": "durian", "growth_stage": "flowering",
      "days_since_planting": null, "sg_mode": "valid_10"
    },
    "expected": {
      "is_hardware_error": false,
      "is_anomaly": false,
      "sensor_guard_status": "VALID_SOIL",
      "risk_level_in": ["MEDIUM", "HIGH"],
      "stage_status_in": ["ATTENTION", "RISK"],
      "first_step_priority": "KHAN_CAP",
      "suggested_stage": "flowering",
      "warning_contains": "đạm",
      "action_contains": "tưới",
      "title_not_contains": "ngập úng"
    }
  }
]`;

  let lastResult = null;
  let lastInput = null;
  let lastGeminiMeta = null;
  let lastGeminiEval = null;
  let activeSandboxProvider = "internal";
  let lastBatchReport = [];

  function esc(s) {
    return String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  }

  function statusPillClass(st) {
    const u = String(st || "").toUpperCase();
    if (u === "RISK" || u === "NGUY_HIEM" || u === "HIGH" || u === "CRITICAL" || u === "KEM") return "pill-danger";
    if (u === "ATTENTION" || u === "WARNING" || u === "CANH_BAO" || u === "MEDIUM" || u === "TRUNG_BINH") return "pill-warn";
    if (u === "UNKNOWN") return "pill-neutral";
    return "pill-ok";
  }

  function readSingleInput() {
    const m = parseFloat(document.getElementById("in-moisture").value);
    const t = parseFloat(document.getElementById("in-temp").value);
    const ec = parseFloat(document.getElementById("in-ec").value);
    const ph = parseFloat(document.getElementById("in-ph").value);
    const n = parseFloat(document.getElementById("in-n").value);
    const p = parseFloat(document.getElementById("in-p").value);
    const k = parseFloat(document.getElementById("in-k").value);
    const latRaw = document.getElementById("in-lat").value.trim();
    const lonRaw = document.getElementById("in-lon").value.trim();
    const soilTexture = (document.getElementById("in-soil-texture")?.value || "").trim() || null;
    const crop = document.getElementById("in-crop").value || null;
    const stage = document.getElementById("in-stage").value || null;
    const yearRaw = (document.getElementById("in-planting-year")?.value || "").trim();
    const sgMode = document.getElementById("in-sg-mode").value;

    let rawSamples;
    if (sgMode === "custom_json") {
      try {
        const parsed = JSON.parse(document.getElementById("in-custom-raw").value || "[]");
        if (Array.isArray(parsed) && parsed.length > 0) rawSamples = parsed;
      } catch (e) {
        alert("Mảng raw_samples JSON không hợp lệ: " + e.message);
      }
    }
    if (!rawSamples) rawSamples = makeBatchSamples(sgMode, m, t, ec, ph);

    return {
      moisture: m, temperature: t, ec, ph, nitrogen: n, phosphorus: p, potassium: k,
      npk_is_lab_verified: Boolean(document.getElementById("in-npk-lab")?.checked),
      latitude: latRaw === "" ? null : parseFloat(latRaw),
      longitude: lonRaw === "" ? null : parseFloat(lonRaw),
      soil_texture_override: soilTexture,
      target_crop_id: crop,
      growth_stage: stage,
      planting_year: yearRaw === "" ? null : parseInt(yearRaw, 10),
      raw_samples: rawSamples
    };
  }

  function renderSingleResult(res, elapsedMs) {
    lastResult = res;
    document.getElementById("run-latency").textContent = `Thời gian suy luận 33 XGBoost + EnvGrid + Tầng 3: ${elapsedMs.toFixed(2)} ms (100% cục bộ trên trình duyệt)`;
    document.getElementById("out-json").textContent = JSON.stringify(res, null, 2);

    const hwBox = document.getElementById("hw-error-card");
    const mainBox = document.getElementById("main-results");
    if (res.is_hardware_error) {
      hwBox.classList.remove("hidden");
      mainBox.classList.add("hidden");
      hwBox.innerHTML = `<strong>⚠️ LỖI PHẦN CỨNG (Lớp 0): ${esc(res.message)}</strong><ul style="margin:6px 0 0 18px;">${(res.fault_reasons || []).map((r) => `<li>${esc(r)}</li>`).join("")}</ul>`;
      return;
    }
    hwBox.classList.add("hidden");
    mainBox.classList.remove("hidden");

    const sc = Number(res.soil_health?.health_score ?? 0);
    const stStatus = res.stage_soil_analysis?.stage_status || null;
    const scBox = document.getElementById("out-score-box");
    let scoreCls = "score-ok";
    if (res.risk_level === "CRITICAL" || res.risk_level === "HIGH" || stStatus === "RISK" || sc < 40) {
      scoreCls = "score-danger";
    } else if (res.risk_level === "MEDIUM" || stStatus === "ATTENTION" || sc < 67) {
      scoreCls = "score-warn";
    }
    scBox.className = "score-box " + scoreCls;
    document.getElementById("out-health-score").textContent = Math.round(sc);

    const riskEl = document.getElementById("out-risk-pill");
    riskEl.className = "pill " + statusPillClass(res.risk_level);
    riskEl.textContent = `${res.risk_level} · ${res.primary_risk}`;

    const sgEl = document.getElementById("out-guard-pill");
    sgEl.className = "pill " + (res.anomaly_detection?.is_anomaly ? "pill-danger" : "pill-ok");
    sgEl.textContent = `Sensor Guard: ${res.sensor_guard.status} (${(res.sensor_guard.confidence * 100).toFixed(1)}%, n=${res.sensor_guard.window_size})`;

    const profEl = document.getElementById("out-profile-pill");
    profEl.textContent = res.soil_profile?.profile_name || "--";

    document.getElementById("out-title").textContent = res.overall_title || "";
    document.getElementById("out-summary").textContent = res.overall_summary || "";

    const h = res.soil_hydraulics;
    document.getElementById("out-hydraulics-kpis").innerHTML = `
      <div class="kpi"><div class="k">Kết cấu đất (USDA)</div><div class="v">${esc(h.usda_texture_vi)}</div><div class="s">BDOD ${h.bdod_gcm3} g/cm³ · SOC ${h.soc_gkg} g/kg</div></div>
      <div class="kpi"><div class="k">Thủy lý FC / WP / AWC</div><div class="v">${h.fc_vol_pct}% / ${h.wp_vol_pct}%</div><div class="s">Nước hữu hiệu AWC ${h.awc_vol_pct}% · MADP ${h.madp_vol_pct}%</div></div>
      <div class="kpi"><div class="k">Trạng thái ẩm nền</div><div class="v" style="font-size:0.88rem;">${esc(h.moisture_status)}</div><div class="s">${esc(h.moisture_status_vi)}</div></div>
      <div class="kpi"><div class="k">Độ phì nền phổ thông (SQI)</div><div class="v">${h.sqi_score} / 100</div><div class="s">Tầng ${esc(h.sqi_tier)} · Field XGB: ${h.sqi_field_pred}</div></div>
    `;

    const advEl = document.getElementById("out-confidence-advisory");
    if (advEl) {
      if (res.confidence_advisory_vi) {
        advEl.classList.remove("hidden");
        advEl.textContent = "📌 " + res.confidence_advisory_vi;
      } else advEl.classList.add("hidden");
    }
    const mmDetails = document.getElementById("out-meas-meta-details");
    const mmBody = document.getElementById("out-meas-meta-body");
    if (mmDetails && mmBody) {
      const mm = res.measurement_metadata;
      if (mm) {
        mmDetails.classList.remove("hidden");
        mmBody.innerHTML = `
          <div><strong>1. Cảm biến tại chỗ (<code>sensor_in_situ</code>):</strong> ${esc(mm.sensor_in_situ?.vwc_note_vi || "")} ${esc(mm.sensor_in_situ?.ec_note_vi || "")}</div>
          <div style="margin-top:4px;"><strong>2. Lưới tham chiếu vùng (<code>map_priors</code>):</strong> nguồn <code>${esc(mm.map_priors?.source || "")}</code> · <code>${esc(mm.map_priors?.texture_source || "")}</code>${mm.map_priors?.soil_texture_override ? ` (${esc(mm.map_priors.soil_texture_override)})` : ""}. ${esc(mm.map_priors?.note_vi || "")}</div>
          <div style="margin-top:4px;"><strong>3. Xác thực phòng Lab (<code>lab_verified</code>):</strong> NPK Lab = <code>${mm.lab_verified?.npk_is_lab_verified ? "true" : "false"}</code> · Ghi đè loại đất = <code>${mm.lab_verified?.soil_texture_overridden ? "true" : "false"}</code></div>
        `;
      } else {
        mmDetails.classList.add("hidden");
      }
    }

    // Stage Card
    const stCard = document.getElementById("out-stage-card");
    const st = res.stage_soil_analysis;
    if (st) {
      stCard.classList.remove("hidden");
      const stHeaderTarget = (st.crop_traits?.water_regime === "flooded_paddy" && st.allow_saturated_moisture && st.target_moisture_label_vi)
        ? st.target_moisture_label_vi
        : `Mục tiêu ẩm ${st.target_moisture_min_pct}–${st.target_moisture_max_pct}%`;
      document.getElementById("out-stage-header").textContent = `Tầng 3: ${st.crop_vi} — ${st.growth_stage_vi} (${stHeaderTarget})`;
      const sp = document.getElementById("out-stage-score-pill");
      sp.className = "pill " + statusPillClass(st.stage_status);
      sp.textContent = `${st.stage_score}/100 · ${st.stage_status_vi}`;

      const sugBox = document.getElementById("out-stage-suggestion");
      if (st.stage_suggestion) {
        sugBox.classList.remove("hidden");
        sugBox.textContent = "💡 Gợi ý theo ngày trồng: " + st.stage_suggestion.note_vi;
      } else sugBox.classList.add("hidden");

      const warnBox = document.getElementById("out-stage-warnings");
      if (st.stage_warnings && st.stage_warnings.length) {
        warnBox.classList.remove("hidden");
        warnBox.innerHTML = st.stage_warnings.map((w) => `<div>⚠️ ${esc(w)}</div>`).join("");
      } else warnBox.classList.add("hidden");

      document.getElementById("out-stage-checks").innerHTML = st.parameter_checks.map((c) => `
        <div class="check-item">
          <div class="check-head">
            <span class="check-title">${esc(c.label_vi)}</span>
            <span class="pill ${statusPillClass(c.status)}">${esc(c.status_vi)}</span>
          </div>
          <div class="check-vals">Đo: ${esc(c.current_text)} · Chuẩn: ${esc(c.target_text)}</div>
          <div class="check-note">${esc(c.note_vi)}</div>
        </div>
      `).join("");
      document.getElementById("out-stage-disclaimer").textContent = st.npk_disclaimer_vi || "";
    } else {
      stCard.classList.add("hidden");
    }

    // Action Plan
    const prereqEl = document.getElementById("out-prereq-note");
    if (res.crop_prerequisite_note) {
      prereqEl.classList.remove("hidden");
      prereqEl.textContent = res.crop_prerequisite_note;
    } else prereqEl.classList.add("hidden");

    document.getElementById("out-action-plan").innerHTML = (res.action_plan || []).map((a) => `
      <div class="step-card">
        <div class="step-num">${a.step}</div>
        <div>
          <div style="display:flex; gap:6px; align-items:center; flex-wrap:wrap; margin-bottom:3px;">
            <span class="pill ${a.priority === "KHAN_CAP" ? "pill-danger" : (a.priority === "THEO_DOI" ? "pill-info" : "pill-ok")}">${esc(a.priority_vi)}</span>
            <strong style="font-size:0.88rem;">${esc(a.title)}</strong>
          </div>
          <div style="font-size:0.82rem; color:var(--ink-2);">${esc(a.detail)}</div>
        </div>
      </div>
    `).join("");

    // Model 1 Crops
    const envMeta = h.env_context || {};
    const texNote = envMeta.texture_source === "field_override"
      ? ` · Ghi đè đất thực địa: ${envMeta.soil_texture_override}`
      : "";
    document.getElementById("out-env-source").textContent = (envMeta.source === "env_grid_vn_sea"
      ? `EnvGrid VN/SEA (${envMeta.grid_lat}, ${envMeta.grid_lon} · ${envMeta.distance_km} km)`
      : "Fallback trung vị (ngoài vùng GPS)") + texNote;

    const tcEl = document.getElementById("out-target-crop");
    const tc = res.target_crop_evaluation;
    if (tc) {
      tcEl.classList.remove("hidden");
      tcEl.innerHTML = `<strong>Đánh giá vùng sinh thái cho cây đang trồng — ${esc(tc.crop_vi)}: ${tc.confidence_percent}% (${esc(tc.tier_label_vi)}, lift ${tc.ecological_lift}x)</strong><div style="margin-top:3px;">${esc(tc.advisory_vi)}</div>`;
    } else tcEl.classList.add("hidden");

    const renderCropRows = (list) => (list || []).map((c) => `
      <div class="crop-row">
        <div class="crop-top">
          <span>#${c.rank} ${esc(c.crop_vi)} <span class="mono" style="color:var(--ink-muted); font-size:0.74rem;">(${esc(c.crop_id)})</span></span>
          <span>
            <span class="pill ${c.recommendation_tier === "HIGH_SUITABILITY" ? "pill-ok" : (c.recommendation_tier === "MODERATE_SUITABILITY" ? "pill-info" : "pill-neutral")}">${esc(c.recommendation_tier)}</span>
            <strong style="margin-left:5px; color:var(--brand);">${c.confidence_percent}%</strong>
            <span style="font-size:0.73rem; color:var(--ink-muted);">(lift ${c.ecological_lift}x)</span>
          </span>
        </div>
        <div class="bar-track"><div class="bar-fill" style="width:${Math.max(5, Math.min(100, c.confidence_percent))}%;"></div></div>
      </div>
    `).join("");

    const grouped = res.crop_recommendations_by_group || {};
    document.getElementById("out-crops-perennial").innerHTML = renderCropRows(grouped.perennial_strategic);
    document.getElementById("out-crops-rotation").innerHTML = renderCropRows(grouped.short_mid_rotation);
    document.getElementById("out-top-crops").innerHTML = renderCropRows(res.crop_recommendations);

    // Pillars + SHAP
    document.getElementById("out-pillars").innerHTML = (res.pillars || []).map((p) => `
      <div class="check-item">
        <div class="check-head">
          <span class="check-title">${esc(p.title)}</span>
          <span class="pill ${statusPillClass(p.status)}">${esc(p.status_vi)}</span>
        </div>
        <div class="check-vals">${esc(p.value_text)}</div>
        <div class="check-note">${esc(p.short_note)}</div>
      </div>
    `).join("");

    document.getElementById("out-shap").innerHTML = (res.shap_top_factors || []).map((f) => `
      <div style="display:flex; justify-content:space-between; font-size:0.82rem; padding:4px 0; border-bottom:1px dashed var(--border);">
        <span><strong>${esc(f.name_vi)}</strong> <span class="mono" style="color:var(--ink-muted);">(${esc(f.feature)})</span></span>
        <span style="font-weight:700; color:${f.shap_value >= 0 ? "var(--brand)" : "var(--danger)"};">${f.shap_value >= 0 ? "+" : ""}${f.shap_value} · ${esc(f.direction)}</span>
      </div>
    `).join("");
  }

  function setSandboxProvider(mode) {
    if (mode !== "internal" && mode !== "gemini" && mode !== "compare") return;
    activeSandboxProvider = mode;
    document.querySelectorAll("[data-sb-provider]").forEach((btn) => {
      btn.classList.toggle("active", btn.getAttribute("data-sb-provider") === mode);
    });
    refreshDualAiVisibility();
  }

  function updateSandboxGeminiStatusPill() {
    const pill = document.getElementById("sb-gemini-status");
    if (!pill) return;
    if (!lastGeminiMeta) {
      pill.className = "pill pill-neutral";
      pill.textContent = "Gemini AI: Chưa chạy";
      return;
    }
    if (lastGeminiMeta.status === "PENDING") {
      pill.className = "pill pill-warn";
      pill.textContent = `Gemini AI (${lastGeminiMeta.model}): Đang phân tích...`;
    } else if (lastGeminiMeta.status === "COMPLETED") {
      pill.className = "pill pill-ok";
      pill.textContent = `Gemini AI (${lastGeminiMeta.model} · ${lastGeminiMeta.latency_ms} ms)`;
    } else {
      pill.className = "pill pill-danger";
      pill.textContent = "Gemini AI: Lỗi";
    }
  }

  function renderSandboxGeminiPanel() {
    const panel = document.getElementById("sb-gemini-panel");
    if (!panel) return;
    if (!lastGeminiEval) {
      const st = lastGeminiMeta?.status;
      const msg = st === "PENDING"
        ? `Đang gọi ${esc(lastGeminiMeta.model)} với Structured Outputs (dữ liệu thô độc lập + cờ cảnh báo NPK RS485)...`
        : st === "FAILED"
          ? `Lỗi: ${esc(lastGeminiMeta.error || "Không nhận được phản hồi từ Gemini AI.")}`
          : "Chưa có kết quả Gemini AI cho lượt đo này. Nhập Gemini API Key bên trái rồi bấm «✨ Gọi Gemini AI ngay».";
      panel.innerHTML = `<div class="card"><h2>✨ Kết quả Gemini AI</h2><div class="alert ${st === "FAILED" ? "alert-danger" : "alert-info"}">${msg}</div></div>`;
      return;
    }
    const g = lastGeminiEval;
    const sc = Math.round(Number(g.soil_health?.health_score ?? 50));
    const scoreCls = (g.risk_level === "CRITICAL" || g.risk_level === "HIGH" || sc < 40)
      ? "score-danger" : (g.risk_level === "MEDIUM" || sc < 67 ? "score-warn" : "score-ok");
    const warns = (g.soil_profile?.measurement_warnings || []).map((w) => `<li>${esc(w)}</li>`).join("");
    const planHtml = (g.action_plan || []).map((a) => `
      <div class="action-item">
        <div class="step-num">${a.step}</div>
        <div>
          <div style="display:flex; gap:6px; align-items:center; flex-wrap:wrap;">
            <span class="pill ${statusPillClass(a.priority)}">${esc(a.priority_vi || a.priority)}</span>
            <strong>${esc(a.title)}</strong>
          </div>
          <div style="font-size:0.83rem; color:var(--ink-2); margin-top:3px;">${esc(a.detail)}</div>
        </div>
      </div>
    `).join("") || `<div style="font-size:0.84rem; color:var(--ink-muted);">Không có bước xử lý đặc biệt.</div>`;
    const cropsHtml = (g.crop_recommendations || []).map((c, idx) => {
      const pct = Math.max(0, Math.min(100, Number(c.confidence_percent || 0)));
      return `<div class="crop-row"><div><strong>#${idx + 1} ${esc(c.crop_vi)}</strong> <span style="color:var(--ink-muted); font-size:0.78rem;">${esc(c.crop_en || "")}</span><div class="bar-track"><div class="bar-fill" style="width:${Math.max(5, pct)}%;"></div></div></div><div class="mono" style="font-weight:700;">${pct.toFixed(1)}%</div></div>`;
    }).join("") || `<div style="font-size:0.84rem; color:var(--ink-muted);">Không có gợi ý cây trồng.</div>`;
    const pillarsHtml = (g.pillars || []).map((p) => `
      <div class="check-card">
        <div class="check-head"><strong>${esc(p.title)}</strong><span class="pill ${statusPillClass(p.status)}">${esc(p.status_vi)}</span></div>
        <div class="mono" style="font-size:0.85rem; margin-top:4px;">${esc(p.value_text)}</div>
        <div style="font-size:0.78rem; color:var(--ink-2); margin-top:3px;">${esc(p.short_note)}</div>
      </div>
    `).join("");
    const stage = g.stage_soil_analysis;
    const stageHtml = stage ? `
      <div class="card">
        <h2><span>Phân tích Giai đoạn (Gemini): ${esc(stage.growth_stage_vi || stage.growth_stage)}</span><span class="pill ${statusPillClass(stage.stage_status)}">${Math.round(Number(stage.stage_score || 0))}/100 · ${esc(stage.stage_status_vi)}</span></h2>
        <div class="checks-grid">${(stage.parameter_checks || []).map((c) => `
          <div class="check-card">
            <div class="check-head"><strong>${esc(c.label_vi)}</strong><span class="pill ${statusPillClass(c.status)}">${esc(c.status_vi)}</span></div>
            <div class="mono" style="font-size:0.84rem; margin-top:4px;">${esc(c.current_text)}</div>
            <div style="font-size:0.77rem; color:var(--ink-2); margin-top:3px;">Chuẩn: ${esc(c.target_text)} — ${esc(c.note_vi)}</div>
          </div>`).join("")}
        </div>
        ${stage.npk_disclaimer_vi ? `<div style="margin-top:8px; font-size:0.75rem; color:var(--ink-muted); font-style:italic;">${esc(stage.npk_disclaimer_vi)}</div>` : ""}
      </div>` : "";

    panel.innerHTML = `
      <div class="card">
        <div class="hero-row">
          <div class="score-box ${scoreCls}">
            <div class="num">${sc}</div><div class="sub">/ 100</div><div class="cap">Gemini AI</div>
          </div>
          <div>
            <div style="display:flex; flex-wrap:wrap; gap:6px; margin-bottom:6px;">
              <span class="pill ${statusPillClass(g.risk_level)}">${esc(g.risk_level)} · ${esc(g.primary_risk)}</span>
              <span class="pill pill-info">${esc(lastGeminiMeta?.model || g.model_version || "Gemini")}</span>
              <span class="pill pill-neutral">${esc(g.soil_profile?.profile_name || "--")}</span>
            </div>
            <h2 style="margin:0 0 4px; font-size:1.08rem;">${esc(g.overall_title)}</h2>
            <p style="margin:0; font-size:0.86rem; color:var(--ink-2);">${esc(g.overall_summary)}</p>
          </div>
        </div>
        ${warns ? `<div class="alert alert-warn" style="margin-top:10px;"><ul style="margin:0 0 0 18px; padding:0;">${warns}</ul></div>` : ""}
      </div>
      ${stageHtml}
      <div class="card"><h2>Phác đồ xử lý ưu tiên (Gemini AI)</h2>${planHtml}</div>
      <div class="card"><h2>Gợi ý cây trồng (Gemini AI)</h2>${cropsHtml}</div>
      ${pillarsHtml ? `<div class="card"><h2>4 Trụ cột Thổ nhưỡng (Gemini AI)</h2><div class="checks-grid">${pillarsHtml}</div></div>` : ""}
      <div class="card">
        <h2><span>Raw JSON Gemini AI (Normalized)</span><button type="button" class="btn btn-sm" id="btn-copy-gemini-json">📋 Copy JSON Gemini</button></h2>
        <pre class="json-view mono">${esc(JSON.stringify({ gemini_meta: lastGeminiMeta, gemini_evaluation: g }, null, 2))}</pre>
      </div>
    `;
    const cBtn = document.getElementById("btn-copy-gemini-json");
    if (cBtn) cBtn.addEventListener("click", () => copyText(JSON.stringify({ gemini_meta: lastGeminiMeta, gemini_evaluation: g }, null, 2), "JSON Gemini AI"));
  }

  function renderSandboxComparePanel() {
    const panel = document.getElementById("sb-compare-panel");
    if (!panel || !lastResult) return;
    const intSc = lastResult.soil_health?.health_score != null ? Math.round(Number(lastResult.soil_health.health_score)) : null;
    const gemSc = lastGeminiEval?.soil_health?.health_score != null ? Math.round(Number(lastGeminiEval.soil_health.health_score)) : null;
    const deltaBadge = (intSc != null && gemSc != null)
      ? `<span class="pill ${Math.abs(intSc - gemSc) <= 10 ? "pill-ok" : "pill-warn"}">Chênh lệch: Δ ${Math.abs(intSc - gemSc)} điểm</span>`
      : `<span class="pill pill-neutral">Chưa có kết quả Gemini</span>`;

    const buildCol = (title, sub, obj, missingMsg) => {
      if (!obj) {
        return `<div class="compare-col"><div class="compare-head"><div><strong>${esc(title)}</strong><div style="font-size:0.76rem; color:var(--ink-muted);">${esc(sub)}</div></div><div class="compare-score">--</div></div><div class="alert alert-info">${esc(missingMsg)}</div></div>`;
      }
      const sc = obj.soil_health?.health_score != null ? `${Math.round(Number(obj.soil_health.health_score))}/100` : "--";
      const stSc = obj.stage_soil_analysis?.stage_score != null ? `${Math.round(Number(obj.stage_soil_analysis.stage_score))}/100 (${obj.stage_soil_analysis.stage_status})` : "--";
      const crops = (obj.crop_recommendations || []).slice(0, 3).map((c) => `<li>${esc(c.crop_vi)} (${Math.round(Number(c.confidence_percent || 0))}%)</li>`).join("") || "<li>Không có dữ liệu</li>";
      const steps = (obj.action_plan || []).slice(0, 3).map((s) => `<li><strong>B${s.step} [${esc(s.priority)}]:</strong> ${esc(s.title)}</li>`).join("") || "<li>Không có bước khẩn cấp</li>";
      return `
        <div class="compare-col">
          <div class="compare-head">
            <div><strong style="font-size:0.96rem;">${esc(title)}</strong><div style="font-size:0.76rem; color:var(--ink-muted);">${esc(sub)}</div></div>
            <div class="compare-score mono">${esc(sc)}</div>
          </div>
          <div class="compare-kv">
            <div><strong>Rủi ro:</strong> ${esc(obj.risk_level)} · ${esc(obj.primary_risk || "--")}</div>
            <div><strong>Hồ sơ đất:</strong> ${esc(obj.soil_profile?.profile_name || obj.overall_title || "--")}</div>
            <div><strong>Điểm giai đoạn:</strong> ${esc(stSc)}</div>
          </div>
          <div style="font-size:0.78rem; font-weight:700; color:var(--ink-2);">Top 3 cây trồng</div>
          <ul class="compare-list">${crops}</ul>
          <div style="font-size:0.78rem; font-weight:700; color:var(--ink-2);">Phác đồ ưu tiên (Bước 1–3)</div>
          <ul class="compare-list">${steps}</ul>
        </div>
      `;
    };

    const missingMsg = lastGeminiMeta?.status === "PENDING"
      ? "Đang gọi Gemini AI..."
      : lastGeminiMeta?.status === "FAILED"
        ? (lastGeminiMeta.error || "Lỗi gọi Gemini AI.")
        : "Nhập Gemini API Key bên trái rồi bấm «✨ Gọi Gemini AI ngay» để so sánh trực tiếp.";

    panel.innerHTML = `
      <div class="card">
        <h2><span>⚖️ So sánh song song: AI Nội bộ vs Gemini AI</span>${deltaBadge}</h2>
        <div class="compare-grid">
          ${buildCol("AI Nội bộ", "Soil AI v2 (33 XGBoost + Structured KB v2.0)", lastResult, "")}
          ${buildCol("Gemini AI", lastGeminiMeta?.model || "Gemini Structured Outputs", lastGeminiEval, missingMsg)}
        </div>
      </div>
    `;
  }

  function refreshDualAiVisibility() {
    const mainBox = document.getElementById("main-results");
    const gemPanel = document.getElementById("sb-gemini-panel");
    const cmpPanel = document.getElementById("sb-compare-panel");
    const bar = document.getElementById("sb-provider-bar");
    updateSandboxGeminiStatusPill();

    if (lastResult?.is_hardware_error) {
      if (bar) bar.classList.add("hidden");
      if (gemPanel) gemPanel.classList.add("hidden");
      if (cmpPanel) cmpPanel.classList.add("hidden");
      return;
    }
    if (bar) bar.classList.remove("hidden");

    if (activeSandboxProvider === "gemini") {
      mainBox.classList.add("hidden");
      cmpPanel.classList.add("hidden");
      gemPanel.classList.remove("hidden");
      renderSandboxGeminiPanel();
    } else if (activeSandboxProvider === "compare") {
      mainBox.classList.add("hidden");
      gemPanel.classList.add("hidden");
      cmpPanel.classList.remove("hidden");
      renderSandboxComparePanel();
    } else {
      gemPanel.classList.add("hidden");
      cmpPanel.classList.add("hidden");
      mainBox.classList.remove("hidden");
    }
  }

  function normalizeSandboxGemini(raw, inp, modelUsed) {
    const clamp = (v, lo, hi, def) => {
      const n = Number(v);
      return Number.isFinite(n) ? Math.round(Math.max(lo, Math.min(hi, n)) * 100) / 100 : def;
    };
    const score = clamp(raw.health_score, 0, 100, 50);
    const validRisks = ["LOW", "MEDIUM", "HIGH", "CRITICAL"];
    const riskRaw = String(raw.risk_level || "MEDIUM").trim().toUpperCase();
    const riskLevel = validRisks.includes(riskRaw) ? riskRaw : "MEDIUM";
    const prof = (raw.soil_profile && typeof raw.soil_profile === "object") ? raw.soil_profile : {};
    const warnings = Array.isArray(prof.measurement_warnings) ? prof.measurement_warnings.map((w) => String(w).trim()).filter(Boolean) : [];
    if (!inp.npk_is_lab_verified && !warnings.some((w) => w.toLowerCase().includes("nội suy"))) {
      warnings.push(GEMINI_CONFIG.rs485_npk_disclaimer_vi);
    }
    const crops = (Array.isArray(raw.crop_recommendations) ? raw.crop_recommendations : []).slice(0, 5).map((c) => {
      const pct = clamp(c.confidence_percent, 0, 100, 50);
      return { crop_vi: String(c.crop_vi || "Cây trồng"), crop_en: String(c.crop_en || ""), confidence: Math.round(pct * 100) / 10000, confidence_percent: pct };
    }).sort((a, b) => b.confidence_percent - a.confidence_percent);
    const stageRaw = raw.stage_soil_analysis && typeof raw.stage_soil_analysis === "object" ? raw.stage_soil_analysis : null;
    let stageOut = null;
    if (stageRaw && (stageRaw.growth_stage || inp.growth_stage)) {
      let disc = String(stageRaw.npk_disclaimer_vi || "").trim();
      if (!inp.npk_is_lab_verified && !disc.toLowerCase().includes("nội suy")) {
        disc = GEMINI_CONFIG.rs485_npk_disclaimer_vi;
      }
      stageOut = {
        ...stageRaw,
        stage_score: clamp(stageRaw.stage_score, 0, 100, score),
        npk_disclaimer_vi: disc,
      };
    }
    return {
      provider: "gemini",
      model_version: modelUsed,
      is_hardware_error: false,
      overall_title: String(raw.overall_title || "Phân tích đất từ Gemini AI"),
      overall_summary: String(raw.overall_summary || ""),
      primary_risk: String(raw.primary_risk || raw.health_label_vi || "Đánh giá Gemini"),
      risk_level: riskLevel,
      soil_health: { health_score: score, code: String(raw.health_code || "GOOD"), label_vi: String(raw.health_label_vi || ""), model_version: modelUsed },
      soil_profile: {
        profile_code: String(prof.profile_code || "DAT_TRUNG_TINH_ON_DINH"),
        profile_name: String(prof.profile_name || "Hồ sơ đất (Gemini AI)"),
        common_match: String(prof.common_match || ""),
        tags: Array.isArray(prof.tags) ? prof.tags.slice(0, 6) : [],
        measurement_warnings: warnings,
      },
      pillars: Array.isArray(raw.pillars) ? raw.pillars : [],
      crop_recommendations: crops,
      action_plan: Array.isArray(raw.action_plan) ? raw.action_plan.slice(0, 6) : [],
      target_crop_evaluation: raw.target_crop_evaluation || null,
      stage_soil_analysis: stageOut,
    };
  }

  const geminiSessionCache = new Map();
  let geminiCooldownUntilMs = 0;

  async function runGeminiForInput(inp) {
    const key = (document.getElementById("in-gemini-key")?.value || "").trim();
    const primaryModel = (document.getElementById("in-gemini-model")?.value || "gemini-3-flash-preview").trim();
    const fallbackModel = "gemini-2.5-flash";
    if (!key) {
      lastGeminiMeta = { status: "FAILED", model: primaryModel, latency_ms: 0, error: "Chưa nhập Gemini API Key." };
      lastGeminiEval = null;
      refreshDualAiVisibility();
      return;
    }
    if (lastResult?.is_hardware_error) return;

    const cropOpt = document.getElementById("in-crop")?.selectedOptions?.[0]?.textContent || null;
    const stageOpt = document.getElementById("in-stage")?.selectedOptions?.[0]?.textContent || null;
    const userPayload = {
      sensor_readings: {
        moisture_pct: inp.moisture,
        temperature_c: inp.temperature,
        ec_us_cm: inp.ec,
        ph: inp.ph,
        nitrogen_mg_kg: Number.isFinite(inp.nitrogen) ? inp.nitrogen : null,
        phosphorus_mg_kg: Number.isFinite(inp.phosphorus) ? inp.phosphorus : null,
        potassium_mg_kg: Number.isFinite(inp.potassium) ? inp.potassium : null,
      },
      npk_reliability: inp.npk_is_lab_verified ? "lab_verified" : "rs485_ec_interpolated_low_accuracy",
      npk_warning_note: inp.npk_is_lab_verified ? null : GEMINI_CONFIG.rs485_npk_disclaimer_vi,
      location: { latitude: inp.latitude, longitude: inp.longitude },
      weather: null,
      crop_context: {
        target_crop_id: inp.target_crop_id,
        target_crop_vi: inp.target_crop_id ? cropOpt : null,
        growth_stage: inp.growth_stage,
        growth_stage_vi: inp.growth_stage ? stageOpt : null,
        planting_year: inp.planting_year,
        user_declared_soil_type: inp.soil_texture_override,
      },
      sample_count: Array.isArray(inp.raw_samples) ? inp.raw_samples.length : 1,
    };

    const cacheKey = `${primaryModel}::${JSON.stringify(userPayload)}`;
    const nowMs = Date.now();
    const cachedHit = geminiSessionCache.get(cacheKey);
    if (cachedHit && nowMs < cachedHit.expiresAt) {
      lastGeminiEval = cachedHit.evalData;
      lastGeminiMeta = { status: "COMPLETED", model: `${cachedHit.model} · cache`, latency_ms: 0, error: null, from_cache: true };
      refreshDualAiVisibility();
      return;
    }
    if (nowMs < geminiCooldownUntilMs) {
      const waitS = Math.max(1, Math.ceil((geminiCooldownUntilMs - nowMs) / 1000));
      lastGeminiEval = null;
      lastGeminiMeta = {
        status: "FAILED",
        model: primaryModel,
        latency_ms: 0,
        rate_limited: true,
        error: `Gemini đang trong thời gian chờ chống quá tải 429 (còn ~${waitS}s). Hệ thống giữ nguyên kết quả Soil AI v2 cục bộ.`
      };
      refreshDualAiVisibility();
      return;
    }

    lastGeminiMeta = { status: "PENDING", model: primaryModel, latency_ms: 0, error: null };
    lastGeminiEval = null;
    refreshDualAiVisibility();

    const baseReqBody = {
      system_instruction: { parts: [{ text: GEMINI_CONFIG.system_instruction_vi }] },
      contents: [{ role: "user", parts: [{ text: "Hãy phân tích mẫu đất thực địa sau và trả về JSON theo đúng schema quy định:\n" + JSON.stringify(userPayload) }] }],
    };

    const models = primaryModel === fallbackModel ? [primaryModel] : [primaryModel, fallbackModel];
    const t0 = performance.now();
    let lastErr = "Không kết nối được Gemini AI.";
    let usedModel = primaryModel;
    let isRateLimited = false;

    for (let i = 0; i < models.length; i++) {
      usedModel = models[i];
      const genCfg = {
        responseMimeType: "application/json",
        responseSchema: GEMINI_CONFIG.response_schema,
      };
      if (usedModel !== "gemini-helium") {
        genCfg.temperature = 0.2;
      }
      const reqBody = { ...baseReqBody, generationConfig: genCfg };
      try {
        const resp = await fetch(`https://generativelanguage.googleapis.com/v1beta/models/${encodeURIComponent(usedModel)}:generateContent`, {
          method: "POST",
          headers: { "Content-Type": "application/json", "x-goog-api-key": key },
          body: JSON.stringify(reqBody),
        });
        if (resp.status === 404 && i + 1 < models.length) continue;
        if (resp.status === 429) {
          const retryHdr = parseFloat(resp.headers.get("retry-after") || "60");
          const waitSec = Number.isFinite(retryHdr) && retryHdr > 0 ? Math.min(300, Math.max(5, retryHdr)) : 60;
          geminiCooldownUntilMs = Date.now() + waitSec * 1000;
          isRateLimited = true;
          lastErr = `Gemini chạm giới hạn lưu lượng (HTTP 429, tạm dừng ~${Math.round(waitSec)}s). Hệ thống giữ nguyên kết quả Soil AI v2 cục bộ.`;
          break;
        }
        if (!resp.ok) {
          const errJson = await resp.json().catch(() => ({}));
          lastErr = `HTTP ${resp.status}: ${errJson?.error?.message || "Lỗi từ Gemini API"}`;
          break;
        }
        const body = await resp.json();
        const rawText = (body?.candidates?.[0]?.content?.parts || []).filter((p) => !p.thought).map((p) => p.text || "").join("").trim();
        const parsed = JSON.parse(rawText);
        const normEval = normalizeSandboxGemini(parsed, inp, usedModel);
        geminiSessionCache.set(cacheKey, { model: usedModel, evalData: normEval, expiresAt: Date.now() + 30 * 60 * 1000 });
        lastGeminiEval = normEval;
        lastGeminiMeta = { status: "COMPLETED", model: usedModel, latency_ms: Math.round(performance.now() - t0), error: null, from_cache: false };
        refreshDualAiVisibility();
        return;
      } catch (err) {
        lastErr = String(err?.message || err);
        break;
      }
    }
    lastGeminiEval = null;
    lastGeminiMeta = { status: "FAILED", model: usedModel, latency_ms: Math.round(performance.now() - t0), error: lastErr, rate_limited: isRateLimited };
    refreshDualAiVisibility();
  }

  function runSingle(triggerGemini = false) {
    if (!SoilAISandboxEngine.isReady()) return;
    lastInput = readSingleInput();
    lastGeminiMeta = null;
    lastGeminiEval = null;
    const t0 = performance.now();
    const res = SoilAISandboxEngine.evaluate(lastInput);
    renderSingleResult(res, performance.now() - t0);
    refreshDualAiVisibility();
    const autoGem = Boolean(document.getElementById("in-gemini-enable")?.checked);
    const hasKey = Boolean((document.getElementById("in-gemini-key")?.value || "").trim());
    if ((triggerGemini || autoGem) && hasKey && !res.is_hardware_error) {
      runGeminiForInput(lastInput);
    }
  }

  function syncRegionPresetDropdown() {
    const sel = document.getElementById("in-region-preset");
    if (!sel) return;
    const latStr = document.getElementById("in-lat").value.trim();
    const lonStr = document.getElementById("in-lon").value.trim();
    const key = `${latStr},${lonStr}`;
    const match = Array.from(sel.options).find((o) => o.value === key);
    sel.value = match ? match.value : "custom";
  }

  function applyPreset(p) {
    document.getElementById("in-moisture").value = p.moisture;
    document.getElementById("in-temp").value = p.temp;
    document.getElementById("in-ec").value = p.ec;
    document.getElementById("in-ph").value = p.ph;
    document.getElementById("in-n").value = p.n;
    document.getElementById("in-p").value = p.p;
    document.getElementById("in-k").value = p.k;
    const labEl = document.getElementById("in-npk-lab");
    if (labEl) labEl.checked = Boolean(p.labNpk);
    document.getElementById("in-lat").value = p.lat ?? "";
    document.getElementById("in-lon").value = p.lon ?? "";
    syncRegionPresetDropdown();
    const texEl = document.getElementById("in-soil-texture");
    if (texEl) texEl.value = p.soil_texture_override ?? p.soilTextureOverride ?? "";
    document.getElementById("in-crop").value = p.crop || "";
    document.getElementById("in-stage").value = p.stage || "";
    const pyEl = document.getElementById("in-planting-year");
    if (pyEl) pyEl.value = p.planting_year ?? p.plantingYear ?? "";
    document.getElementById("in-sg-mode").value = p.sg || "valid_10";
    document.getElementById("custom-raw-wrap").classList.add("hidden");
    runSingle();
  }

  function evaluateAssertions(res, exp) {
    const checks = [];
    if (!exp || typeof exp !== "object") return checks;
    const add = (label, ok, actual) => checks.push({ label, ok: Boolean(ok), actual });

    if (exp.is_hardware_error !== undefined) {
      add(`is_hardware_error == ${exp.is_hardware_error}`, res.is_hardware_error === exp.is_hardware_error, res.is_hardware_error);
    }
    if (!res.is_hardware_error) {
      if (exp.is_anomaly !== undefined) {
        add(`is_anomaly == ${exp.is_anomaly}`, res.anomaly_detection?.is_anomaly === exp.is_anomaly, res.anomaly_detection?.is_anomaly);
      }
      if (exp.sensor_guard_status) {
        add(`sensor_guard == ${exp.sensor_guard_status}`, res.sensor_guard?.status === exp.sensor_guard_status, res.sensor_guard?.status);
      }
      if (Array.isArray(exp.risk_level_in)) {
        add(`risk_level in [${exp.risk_level_in.join(",")}]`, exp.risk_level_in.includes(res.risk_level), res.risk_level);
      }
      if (Array.isArray(exp.stage_status_in)) {
        const st = res.stage_soil_analysis?.stage_status;
        add(`stage_status in [${exp.stage_status_in.join(",")}]`, exp.stage_status_in.includes(st), st);
      }
      if (exp.first_step_priority) {
        const p1 = res.action_plan?.[0]?.priority;
        add(`step#1 priority == ${exp.first_step_priority}`, p1 === exp.first_step_priority, p1);
      }
      if (exp.suggested_stage) {
        const sug = res.stage_soil_analysis?.stage_suggestion?.suggested_stage;
        add(`suggested_stage == ${exp.suggested_stage}`, sug === exp.suggested_stage, sug);
      }
      if (exp.warning_contains) {
        const allW = (res.stage_soil_analysis?.stage_warnings || []).join(" ").toLowerCase();
        add(`warning contains "${exp.warning_contains}"`, allW.includes(exp.warning_contains.toLowerCase()), allW || "(none)");
      }
      if (exp.action_contains) {
        const allA = (res.action_plan || []).map((a) => `${a.title} ${a.detail}`).join(" ").toLowerCase();
        add(`action contains "${exp.action_contains}"`, allA.includes(exp.action_contains.toLowerCase()), res.action_plan?.[0]?.title || "(none)");
      }
      if (exp.title_not_contains) {
        const t = String(res.overall_title || "").toLowerCase();
        add(`title NOT contains "${exp.title_not_contains}"`, !t.includes(exp.title_not_contains.toLowerCase()), res.overall_title);
      }
      if (Array.isArray(exp.top_crop_in)) {
        const topIds = (res.crop_recommendations || []).map((c) => c.crop_id);
        add(`top5 includes one of [${exp.top_crop_in.join(",")}]`, exp.top_crop_in.some((cid) => topIds.includes(cid)), topIds.join(", "));
      }
    }
    return checks;
  }

  function runBatchSuite() {
    if (!SoilAISandboxEngine.isReady()) return;
    let cases;
    try {
      cases = JSON.parse(document.getElementById("batch-input").value);
      if (!Array.isArray(cases)) throw new Error("JSON phải là một mảng [] các kịch bản test.");
    } catch (e) {
      alert("Lỗi đọc JSON Batch Test: " + e.message);
      return;
    }

    const t0 = performance.now();
    let passed = 0, failed = 0;
    lastBatchReport = [];
    const tbody = document.getElementById("batch-tbody");
    tbody.innerHTML = "";

    cases.forEach((tc, idx) => {
      const inp = { ...(tc.input || {}) };
      if (!inp.raw_samples) {
        inp.raw_samples = makeBatchSamples(inp.sg_mode || "valid_10", Number(inp.moisture), Number(inp.temperature), Number(inp.ec), Number(inp.ph));
      }
      const res = SoilAISandboxEngine.evaluate(inp);
      const checks = evaluateAssertions(res, tc.expected);
      const isPass = checks.every((c) => c.ok);
      if (isPass) passed++; else failed++;
      lastBatchReport.push({ index: idx + 1, name: tc.name || `Case #${idx + 1}`, pass: isPass, input: tc.input, expected: tc.expected, checks, result: res });

      const actualSummary = res.is_hardware_error
        ? `HARDWARE_ERROR: ${(res.fault_reasons || []).join("; ")}`
        : `Health=${res.soil_health.health_score} (${res.soil_health.code}) · Risk=${res.risk_level} · Guard=${res.sensor_guard.status}` +
          (res.stage_soil_analysis ? ` · Stage=${res.stage_soil_analysis.stage_score}/100 (${res.stage_soil_analysis.stage_status})` : "") +
          ` · Top1=${res.crop_recommendations?.[0]?.crop_vi || "--"} · Step1="${res.action_plan?.[0]?.title || "--"}"`;

      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td>${idx + 1}</td>
        <td><strong>${esc(tc.name || `Case #${idx + 1}`)}</strong></td>
        <td><span class="pill ${isPass ? "pill-ok" : "pill-danger"}">${isPass ? "PASS" : "FAIL"}</span></td>
        <td style="font-size:0.79rem;">${esc(actualSummary)}</td>
        <td style="font-size:0.77rem;">${checks.length ? checks.map((c) => `<div style="color:${c.ok ? "var(--brand-dark)" : "var(--danger)"};">${c.ok ? "✅" : "❌"} ${esc(c.label)} <span style="color:var(--ink-muted);">(thực tế: ${esc(c.actual)})</span></div>`).join("") : '<span style="color:var(--ink-muted);">Không có assertion (chỉ quan sát)</span>'}</td>
        <td><button type="button" class="btn btn-sm btn-load-case" data-idx="${idx}">Mở chi tiết</button></td>
      `;
      tbody.appendChild(tr);
    });

    const elapsed = (performance.now() - t0).toFixed(1);
    document.getElementById("batch-summary").innerHTML = `
      <span class="pill ${failed === 0 ? "pill-ok" : "pill-danger"}">Kết quả: ${passed}/${cases.length} PASS (${failed} FAIL)</span>
      <span class="pill pill-info">Tổng thời gian chạy: ${elapsed} ms</span>
    `;

    tbody.querySelectorAll(".btn-load-case").forEach((btn) => {
      btn.addEventListener("click", () => {
        const item = lastBatchReport[Number(btn.dataset.idx)];
        const inp = item.input || {};
        applyPreset({
          moisture: inp.moisture ?? 45, temp: inp.temperature ?? 27, ec: inp.ec ?? 650, ph: inp.ph ?? 6.2,
          n: inp.nitrogen ?? 60, p: inp.phosphorus ?? 25, k: inp.potassium ?? 90, labNpk: Boolean(inp.npk_is_lab_verified),
          lat: inp.latitude ?? "", lon: inp.longitude ?? "",
          crop: inp.target_crop_id || "", stage: inp.growth_stage || "",
          planting_year: inp.planting_year ?? "", sg: inp.sg_mode || "valid_10"
        });
        switchTab("single");
      });
    });
  }

  function switchTab(which) {
    const isSingle = which === "single";
    document.getElementById("panel-single").classList.toggle("hidden", !isSingle);
    document.getElementById("panel-batch").classList.toggle("hidden", isSingle);
    document.getElementById("tab-single-btn").classList.toggle("active", isSingle);
    document.getElementById("tab-batch-btn").classList.toggle("active", !isSingle);
  }

  async function copyText(text, label) {
    try {
      await navigator.clipboard.writeText(text);
      alert("Đã copy " + label + " vào clipboard!");
    } catch (_) {
      window.prompt("Copy thủ công " + label + ":", text);
    }
  }

  async function boot() {
    // Populate dropdowns
    const cropSel = document.getElementById("in-crop");
    cropSel.innerHTML = `<option value="">Đất trống (AI tự gợi ý Top 5)</option>` +
      MANIFEST.crop_meta.crops.map((c) => `<option value="${esc(c.crop_id)}">${esc(c.name_vi)} (${esc(c.crop_id)})</option>`).join("");
    cropSel.value = "durian";

    const stageSel = document.getElementById("in-stage");
    stageSel.innerHTML = `<option value="">-- Không chọn giai đoạn --</option>` +
      MANIFEST.stage_profiles.stages.map((s) => `<option value="${esc(s.stage)}">${esc(s.label_vi)}</option>`).join("");
    stageSel.value = "flowering";

    const texSel = document.getElementById("in-soil-texture");
    if (texSel) {
      const presets = MANIFEST.stage_profiles.soil_texture_presets || {};
      texSel.innerHTML = `<option value="">Tự động theo GPS (SoilGrids 0.05°)</option>` +
        Object.entries(presets).map(([pid, pdata]) => `<option value="${esc(pid)}">${esc(pdata.label_vi)} (${esc(pid)})</option>`).join("");
      texSel.value = "";
      texSel.addEventListener("change", runSingle);
    }

    const pyElBoot = document.getElementById("in-planting-year");
    if (pyElBoot) pyElBoot.max = String(new Date().getFullYear());

    const presetBar = document.getElementById("scenario-presets");
    PRESETS.forEach((p) => {
      const b = document.createElement("button");
      b.type = "button"; b.className = "btn btn-sm"; b.textContent = p.name;
      b.addEventListener("click", () => applyPreset(p));
      presetBar.appendChild(b);
    });

    document.getElementById("in-region-preset").addEventListener("change", (e) => {
      if (e.target.value === "custom") return;
      const [lat, lon] = String(e.target.value).split(",");
      document.getElementById("in-lat").value = lat || "";
      document.getElementById("in-lon").value = lon || "";
      runSingle();
    });
    document.getElementById("in-lat").addEventListener("input", syncRegionPresetDropdown);
    document.getElementById("in-lat").addEventListener("change", syncRegionPresetDropdown);
    document.getElementById("in-lon").addEventListener("input", syncRegionPresetDropdown);
    document.getElementById("in-lon").addEventListener("change", syncRegionPresetDropdown);
    document.getElementById("in-sg-mode").addEventListener("change", (e) => {
      document.getElementById("custom-raw-wrap").classList.toggle("hidden", e.target.value !== "custom_json");
    });

    document.getElementById("btn-run-now").addEventListener("click", () => runSingle(false));
    document.getElementById("btn-run-main").addEventListener("click", () => runSingle(false));
    document.getElementById("btn-run-gemini-only").addEventListener("click", () => {
      if (!lastInput) runSingle(false);
      if (lastInput) {
        if (activeSandboxProvider === "internal") setSandboxProvider("compare");
        runGeminiForInput(lastInput);
      }
    });
    document.querySelectorAll("[data-sb-provider]").forEach((btn) => {
      btn.addEventListener("click", () => setSandboxProvider(btn.getAttribute("data-sb-provider")));
    });
    document.getElementById("tab-single-btn").addEventListener("click", () => switchTab("single"));
    document.getElementById("tab-batch-btn").addEventListener("click", () => switchTab("batch"));

    const copyJsonFn = () => lastResult && copyText(JSON.stringify(lastResult, null, 2), "JSON kết quả AI");
    document.getElementById("btn-copy-json").addEventListener("click", copyJsonFn);
    document.getElementById("btn-copy-json-2").addEventListener("click", copyJsonFn);
    document.getElementById("btn-copy-prompt-single").addEventListener("click", () => {
      if (!lastResult) return;
      const geminiBlock = lastGeminiEval
        ? JSON.stringify({ gemini_meta: lastGeminiMeta, gemini_evaluation: lastGeminiEval }, null, 2)
        : (lastGeminiMeta
            ? JSON.stringify({ gemini_meta: lastGeminiMeta, gemini_evaluation: null }, null, 2)
            : "Chưa chạy Gemini AI cho lượt đo này (hãy nhập Gemini API Key và bấm '✨ Gọi Gemini AI ngay' trước khi copy nếu muốn so sánh 2 bên).");
      const reviewText = [
        "Hãy đánh giá tính hợp lý nông học và so sánh khách quan 2 kết quả phân tích đất sau đây (AI Nội bộ Soil AI v2 tự train vs Gemini AI bên thứ 3):",
        "- Đối chiếu điểm sức khỏe, mức rủi ro, hồ sơ đất, ngưỡng thủy lý FC/WP, đánh giá theo giai đoạn, top cây trồng và thứ tự ưu tiên phác đồ hành động.",
        "- Kiểm tra xem cả 2 mô hình có tuân thủ đúng nguyên tắc N-P-K cảm biến RS485 chỉ là nội suy theo EC (khi npk_is_lab_verified = false) hay không.",
        "",
        "### INPUT",
        JSON.stringify(lastInput, null, 2),
        "",
        "### OUTPUT 1 — AI NỘI BỘ (Soil AI v2)",
        JSON.stringify(lastResult, null, 2),
        "",
        "### OUTPUT 2 — GEMINI AI (Bên thứ 3)",
        geminiBlock,
      ].join("\n");
      const label = lastGeminiEval
        ? "Input + AI Nội bộ + Gemini AI để dán review so sánh 2 bên"
        : "Input + AI Nội bộ (chưa có kết quả Gemini AI)";
      copyText(reviewText, label);
    });

    document.getElementById("batch-input").value = JSON.stringify(DEFAULT_BATCH_SUITE, null, 2);
    document.getElementById("btn-load-default-suite").addEventListener("click", () => {
      document.getElementById("batch-input").value = JSON.stringify(DEFAULT_BATCH_SUITE, null, 2);
    });
    document.getElementById("btn-copy-llm-prompt").addEventListener("click", () => copyText(LLM_PROMPT_TEMPLATE, "Prompt tạo bộ Test Case"));
    document.getElementById("btn-run-batch").addEventListener("click", runBatchSuite);
    document.getElementById("btn-copy-batch-md").addEventListener("click", () => {
      if (!lastBatchReport.length) { alert("Hãy bấm chạy Test Suite trước."); return; }
      const lines = ["# Báo cáo Kiểm thử AI Smart Soil Sandbox", "", "| # | Kịch bản | Trạng thái | Tóm tắt đầu ra AI | Chi tiết đối chiếu |", "|---|---|---|---|---|"];
      for (const r of lastBatchReport) {
        const out = r.result.is_hardware_error ? "HARDWARE_ERROR" : `Health ${r.result.soil_health.health_score}, Risk ${r.result.risk_level}, Guard ${r.result.sensor_guard.status}` + (r.result.stage_soil_analysis ? `, Stage ${r.result.stage_soil_analysis.stage_score}/100 (${r.result.stage_soil_analysis.stage_status})` : "");
        const chk = r.checks.map((c) => `${c.ok ? "PASS" : "FAIL"}: ${c.label} (${c.actual})`).join("; ");
        lines.push(`| ${r.index} | ${r.name} | **${r.pass ? "PASS" : "FAIL"}** | ${out} | ${chk} |`);
      }
      copyText(lines.join("\n"), "Báo cáo Markdown");
    });

    try {
      const t0 = performance.now();
      await SoilAISandboxEngine.init();
      const ms = (performance.now() - t0).toFixed(0);
      const stEl = document.getElementById("engine-status");
      stEl.className = "pill pill-ok";
      stEl.textContent = `Sẵn sàng (${ms} ms · 33 XGBoost · 45,857 GPS cells)`;
      applyPreset(PRESETS[0]);
    } catch (err) {
      const stEl = document.getElementById("engine-status");
      stEl.className = "pill pill-danger";
      stEl.textContent = "Lỗi nạp mô hình: " + err.message;
    }
  }

  document.addEventListener("DOMContentLoaded", boot);
})();
</script>
</body>
</html>
"""


def main() -> None:
    manifest, models_b64, grid_b64 = build_payloads()
    manifest_json = json.dumps(manifest, ensure_ascii=False, separators=(",", ":"))
    gemini_cfg_json = json.dumps(_load_gemini_ssot_constants(), ensure_ascii=False, separators=(",", ":"))
    html = (
        HTML_TEMPLATE.replace("__MANIFEST_JSON__", manifest_json)
        .replace("__MODELS_B64__", models_b64)
        .replace("__GRID_B64__", grid_b64)
        .replace("__GEMINI_CONFIG_JSON__", gemini_cfg_json)
    )
    OUT_HTML_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_HTML_PATH.write_text(html, encoding="utf-8")
    size_mb = OUT_HTML_PATH.stat().st_size / (1024 * 1024)
    print(f"Built standalone single-file AI Sandbox: {OUT_HTML_PATH} ({size_mb:.2f} MB)")
    print(f"  - Models payload (gzip+b64): {len(models_b64)/1024:.1f} KB")
    print(f"  - EnvGrid payload (gzip+b64): {len(grid_b64)/1024:.1f} KB")
    print(f"  - Manifest JSON: {len(manifest_json)/1024:.1f} KB")


if __name__ == "__main__":
    main()
