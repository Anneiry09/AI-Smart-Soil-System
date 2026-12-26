"""
Retrain ONLY Model 2B `model_sqi_field_xgb.ubj` using the nonlinear SMAF SQI target
and controlled edge augmentation (strictly inside train split, zero leakage into val/test).

Preserves untouched:
  - model_sensor_guard_xgb.ubj
  - model_pedotransfer_fc_xgb.ubj
  - model_pedotransfer_wp_xgb.ubj
  - Model 1 (crop_sdm)

Usage:
  python ai-pipeline/src/soil_data/retrain_sqi_smaf.py           # evaluate + gate check only
  python ai-pipeline/src/soil_data/retrain_sqi_smaf.py --export  # export to ai-pipeline & backend if all gates pass
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple

import numpy as np
import pandas as pd
import xgboost as xgb
from scipy.stats import spearmanr
from sklearn.metrics import mean_absolute_error, r2_score, root_mean_squared_error

ROOT = Path(__file__).resolve().parents[3]
AI_PIPELINE_ROOT = ROOT / "ai-pipeline"
BACKEND_ROOT = ROOT / "backend"
if str(AI_PIPELINE_ROOT) not in sys.path:
    sys.path.insert(0, str(AI_PIPELINE_ROOT))
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from src.soil_data.smaf_sqi import (
    SMAF_FEATURE_COLS,
    SMAF_WEIGHTS,
    compute_smaf_sqi_from_matrix,
)

DATASET_PATH = AI_PIPELINE_ROOT / "data/processed/soil_data/soil_quality_real_dataset.csv"
ENV_GRID_PATH = BACKEND_ROOT / "app/modules/soil_ai/artifacts/v2/env_grid_vn_sea.npz"
AI_ARTIFACTS_DIR = AI_PIPELINE_ROOT / "artifacts/soil_data"
BACKEND_ARTIFACTS_DIR = BACKEND_ROOT / "app/modules/soil_ai/artifacts/v2/soil_data"
TEST_CASES_PATH = ROOT / "docs/test_cases/soil_ai_test_cases.json"

ENV_TO_SMAF_COL = {
    "soil_ph": "ph_h2o",
    "soil_clay_pct": "clay_pct",
    "soil_sand_pct": "sand_pct",
    "soil_silt_pct": "silt_pct",
    "soil_soc_gkg": "soc_gkg",
    "soil_cec_cmolkg": "cec_cmolkg",
    "soil_bdod_gcm3": "bdod_gcm3",
}


def _impute_matrix(df: pd.DataFrame, cols: List[str], medians: Dict[str, float]) -> np.ndarray:
    arr = np.empty((len(df), len(cols)), dtype=np.float32)
    for j, col in enumerate(cols):
        med = float(medians[col])
        vals = pd.to_numeric(df[col], errors="coerce").to_numpy(dtype=np.float32, copy=True)
        bad = ~np.isfinite(vals)
        if np.any(bad):
            vals[bad] = np.float32(med)
        arr[:, j] = vals
    return arr


def _load_vn_sea_profiles(npz_path: Path, train_medians: Dict[str, float]) -> np.ndarray:
    """Extract real SoilGrids profiles from env_grid_vn_sea.npz into (M, 8) SMAF order."""
    with np.load(npz_path, allow_pickle=False) as data:
        feats = np.asarray(data["features"], dtype=np.float32)
        fcols = [str(c) for c in data["feature_cols"].tolist()]
    col_idx = {c: i for i, c in enumerate(fcols)}
    n = feats.shape[0]
    out = np.empty((n, len(SMAF_FEATURE_COLS)), dtype=np.float32)
    for j, col in enumerate(SMAF_FEATURE_COLS):
        env_col = next((k for k, v in ENV_TO_SMAF_COL.items() if v == col), None)
        if env_col is not None and env_col in col_idx:
            vals = feats[:, col_idx[env_col]].copy()
            bad = ~np.isfinite(vals)
            if np.any(bad):
                vals[bad] = np.float32(train_medians[col])
            out[:, j] = vals
        else:
            out[:, j] = np.float32(train_medians[col])
    return out


def _build_edge_augmentation(
    X_train_real: np.ndarray,
    vn_profiles: np.ndarray,
    seed: int = 42,
) -> Tuple[np.ndarray, np.ndarray]:
    """Build controlled train-only edge augmentation around real WoSIS + VN/SEA profiles.

    Ensures dense split coverage across:
      - Acidic tail: pH in [3.0, 5.4]
      - Optimal core: pH in [5.5, 7.0]
      - Alkaline tail: pH in [7.1, 9.5]
      - Normal EC: [0.05, 1.0]
      - Transition salinity: [1.0, 2.2] (dense around 1.5-2.0 dS/m)
      - Severe salinity: [2.2, 6.0]
      - Joint acid/alkaline + salinity stress interactions
    """
    rng = np.random.default_rng(seed)
    n_vn = 8000
    n_wosis = 6000

    idx_vn = rng.choice(len(vn_profiles), size=n_vn, replace=True)
    idx_wo = rng.choice(len(X_train_real), size=n_wosis, replace=True)
    base = np.vstack([vn_profiles[idx_vn], X_train_real[idx_wo]]).astype(np.float32)
    n_aug = len(base)

    # Slight natural jitter on static soil properties (keeps realistic texture sum ~100)
    base[:, 5] = np.clip(base[:, 5] * rng.uniform(0.85, 1.15, size=n_aug), 1.0, 120.0)  # soc
    base[:, 6] = np.clip(base[:, 6] * rng.uniform(0.85, 1.15, size=n_aug), 1.0, 80.0)   # cec
    base[:, 7] = np.clip(base[:, 7] + rng.normal(0.0, 0.06, size=n_aug), 0.5, 1.95)     # bdod

    # Stratified pH regimes: 30% acid, 35% optimal, 35% alkaline
    u_ph = rng.random(n_aug)
    ph = np.empty(n_aug, dtype=np.float32)
    m_acid = u_ph < 0.30
    m_opt = (u_ph >= 0.30) & (u_ph < 0.65)
    m_alk = u_ph >= 0.65
    ph[m_acid] = rng.uniform(3.0, 5.45, size=int(m_acid.sum()))
    ph[m_opt] = rng.uniform(5.5, 7.0, size=int(m_opt.sum()))
    ph[m_alk] = rng.uniform(7.05, 9.5, size=int(m_alk.sum()))
    base[:, 0] = ph

    # Stratified EC regimes: 40% safe (<=1.0), 35% transition (1.0-2.2), 25% severe (2.2-6.0)
    u_ec = rng.random(n_aug)
    ec = np.empty(n_aug, dtype=np.float32)
    e_safe = u_ec < 0.40
    e_mid = (u_ec >= 0.40) & (u_ec < 0.75)
    e_hi = u_ec >= 0.75
    ec[e_safe] = rng.uniform(0.05, 1.0, size=int(e_safe.sum()))
    ec[e_mid] = rng.uniform(1.0, 2.2, size=int(e_mid.sum()))
    ec[e_hi] = rng.uniform(2.2, 6.0, size=int(e_hi.sum()))
    base[:, 1] = ec

    y_aug = compute_smaf_sqi_from_matrix(base).astype(np.float32)
    return base, y_aug


def _benchmark_single_row_ms(booster: xgb.Booster, x_one: np.ndarray) -> float:
    for _ in range(10):
        booster.inplace_predict(x_one)
    t0 = time.perf_counter()
    for _ in range(60):
        booster.inplace_predict(x_one)
    return float((time.perf_counter() - t0) * 1000.0 / 60.0)


def _evaluate_regression(y_true: np.ndarray, y_pred: np.ndarray) -> Dict[str, float]:
    yp = np.clip(np.asarray(y_pred, dtype=np.float64), 0.0, 100.0)
    yt = np.asarray(y_true, dtype=np.float64)
    rho = float(spearmanr(yt, yp).statistic) if len(yt) > 2 else float("nan")
    return {
        "r2": round(float(r2_score(yt, yp)), 6),
        "mae": round(float(mean_absolute_error(yt, yp)), 6),
        "rmse": round(float(root_mean_squared_error(yt, yp)), 6),
        "spearman": round(rho, 6) if math.isfinite(rho) else None,
    }


def _run_14_case_probe(
    booster: xgb.Booster,
    train_medians: Dict[str, float],
) -> Tuple[Dict[str, Dict[str, Any]], List[str]]:
    """Run all 14 audit cases through the candidate booster + TreeSHAP and verify Phần C gates."""
    from app.modules.soil_ai.v2_engine import EnvGridLookup

    env_grid = EnvGridLookup(ENV_GRID_PATH)
    cases = json.loads(TEST_CASES_PATH.read_text(encoding="utf-8"))["test_cases"]
    results: Dict[str, Dict[str, Any]] = {}

    for c in cases:
        inp = c["inputs"]
        env, _ = env_grid.lookup(inp.get("lat"), inp.get("lon"))
        row = {
            "ph_h2o": float(inp["ph"]),
            "ec_dsm": float(inp["ec"]) / 1000.0,
            "clay_pct": float(env.get("soil_clay_pct", train_medians["clay_pct"])),
            "sand_pct": float(env.get("soil_sand_pct", train_medians["sand_pct"])),
            "silt_pct": float(env.get("soil_silt_pct", train_medians["silt_pct"])),
            "soc_gkg": float(env.get("soil_soc_gkg", train_medians["soc_gkg"])),
            "cec_cmolkg": float(env.get("soil_cec_cmolkg", train_medians["cec_cmolkg"])),
            "bdod_gcm3": float(env.get("soil_bdod_gcm3", train_medians["bdod_gcm3"])),
        }
        X = np.array([[row[col] for col in SMAF_FEATURE_COLS]], dtype=np.float32)
        true_smaf = float(compute_smaf_sqi_from_matrix(X)[0])
        pred = float(np.clip(booster.inplace_predict(X).ravel()[0], 0.0, 100.0))
        dmat = xgb.DMatrix(X, feature_names=SMAF_FEATURE_COLS, nthread=1)
        contribs = np.asarray(booster.predict(dmat, pred_contribs=True), dtype=np.float64)[0, :-1]
        shap_map = {col: round(float(contribs[i]), 4) for i, col in enumerate(SMAF_FEATURE_COLS)}
        results[c["id"]] = {
            "smaf_true": round(true_smaf, 2),
            "xgb_pred": round(pred, 2),
            "err": round(pred - true_smaf, 2),
            "shap": shap_map,
        }

    # Verify all 4 mandatory Phần C quantitative gates
    failures: List[str] = []
    t05 = results["T05"]
    if not (t05["shap"]["ph_h2o"] < 0.0 and t05["xgb_pred"] < 75.0):
        failures.append(f"Gate 1 FAIL (T05): ph_shap={t05['shap']['ph_h2o']}, pred={t05['xgb_pred']}")

    for cid in ("T06", "T07", "T10B"):
        ec_shap = results[cid]["shap"]["ec_dsm"]
        if not (ec_shap < 0.0):
            failures.append(f"Gate 2 FAIL ({cid}): ec_dsm shap={ec_shap} (expected < 0)")

    drop_08 = results["T08A"]["xgb_pred"] - results["T08B"]["xgb_pred"]
    if not (drop_08 >= 8.0 and results["T08B"]["shap"]["ph_h2o"] < results["T08A"]["shap"]["ph_h2o"] - 5.0):
        failures.append(
            f"Gate 3 FAIL (T08A vs T08B): drop={drop_08:.2f}, "
            f"ph_shap A={results['T08A']['shap']['ph_h2o']} vs B={results['T08B']['shap']['ph_h2o']}"
        )

    for cid in ("T01", "T08A"):
        p = results[cid]["xgb_pred"]
        if not (75.0 <= p <= 92.0):
            failures.append(f"Gate 4a FAIL ({cid}): pred={p} not in [75, 92]")
    if not (results["T10B"]["xgb_pred"] < 45.0):
        failures.append(f"Gate 4b FAIL (T10B): pred={results['T10B']['xgb_pred']} not < 45")

    return results, failures


def main() -> None:
    parser = argparse.ArgumentParser(description="Retrain Model 2B sqi_field_xgb on nonlinear SMAF SQI.")
    parser.add_argument("--export", action="store_true", help="Write updated .ubj + metadata to ai-pipeline and backend.")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    df = pd.read_csv(DATASET_PATH)
    df_train = df[df["split"] == "train"].reset_index(drop=True)
    df_val = df[df["split"] == "val"].reset_index(drop=True)
    df_test = df[df["split"] == "test"].reset_index(drop=True)

    # Preserve exact train_medians from existing metadata (computed strictly on train split)
    meta_path = BACKEND_ARTIFACTS_DIR / "metadata_soil_model.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    train_medians: Dict[str, float] = {
        col: float(meta["soil_quality"]["sqi_field_train_medians"][col]) for col in SMAF_FEATURE_COLS
    }

    X_train_real = _impute_matrix(df_train, SMAF_FEATURE_COLS, train_medians)
    X_val = _impute_matrix(df_val, SMAF_FEATURE_COLS, train_medians)
    X_test = _impute_matrix(df_test, SMAF_FEATURE_COLS, train_medians)

    y_train_real = compute_smaf_sqi_from_matrix(X_train_real).astype(np.float32)
    y_val = compute_smaf_sqi_from_matrix(X_val).astype(np.float32)
    y_test = compute_smaf_sqi_from_matrix(X_test).astype(np.float32)

    vn_profiles = _load_vn_sea_profiles(ENV_GRID_PATH, train_medians)
    X_aug, y_aug = _build_edge_augmentation(X_train_real, vn_profiles, seed=args.seed)

    X_train_all = np.vstack([X_train_real, X_aug])
    y_train_all = np.concatenate([y_train_real, y_aug])
    # Balanced sample weights: real WoSIS rows weight 1.0, edge augmentation weight 0.85
    w_train_all = np.concatenate([
        np.ones(len(X_train_real), dtype=np.float32),
        np.full(len(X_aug), 0.85, dtype=np.float32),
    ])

    dtrain = xgb.DMatrix(X_train_all, label=y_train_all, weight=w_train_all, feature_names=SMAF_FEATURE_COLS)
    dval = xgb.DMatrix(X_val, label=y_val, feature_names=SMAF_FEATURE_COLS)
    dtest = xgb.DMatrix(X_test, label=y_test, feature_names=SMAF_FEATURE_COLS)

    params: Dict[str, Any] = {
        "objective": "reg:squarederror",
        "eval_metric": "rmse",
        "max_depth": 5,
        "eta": 0.06,
        "subsample": 0.85,
        "colsample_bytree": 0.90,
        "min_child_weight": 4.0,
        "reg_lambda": 2.0,
        "reg_alpha": 0.1,
        "nthread": 1,
        "seed": int(args.seed),
    }

    evals_result: Dict[str, Any] = {}
    booster = xgb.train(
        params=params,
        dtrain=dtrain,
        num_boost_round=320,
        evals=[(dtrain, "train"), (dval, "val")],
        early_stopping_rounds=25,
        evals_result=evals_result,
        verbose_eval=False,
    )
    booster.set_param({"nthread": 1})

    val_pred = booster.predict(dval)
    test_pred = booster.predict(dtest)
    val_metrics = _evaluate_regression(y_val, val_pred)
    test_metrics = _evaluate_regression(y_test, test_pred)

    sea_mask = (
        (pd.to_numeric(df_test.get("lat"), errors="coerce") >= -11.0)
        & (pd.to_numeric(df_test.get("lat"), errors="coerce") <= 24.0)
        & (pd.to_numeric(df_test.get("lon"), errors="coerce") >= 92.0)
        & (pd.to_numeric(df_test.get("lon"), errors="coerce") <= 141.0)
    )
    sea_idx = np.flatnonzero(sea_mask.to_numpy())
    sea_metrics = _evaluate_regression(y_test[sea_idx], test_pred[sea_idx]) if sea_idx.size > 0 else {}

    size_kb = round(float(len(booster.save_raw(raw_format="ubj")) / 1024.0), 2)
    infer_ms = round(_benchmark_single_row_ms(booster, X_val[:1]), 4)

    print("=== SMAF XGBoost SQI Retrain Summary ===")
    print(f"Best iteration : {booster.best_iteration + 1} | UBJ size: {size_kb} KB | Infer: {infer_ms} ms/req")
    print(f"Train rows     : real={len(X_train_real)} + edge_aug={len(X_aug)} = {len(X_train_all)}")
    print(f"Val  (n={len(y_val):5d}) : R2={val_metrics['r2']} | RMSE={val_metrics['rmse']} | MAE={val_metrics['mae']} | Spearman={val_metrics['spearman']}")
    print(f"Test (n={len(y_test):5d}) : R2={test_metrics['r2']} | RMSE={test_metrics['rmse']} | MAE={test_metrics['mae']} | Spearman={test_metrics['spearman']}")
    if sea_metrics:
        print(f"SEA  (n={sea_idx.size:5d}) : R2={sea_metrics['r2']} | RMSE={sea_metrics['rmse']} | MAE={sea_metrics['mae']}")

    probe, failures = _run_14_case_probe(booster, train_medians)
    print("\n=== 14-CASE PROBE (SMAF TRUE vs XGB PRED + TreeSHAP) ===")
    for cid, r in probe.items():
        sh = r["shap"]
        print(
            f"{cid:4s} | true={r['smaf_true']:5.2f} pred={r['xgb_pred']:5.2f} (err={r['err']:+5.2f}) | "
            f"ph={sh['ph_h2o']:+7.2f} ec={sh['ec_dsm']:+7.2f} soc={sh['soc_gkg']:+6.2f} "
            f"cec={sh['cec_cmolkg']:+6.2f} bd={sh['bdod_gcm3']:+6.2f}"
        )

    if failures:
        print("\n[FAILED GATES]")
        for f in failures:
            print(" -", f)
        sys.exit(1)

    print("\n[ALL 4 MANDATORY PHAN C GATES PASSED!]")

    if not args.export:
        print("Dry-run complete. Re-run with --export to update ai-pipeline and backend artifacts.")
        return

    # Update metadata cleanly (preserving sensor_guard & pedotransfer sections untouched!)
    meta["model_version"] = "soil-guard-sqi-v1.2"
    meta["artifacts"]["sizes_kb"]["model_sqi_field_xgb.ubj"] = size_kb
    sq = meta["soil_quality"]
    sq["sqi_tier_cutoffs"] = [45.0, 70.0]
    sq["infer_ms_per_req"]["sqi_field_xgb"] = infer_ms
    sq["sqi_model"] = {
        "method": "smaf_nonlinear_xgb_v2",
        "description": "Nonlinear SMAF Liebig-gated SQI (0-100) over 8 field+SoilGrids features; unified directly with sqi_field_xgb output.",
        "feature_cols": list(SMAF_FEATURE_COLS),
        "weights": dict(SMAF_WEIGHTS),
        "n_train_real": int(len(X_train_real)),
        "n_train_edge_aug": int(len(X_aug)),
        "n_val_spatial": int(len(y_val)),
        "n_test_spatial": int(len(y_test)),
        "train_medians": dict(train_medians),
        "val_metrics": val_metrics,
        "test_metrics": test_metrics,
    }
    sq["xgb_benchmark_by_task"]["sqi_from_field"] = {
        "model": "xgboost_smaf_nonlinear",
        "n_train": int(len(X_train_all)),
        "n_train_real": int(len(X_train_real)),
        "n_train_edge_aug": int(len(X_aug)),
        "n_val": int(len(y_val)),
        "n_test": int(len(y_test)),
        "val_r2": val_metrics["r2"],
        "val_mae": val_metrics["mae"],
        "val_rmse": val_metrics["rmse"],
        "val_spearman": val_metrics["spearman"],
        "test_r2": test_metrics["r2"],
        "test_mae": test_metrics["mae"],
        "test_rmse": test_metrics["rmse"],
        "test_spearman": test_metrics["spearman"],
        "sea_test_n": int(sea_idx.size),
        "sea_test_r2": sea_metrics.get("r2"),
        "sea_test_mae": sea_metrics.get("mae"),
        "sea_test_rmse": sea_metrics.get("rmse"),
    }

    for target_dir in (AI_ARTIFACTS_DIR, BACKEND_ARTIFACTS_DIR):
        target_dir.mkdir(parents=True, exist_ok=True)
        ubj_out = target_dir / "model_sqi_field_xgb.ubj"
        meta_out = target_dir / "metadata_soil_model.json"
        booster.save_model(str(ubj_out))
        meta_out.write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"Exported: {ubj_out} ({size_kb} KB) & {meta_out}")


if __name__ == "__main__":
    main()
