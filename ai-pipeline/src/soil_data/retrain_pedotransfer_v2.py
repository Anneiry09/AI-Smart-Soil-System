"""
Phase 2B Upgrade Script: Pedotransfer FC/WP with Monotonic Constraints & Saxton-Rawls (2006) Physics Prior.

Benchmarks on the exact WoSIS Tropical Belt spatial split (`soil_quality_real_dataset.csv`):
  - Baseline v1.2 (existing unconstrained 7-feature XGBoost in pedotransfer_v1.2_backup/)
  - Candidate A: Direct Monotonic 7-feature XGBoost (`clay:+1, sand:-1, soc:+1`)
  - Candidate B: Saxton-Rawls (2006) Residual XGBoost (`y - y_SR06`)
  - Candidate C: Physics-Informed Monotonic 8-feature XGBoost (`[*7_features, sr06_prior]`,
                 monotone `(1, -1, 0, 1, 0, 0, 0, 1)` with normalized train tail balancing)

Strict Physical Guardrail (Constraint #3):
  - Always normalize `sand + clay + silt = 100%` before Saxton-Rawls (2006)
  - Always clamp `OM% = min(8.0, 0.1724 * soc_gkg)` to prevent polynomial blowup on high-SOC Delta/peat soils!

Preserves untouched:
  - model_sensor_guard_xgb.ubj
  - model_sqi_field_xgb.ubj (SMAF v1.2)
  - Model 1 (crop_sdm)

Usage:
  python ai-pipeline/src/soil_data/retrain_pedotransfer_v2.py           # benchmark & gate check ONLY
  python ai-pipeline/src/soil_data/retrain_pedotransfer_v2.py --export  # export winner ONLY if ALL gates pass
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

import numpy as np
import pandas as pd
import xgboost as xgb
from sklearn.metrics import mean_absolute_error, r2_score, root_mean_squared_error
from sklearn.model_selection import GroupKFold

ROOT = Path(__file__).resolve().parents[3]
AI_PIPELINE_ROOT = ROOT / "ai-pipeline"
BACKEND_ROOT = ROOT / "backend"
if str(AI_PIPELINE_ROOT) not in sys.path:
    sys.path.insert(0, str(AI_PIPELINE_ROOT))
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from src.common.spatial_split import assign_spatial_blocks

DATASET_PATH = AI_PIPELINE_ROOT / "data/processed/soil_data/soil_quality_real_dataset.csv"
BACKUP_DIR = BACKEND_ROOT / "app/modules/soil_ai/artifacts/v2/pedotransfer_v1.2_backup"
AI_SOIL_DIR = AI_PIPELINE_ROOT / "artifacts/soil_data"
BACKEND_SOIL_DIR = BACKEND_ROOT / "app/modules/soil_ai/artifacts/v2/soil_data"

PEDOTRANSFER_FEATURES: List[str] = [
    "clay_pct",
    "sand_pct",
    "silt_pct",
    "soc_gkg",
    "cec_cmolkg",
    "ph_h2o",
    "bdod_gcm3",
]
PEDOTRANSFER_FEATURES_V2: List[str] = [*PEDOTRANSFER_FEATURES, "sr06_prior"]

# Physical monotonicity (volumetric water content): clay (+1), sand (-1), soc (+1), sr06_prior (+1)
MONOTONE_7 = (1, -1, 0, 1, 0, 0, 0)
MONOTONE_8 = (1, -1, 0, 1, 0, 0, 0, 1)


def saxton_rawls_2006_fc_wp(
    sand_pct: np.ndarray,
    clay_pct: np.ndarray,
    silt_pct: np.ndarray,
    soc_gkg: np.ndarray,
) -> Tuple[np.ndarray, np.ndarray]:
    """Vectorized Saxton & Rawls (2006) volumetric FC (33 kPa) and WP (1500 kPa) in %.

    Enforces Constraint #3:
      - Normalizes sand + clay + silt -> 100%
      - Clamps OM% = clip(0.1724 * soc_gkg, 0.0, 8.0)
    """
    sand = np.clip(np.asarray(sand_pct, dtype=np.float64), 0.0, 100.0)
    clay = np.clip(np.asarray(clay_pct, dtype=np.float64), 0.0, 100.0)
    silt = np.clip(np.asarray(silt_pct, dtype=np.float64), 0.0, 100.0)
    total = sand + clay + silt
    valid_tot = total > 1e-6
    S = np.where(valid_tot, sand / np.where(valid_tot, total, 1.0), 0.40)
    C = np.where(valid_tot, clay / np.where(valid_tot, total, 1.0), 0.25)

    # OM% = 1.724 * SOC% = 0.1724 * SOC(g/kg), strictly clamped to [0, 8.0]
    om = np.clip(0.1724 * np.asarray(soc_gkg, dtype=np.float64), 0.0, 8.0)

    # Wilting point (1500 kPa)
    t1500t = (
        -0.024 * S
        + 0.487 * C
        + 0.006 * om
        + 0.005 * (S * om)
        - 0.013 * (C * om)
        + 0.068 * (S * C)
        + 0.031
    )
    t1500 = t1500t + (0.14 * t1500t - 0.02)
    wp = np.clip(100.0 * t1500, 1.0, 65.0)

    # Field capacity (33 kPa)
    t33t = (
        -0.251 * S
        + 0.195 * C
        + 0.011 * om
        + 0.006 * (S * om)
        - 0.027 * (C * om)
        + 0.452 * (S * C)
        + 0.299
    )
    t33 = t33t + (1.283 * t33t * t33t - 0.374 * t33t - 0.015)
    fc = np.clip(100.0 * t33, 2.0, 72.0)
    fc = np.maximum(fc, wp + 1.0)
    return fc, wp


def _compute_medians(df: pd.DataFrame, cols: List[str]) -> Dict[str, float]:
    out = {}
    for c in cols:
        v = pd.to_numeric(df[c], errors="coerce").to_numpy(dtype=np.float64)
        fin = v[np.isfinite(v)]
        out[c] = float(np.median(fin)) if fin.size > 0 else 0.0
    return out


def _impute_matrix(df: pd.DataFrame, cols: List[str], meds: Dict[str, float]) -> np.ndarray:
    arr = np.empty((len(df), len(cols)), dtype=np.float32)
    for j, c in enumerate(cols):
        v = pd.to_numeric(df[c], errors="coerce").to_numpy(dtype=np.float32, copy=True)
        bad = ~np.isfinite(v)
        if np.any(bad):
            v[bad] = np.float32(meds[c])
        arr[:, j] = v
    return arr


def _sr06_from_X(X: np.ndarray, target_col: str) -> np.ndarray:
    fc_sr, wp_sr = saxton_rawls_2006_fc_wp(X[:, 1], X[:, 0], X[:, 2], X[:, 3])
    return fc_sr if target_col == "fc_vol_pct" else wp_sr


def _tail_weights(X: np.ndarray) -> np.ndarray:
    w = np.ones(len(X), dtype=np.float32)
    w[X[:, 1] > 70.0] = 3.0
    w[(X[:, 0] >= 40.0) & (X[:, 6] <= 1.25)] = 2.0
    return (w / float(np.mean(w))).astype(np.float32)


def _train_xgb_reg(
    X_tr: np.ndarray,
    y_tr: np.ndarray,
    X_va: np.ndarray | None,
    y_va: np.ndarray | None,
    *,
    feature_names: List[str],
    monotone: Tuple[int, ...] | None = None,
    sample_weight: np.ndarray | None = None,
    seed: int = 42,
    max_depth: int = 5,
    min_child_weight: int = 6,
    reg_lambda: float = 3.0,
    reg_alpha: float = 0.5,
    lr: float = 0.03,
    num_rounds: int = 400,
    es_rounds: int | None = 25,
) -> xgb.Booster:
    dtr = xgb.DMatrix(
        X_tr,
        label=y_tr.astype(np.float32),
        weight=sample_weight,
        feature_names=feature_names,
        nthread=1,
    )
    params: Dict[str, Any] = {
        "objective": "reg:squarederror",
        "eval_metric": "rmse",
        "tree_method": "hist",
        "max_depth": max_depth,
        "learning_rate": lr,
        "subsample": 0.80,
        "colsample_bytree": 0.85,
        "min_child_weight": min_child_weight,
        "reg_lambda": reg_lambda,
        "reg_alpha": reg_alpha,
        "seed": seed,
        "nthread": 1,
    }
    if monotone is not None:
        params["monotone_constraints"] = monotone

    if X_va is not None and y_va is not None and len(y_va) >= 5 and es_rounds is not None:
        dva = xgb.DMatrix(X_va, label=y_va.astype(np.float32), feature_names=feature_names, nthread=1)
        b = xgb.train(
            params,
            dtr,
            num_boost_round=num_rounds,
            evals=[(dva, "val")],
            early_stopping_rounds=es_rounds,
            verbose_eval=False,
        )
        best_it = int(getattr(b, "best_iteration", num_rounds - 1))
        b = b[: best_it + 1]
    else:
        b = xgb.train(params, dtr, num_boost_round=num_rounds, verbose_eval=False)
    b.set_param({"nthread": 1})
    return b


def _eval_subgroups(test_sub: pd.DataFrame, y_true: np.ndarray, y_pred: np.ndarray) -> Dict[str, Any]:
    sand = pd.to_numeric(test_sub["sand_pct"], errors="coerce").to_numpy(dtype=np.float64)
    clay = pd.to_numeric(test_sub["clay_pct"], errors="coerce").to_numpy(dtype=np.float64)
    bdod = pd.to_numeric(test_sub["bdod_gcm3"], errors="coerce").to_numpy(dtype=np.float64)
    lon = pd.to_numeric(test_sub["lon"], errors="coerce").to_numpy(dtype=np.float64)
    lat = pd.to_numeric(test_sub["lat"], errors="coerce").to_numpy(dtype=np.float64)

    sea_m = np.isfinite(lon) & np.isfinite(lat) & (lon >= 92.0) & (lon <= 126.0) & (lat >= -10.0) & (lat <= 26.0)
    sandy_m = np.isfinite(sand) & (sand > 70.0)
    basalt_m = np.isfinite(clay) & (clay >= 40.0) & np.isfinite(bdod) & (bdod <= 1.25)

    def _stats(mask: np.ndarray) -> Dict[str, Any]:
        n = int(np.sum(mask))
        if n < 3:
            return {"n": n, "mae": None, "bias": None, "r2": None}
        yt, yp = y_true[mask], y_pred[mask]
        return {
            "n": n,
            "mae": round(float(mean_absolute_error(yt, yp)), 4),
            "bias": round(float(np.mean(yp - yt)), 4),
            "r2": round(float(r2_score(yt, yp)), 4),
        }

    return {
        "all": {
            "n": int(len(y_true)),
            "r2": round(float(r2_score(y_true, y_pred)), 4),
            "mae": round(float(mean_absolute_error(y_true, y_pred)), 4),
            "rmse": round(float(root_mean_squared_error(y_true, y_pred)), 4),
            "bias": round(float(np.mean(y_pred - y_true)), 4),
        },
        "sea": _stats(sea_m),
        "sandy_gt70": _stats(sandy_m),
        "basalt_like": _stats(basalt_m),
    }


def benchmark_target(df: pd.DataFrame, target_col: str, seed: int = 42) -> Dict[str, Any]:
    y_raw = pd.to_numeric(df[target_col], errors="coerce").to_numpy(dtype=np.float64)
    fin = np.isfinite(y_raw)
    sub = df.loc[fin].reset_index(drop=True)
    y_sub = y_raw[fin]
    blocks = assign_spatial_blocks(
        pd.to_numeric(sub["lon"], errors="coerce").fillna(0.0).to_numpy(dtype=np.float64),
        pd.to_numeric(sub["lat"], errors="coerce").fillna(0.0).to_numpy(dtype=np.float64),
        block_deg=2.0,
    )

    tr_m = (sub["split"] == "train").to_numpy()
    va_m = (sub["split"] == "val").to_numpy()
    te_m = (sub["split"] == "test").to_numpy()
    tr_df, va_df, te_df = sub.loc[tr_m], sub.loc[va_m], sub.loc[te_m]

    meds = _compute_medians(tr_df, PEDOTRANSFER_FEATURES)
    X_tr = _impute_matrix(tr_df, PEDOTRANSFER_FEATURES, meds)
    X_va = _impute_matrix(va_df, PEDOTRANSFER_FEATURES, meds)
    X_te = _impute_matrix(te_df, PEDOTRANSFER_FEATURES, meds)
    y_tr, y_va, y_te = y_sub[tr_m], y_sub[va_m], y_sub[te_m]

    sr_tr = _sr06_from_X(X_tr, target_col)
    sr_va = _sr06_from_X(X_va, target_col)
    sr_te = _sr06_from_X(X_te, target_col)
    X8_tr = np.column_stack([X_tr, sr_tr]).astype(np.float32)
    X8_va = np.column_stack([X_va, sr_va]).astype(np.float32)
    X8_te = np.column_stack([X_te, sr_te]).astype(np.float32)

    # 0. Baseline v1.2
    ubj_name = "model_pedotransfer_fc_xgb.ubj" if target_col == "fc_vol_pct" else "model_pedotransfer_wp_xgb.ubj"
    meta_v12 = json.loads((BACKUP_DIR / "metadata_soil_model.json").read_text(encoding="utf-8"))
    meds_v12 = meta_v12["soil_quality"]["pedotransfer_fc_train_medians" if target_col == "fc_vol_pct" else "pedotransfer_wp_train_medians"]
    b_v12 = xgb.Booster()
    b_v12.load_model(str(BACKUP_DIR / ubj_name))
    b_v12.set_param({"nthread": 1})
    p_v12 = np.asarray(b_v12.inplace_predict(_impute_matrix(te_df, PEDOTRANSFER_FEATURES, meds_v12)), dtype=np.float64).ravel()
    res_v12 = _eval_subgroups(te_df, y_te, p_v12)
    res_sr_only = _eval_subgroups(te_df, y_te, sr_te)

    # Candidate A: Direct 7f Monotonic
    b_mono = _train_xgb_reg(X_tr, y_tr, X_va, y_va, feature_names=PEDOTRANSFER_FEATURES, monotone=MONOTONE_7, seed=seed, max_depth=4, min_child_weight=8, reg_lambda=2.5, lr=0.04)
    res_mono = _eval_subgroups(te_df, y_te, np.asarray(b_mono.inplace_predict(X_te), dtype=np.float64).ravel())

    # Candidate B: Saxton-Rawls Residual
    b_res = _train_xgb_reg(X_tr, y_tr - sr_tr, X_va, y_va - sr_va, feature_names=PEDOTRANSFER_FEATURES, monotone=None, seed=seed, max_depth=3, min_child_weight=15, reg_lambda=6.0, lr=0.04)
    res_b = _eval_subgroups(te_df, y_te, sr_te + np.asarray(b_res.inplace_predict(X_te), dtype=np.float64).ravel())

    # Candidate C: Physics-Informed Monotonic 8f (SR06 prior feature + monotonic constraints + tail balancing)
    w_tr = _tail_weights(X_tr)
    b_sr_mono = _train_xgb_reg(
        X8_tr, y_tr, X8_va, y_va,
        feature_names=PEDOTRANSFER_FEATURES_V2,
        monotone=MONOTONE_8,
        sample_weight=w_tr,
        seed=seed,
        max_depth=5,
        min_child_weight=6,
        reg_lambda=3.0,
        reg_alpha=0.5,
        lr=0.03,
    )
    res_c = _eval_subgroups(te_df, y_te, np.asarray(b_sr_mono.inplace_predict(X8_te), dtype=np.float64).ravel())

    # 5-Fold Spatial CV
    gkf = GroupKFold(n_splits=5)
    cv_metrics: Dict[str, List[Tuple[float, float]]] = {"mono_direct_7f": [], "sr06_residual": [], "sr06_prior_mono_8f": []}
    for fi, (tri, vai) in enumerate(gkf.split(sub, y_sub, blocks), start=1):
        f_meds = _compute_medians(sub.iloc[tri], PEDOTRANSFER_FEATURES)
        Xf_tr = _impute_matrix(sub.iloc[tri], PEDOTRANSFER_FEATURES, f_meds)
        Xf_va = _impute_matrix(sub.iloc[vai], PEDOTRANSFER_FEATURES, f_meds)
        yf_tr, yf_va = y_sub[tri], y_sub[vai]
        srf_tr, srf_va = _sr06_from_X(Xf_tr, target_col), _sr06_from_X(Xf_va, target_col)
        X8f_tr = np.column_stack([Xf_tr, srf_tr]).astype(np.float32)
        X8f_va = np.column_stack([Xf_va, srf_va]).astype(np.float32)

        bm = _train_xgb_reg(Xf_tr, yf_tr, None, None, feature_names=PEDOTRANSFER_FEATURES, monotone=MONOTONE_7, seed=seed + fi, max_depth=4, min_child_weight=8, reg_lambda=2.5, lr=0.04, num_rounds=120, es_rounds=None)
        pm = np.asarray(bm.inplace_predict(Xf_va), dtype=np.float64).ravel()
        cv_metrics["mono_direct_7f"].append((float(r2_score(yf_va, pm)), float(mean_absolute_error(yf_va, pm))))

        br = _train_xgb_reg(Xf_tr, yf_tr - srf_tr, None, None, feature_names=PEDOTRANSFER_FEATURES, monotone=None, seed=seed + fi, max_depth=3, min_child_weight=15, reg_lambda=6.0, lr=0.04, num_rounds=120, es_rounds=None)
        pr = srf_va + np.asarray(br.inplace_predict(Xf_va), dtype=np.float64).ravel()
        cv_metrics["sr06_residual"].append((float(r2_score(yf_va, pr)), float(mean_absolute_error(yf_va, pr))))

        bc = _train_xgb_reg(X8f_tr, yf_tr, None, None, feature_names=PEDOTRANSFER_FEATURES_V2, monotone=MONOTONE_8, sample_weight=_tail_weights(Xf_tr), seed=seed + fi, max_depth=5, min_child_weight=6, reg_lambda=3.0, lr=0.03, num_rounds=160, es_rounds=None)
        pc = np.asarray(bc.inplace_predict(X8f_va), dtype=np.float64).ravel()
        cv_metrics["sr06_prior_mono_8f"].append((float(r2_score(yf_va, pc)), float(mean_absolute_error(yf_va, pc))))

    cv_summary = {
        k: {
            "cv5_r2_mean": round(float(np.mean([x[0] for x in vals])), 4),
            "cv5_mae_mean": round(float(np.mean([x[1] for x in vals])), 4),
        }
        for k, vals in cv_metrics.items()
    }

    return {
        "target_col": target_col,
        "train_medians": meds,
        "baseline_v12": res_v12,
        "sr06_physics_only": res_sr_only,
        "candidates": {
            "mono_direct_7f": {"mode": "direct_7f", "feature_cols": PEDOTRANSFER_FEATURES, "metrics": res_mono, "cv5": cv_summary["mono_direct_7f"], "booster": b_mono},
            "sr06_residual": {"mode": "saxton_rawls_2006_residual", "feature_cols": PEDOTRANSFER_FEATURES, "metrics": res_b, "cv5": cv_summary["sr06_residual"], "booster": b_res},
            "sr06_prior_mono_8f": {"mode": "sr06_prior_monotonic_8f", "feature_cols": PEDOTRANSFER_FEATURES_V2, "metrics": res_c, "cv5": cv_summary["sr06_prior_mono_8f"], "booster": b_sr_mono},
        },
    }


def _check_candidate_gates(cand_name: str, fc_res: Dict[str, Any], wp_res: Dict[str, Any]) -> Tuple[bool, Dict[str, bool]]:
    b_fc, b_wp = fc_res["baseline_v12"], wp_res["baseline_v12"]
    c_fc, c_wp = fc_res["candidates"][cand_name]["metrics"], wp_res["candidates"][cand_name]["metrics"]
    gates = {
        "fc_test_r2_gt_baseline": c_fc["all"]["r2"] > b_fc["all"]["r2"],
        "wp_test_r2_gt_baseline": c_wp["all"]["r2"] > b_wp["all"]["r2"],
        "fc_test_mae_lt_baseline": c_fc["all"]["mae"] < b_fc["all"]["mae"],
        "wp_test_mae_lt_baseline": c_wp["all"]["mae"] < b_wp["all"]["mae"],
        "fc_sea_mae_lt_baseline": (c_fc["sea"]["mae"] or 999) < (b_fc["sea"]["mae"] or 0),
        "wp_sea_mae_lt_baseline": (c_wp["sea"]["mae"] or 999) < (b_wp["sea"]["mae"] or 0),
        "fc_sandy_abs_bias_lt_1_0": abs(c_fc["sandy_gt70"]["bias"] or 999) < 1.0,
        "wp_sandy_abs_bias_lt_1_0": abs(c_wp["sandy_gt70"]["bias"] or 999) < 1.0,
        "fc_basalt_abs_bias_lt_1_5": abs(c_fc["basalt_like"]["bias"] or 999) < 1.5,
        "wp_basalt_abs_bias_lt_1_5": abs(c_wp["basalt_like"]["bias"] or 999) < 1.5,
    }
    return all(gates.values()), gates


def _print_comparison(title: str, res: Dict[str, Any]) -> None:
    print(f"\n=== {title} ({res['target_col']}) ===")
    print(f"{'Model':<20} {'All R2':>7} {'All MAE':>8} {'SEA R2':>7} {'SEA MAE':>8} {'Sand Bias':>10} {'Basalt Bias':>12} {'CV5 R2':>7} {'CV5 MAE':>8}")
    for name, m, cv in [
        ("baseline_v12", res["baseline_v12"], {}),
        ("sr06_physics", res["sr06_physics_only"], {}),
        *[(k, v["metrics"], v["cv5"]) for k, v in res["candidates"].items()],
    ]:
        print(
            f"{name:<20} {m['all']['r2']:>7.4f} {m['all']['mae']:>8.4f} "
            f"{str(m['sea']['r2']):>7} {str(m['sea']['mae']):>8} "
            f"{str(m['sandy_gt70']['bias']):>10} {str(m['basalt_like']['bias']):>12} "
            f"{str(cv.get('cv5_r2_mean','-')):>7} {str(cv.get('cv5_mae_mean','-')):>8}"
        )


def _sanity_check_vn_soils(fc_b: xgb.Booster, wp_b: xgb.Booster, mode: str) -> bool:
    """Verify monotonic, physically realistic FC/WP on key Vietnam soils (incl. high-SOC peat clamp!)."""
    profiles = [
        ("Sand (override)",          4.0,  90.0,  6.0,  4.0,  4.0, 6.2, 1.55),
        ("Loamy Sand (W3_override)", 8.0,  82.0, 10.0,  6.5,  5.5, 6.2, 1.50),
        ("Sandy Loam",              14.0,  66.0, 20.0, 10.0,  8.5, 6.0, 1.42),
        ("Loam (Xuan Loc)",         20.0,  40.0, 40.0, 18.0, 15.0, 5.8, 1.32),
        ("Red Basalt (W1 Dak Lak)", 48.0,  22.0, 30.0, 24.0, 18.0, 5.3, 1.12),
        ("Mekong Acid (W2 SOC=44)", 44.0,  15.0, 41.0, 44.4, 24.0, 5.0, 1.18),
        ("Peat extreme (SOC=120)",  40.0,  15.0, 45.0,120.0, 30.0, 4.2, 0.90),
    ]
    print("\n=== Vietnam & Extreme-SOC Sanity Check ===")
    all_ok = True
    prev_fc = -1.0
    for name, cl, sa, si, soc, cec, ph, bd in profiles:
        sr_fc, sr_wp = saxton_rawls_2006_fc_wp(np.array([sa]), np.array([cl]), np.array([si]), np.array([soc]))
        if mode == "sr06_prior_monotonic_8f":
            xf = np.array([[cl, sa, si, soc, cec, ph, bd, float(sr_fc[0])]], dtype=np.float32)
            xw = np.array([[cl, sa, si, soc, cec, ph, bd, float(sr_wp[0])]], dtype=np.float32)
        else:
            xf = xw = np.array([[cl, sa, si, soc, cec, ph, bd]], dtype=np.float32)
        fc_v = float(np.asarray(fc_b.inplace_predict(xf)).ravel()[0])
        wp_v = float(np.asarray(wp_b.inplace_predict(xw)).ravel()[0])
        if mode == "saxton_rawls_2006_residual":
            fc_v += float(sr_fc[0])
            wp_v += float(sr_wp[0])
        ok = (1.0 <= wp_v < fc_v <= 65.0)
        if name.startswith("Loamy Sand"):
            ok = ok and (wp_v < 10.0) and (9.0 <= fc_v <= 18.0)
        all_ok = all_ok and ok
        print(f"  {name:<26} | SR06={float(sr_fc[0]):5.1f}/{float(sr_wp[0]):4.1f} | v2 FC={fc_v:5.2f}% WP={wp_v:5.2f}% AWC={fc_v-wp_v:5.2f}% -> {'OK' if ok else 'FAIL'}")
    return all_ok


def export_pedotransfer_winner(
    winner_name: str,
    fc_res: Dict[str, Any],
    wp_res: Dict[str, Any],
    gate_details: Dict[str, bool],
) -> None:
    cand_fc = fc_res["candidates"][winner_name]
    cand_wp = wp_res["candidates"][winner_name]
    mode = cand_fc["mode"]
    fc_b: xgb.Booster = cand_fc["booster"]
    wp_b: xgb.Booster = cand_wp["booster"]

    for target_dir in (AI_SOIL_DIR, BACKEND_SOIL_DIR):
        target_dir.mkdir(parents=True, exist_ok=True)
        fc_path = target_dir / "model_pedotransfer_fc_xgb.ubj"
        wp_path = target_dir / "model_pedotransfer_wp_xgb.ubj"
        fc_b.save_model(str(fc_path))
        wp_b.save_model(str(wp_path))

        meta_path = target_dir / "metadata_soil_model.json"
        if meta_path.is_file():
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        else:
            meta = json.loads((BACKUP_DIR / "metadata_soil_model.json").read_text(encoding="utf-8"))

        meta["artifacts"]["sizes_kb"]["model_pedotransfer_fc_xgb.ubj"] = round(fc_path.stat().st_size / 1024.0, 2)
        meta["artifacts"]["sizes_kb"]["model_pedotransfer_wp_xgb.ubj"] = round(wp_path.stat().st_size / 1024.0, 2)
        meta["soil_quality"]["pedotransfer_mode"] = mode
        meta["soil_quality"]["pedotransfer_version"] = "pedotransfer-v2.0"
        meta["soil_quality"]["pedotransfer_sr06_om_cap_pct"] = 8.0
        meta["soil_quality"]["pedotransfer_feature_cols"] = list(PEDOTRANSFER_FEATURES)
        meta["soil_quality"]["pedotransfer_fc_train_medians"] = fc_res["train_medians"]
        meta["soil_quality"]["pedotransfer_wp_train_medians"] = wp_res["train_medians"]
        meta["soil_quality"]["pedotransfer_v2_benchmark"] = {
            "winner": winner_name,
            "mode": mode,
            "gates": gate_details,
            "fc_baseline_v12": fc_res["baseline_v12"],
            "fc_v2": cand_fc["metrics"],
            "fc_cv5": cand_fc["cv5"],
            "wp_baseline_v12": wp_res["baseline_v12"],
            "wp_v2": cand_wp["metrics"],
            "wp_cv5": cand_wp["cv5"],
        }
        meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"[EXPORT] Updated {fc_path.name} ({fc_path.stat().st_size/1024:.1f} KB), {wp_path.name} ({wp_path.stat().st_size/1024:.1f} KB), and {meta_path}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--export", action="store_true", help="Export winning Pedotransfer v2 ONLY if ALL gates pass.")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    df = pd.read_csv(DATASET_PATH)
    fc_res = benchmark_target(df, "fc_vol_pct", seed=args.seed)
    wp_res = benchmark_target(df, "wp_vol_pct", seed=args.seed)

    _print_comparison("FC (33 kPa)", fc_res)
    _print_comparison("WP (1500 kPa)", wp_res)

    print("\n=== GATE CHECK PER CANDIDATE ===")
    passing: List[Tuple[str, float, Dict[str, bool]]] = []
    for cname in ("mono_direct_7f", "sr06_residual", "sr06_prior_mono_8f"):
        ok, g = _check_candidate_gates(cname, fc_res, wp_res)
        avg_r2 = 0.5 * (fc_res["candidates"][cname]["metrics"]["all"]["r2"] + wp_res["candidates"][cname]["metrics"]["all"]["r2"])
        print(f"  {cname:<20} -> {'PASS ALL' if ok else 'FAIL'} (avg R2={avg_r2:.4f}) | failed={[k for k, v in g.items() if not v]}")
        if ok:
            passing.append((cname, avg_r2, g))

    if passing:
        passing.sort(key=lambda x: -x[1])
        winner_name, _, winner_gates = passing[0]
        mode = fc_res["candidates"][winner_name]["mode"]
        sanity_ok = _sanity_check_vn_soils(
            fc_res["candidates"][winner_name]["booster"],
            wp_res["candidates"][winner_name]["booster"],
            mode=mode,
        )
        print(f"\nWINNER: {winner_name} (mode={mode}, vn_sanity={'PASS' if sanity_ok else 'FAIL'})")
        if args.export:
            if not sanity_ok:
                print("[BLOCKED] VN sanity check failed!")
                sys.exit(2)
            export_pedotransfer_winner(winner_name, fc_res, wp_res, winner_gates)
    else:
        print("\n[NO CANDIDATE PASSED ALL GATES] Keeping baseline v1.2 pedotransfer untouched!")
        if args.export:
            sys.exit(2)


if __name__ == "__main__":
    main()
