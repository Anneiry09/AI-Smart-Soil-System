from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
import warnings
import zipfile
from pathlib import Path
from typing import Any

import joblib
import matplotlib

matplotlib.use("Agg")
import matplotlib.patches as mpatches
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import xgboost as xgb
from sklearn.exceptions import ConvergenceWarning
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    average_precision_score,
    brier_score_loss,
    f1_score,
    fbeta_score,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.neural_network import MLPClassifier
from sklearn.preprocessing import StandardScaler

_AI_PIPELINE_ROOT = Path(__file__).resolve().parents[2]
if str(_AI_PIPELINE_ROOT) not in sys.path:
    sys.path.insert(0, str(_AI_PIPELINE_ROOT))

from src.common.spatial_split import assign_spatial_blocks
from src.crop_sdm.build_crop_dataset import DATA_SOURCES_METADATA, PIPELINE_VERSION
from src.crop_sdm.fetch_soilgrids import (
    ENV_FEATURE_COLS,
    SOILGRIDS_PROPERTIES,
    sample_environment_features,
)
from src.crop_sdm.fetch_worldclim import WORLDCLIM_BIO_IDS
from src.crop_sdm.inference_crop_sdm import (
    DEFAULT_GROUP_SUITABILITY_THRESHOLDS,
    METADATA_FILENAME,
    MLP_BACKUP_FILENAME,
    RISK_TIER_BETA,
    XGB_BUNDLE_FILENAME,
    CropSDMModel,
    get_crop_risk_tier,
)

MODEL_VERSION = "crop-sdm-v1.2"
MIN_TRAIN_POS = 5
MIN_TEST_POS = 2

VIETNAM_8_REGIONS: list[tuple[str, float, float]] = [
    ("Đà Lạt (Lâm Đồng)", 108.45, 11.94),
    ("Buôn Ma Thuột (Đắk Lắk - Tây Nguyên)", 108.04, 12.67),
    ("Đồng Tháp Mười (ĐBSCL)", 105.63, 10.65),
    ("Bến Tre (ven biển ĐBSCL)", 106.38, 10.24),
    ("Phan Rang (Ninh Thuận)", 108.99, 11.57),
    ("Lục Ngạn (Bắc Giang)", 106.56, 21.37),
    ("Tân Cương (Thái Nguyên)", 105.78, 21.55),
    ("Sa Pa (Lào Cai)", 103.84, 22.34),
]


def _round_opt(val: float | None, digits: int) -> float | None:
    if val is None or not np.isfinite(val):
        return None
    return round(float(val), digits)


def _compute_train_medians(
    train_df: pd.DataFrame, feature_cols: list[str]
) -> dict[str, float]:
    medians: dict[str, float] = {}
    for col in feature_cols:
        vals = pd.to_numeric(train_df[col], errors="coerce").to_numpy(dtype=np.float64)
        finite = vals[np.isfinite(vals)]
        medians[col] = float(np.median(finite)) if finite.size > 0 else 0.0
    return medians


def _impute_features(
    df: pd.DataFrame,
    feature_cols: list[str],
    train_medians: dict[str, float],
) -> np.ndarray:
    arr = np.empty((len(df), len(feature_cols)), dtype=np.float32)
    for j, col in enumerate(feature_cols):
        med = float(train_medians.get(col, 0.0))
        vals = pd.to_numeric(df[col], errors="coerce").to_numpy(
            dtype=np.float32, copy=True
        )
        bad = ~np.isfinite(vals)
        if np.any(bad):
            vals[bad] = np.float32(med)
        arr[:, j] = vals
    return arr


def _tune_f1_threshold(y_true: np.ndarray, y_prob: np.ndarray) -> float:
    if y_true.size == 0:
        return 0.5
    pos = int(np.sum(y_true == 1))
    neg = int(np.sum(y_true == 0))
    if pos < 1 or neg < 1:
        return 0.5

    best_thr = 0.5
    best_f1 = -1.0
    for thr in np.linspace(0.05, 0.95, 91):
        preds = (y_prob >= thr).astype(np.int8)
        score = float(f1_score(y_true, preds, zero_division=0))
        if score > best_f1 + 1e-12 or (
            abs(score - best_f1) <= 1e-12 and abs(thr - 0.5) < abs(best_thr - 0.5)
        ):
            best_f1 = score
            best_thr = float(thr)
    return round(best_thr, 4)


def _compute_ece(
    y_true: np.ndarray,
    y_prob: np.ndarray,
    n_bins: int = 10,
) -> tuple[float, list[dict[str, float]]]:
    if y_true.size == 0:
        return float("nan"), []

    edges = np.linspace(0.0, 1.0, n_bins + 1)
    total = float(y_true.size)
    ece = 0.0
    bins_info: list[dict[str, float]] = []

    for i in range(n_bins):
        lo, hi = float(edges[i]), float(edges[i + 1])
        if i == n_bins - 1:
            mask = (y_prob >= lo) & (y_prob <= hi)
        else:
            mask = (y_prob >= lo) & (y_prob < hi)
        count = int(np.sum(mask))
        if count == 0:
            continue
        conf = float(np.mean(y_prob[mask]))
        acc = float(np.mean(y_true[mask]))
        ece += (count / total) * abs(acc - conf)
        bins_info.append(
            {
                "bin_center": (lo + hi) / 2.0,
                "mean_pred": conf,
                "frac_pos": acc,
                "count": float(count),
            }
        )
    return float(ece), bins_info


def _safe_predict_sklearn(clf: Any, X: np.ndarray) -> np.ndarray:
    p = clf.predict_proba(X)
    if p.shape[1] == 2:
        raw = p[:, 1].astype(np.float32, copy=False)
    else:
        cls_val = int(clf.classes_[0])
        raw = np.full(len(X), 1.0 if cls_val == 1 else 0.0, dtype=np.float32)
    return np.clip(np.where(np.isfinite(raw), raw, 0.0), 0.0, 1.0).astype(
        np.float32, copy=False
    )


def _fit_xgb_crop(
    X_tr_c: np.ndarray,
    y_tr: np.ndarray,
    X_va_c: np.ndarray,
    y_va: np.ndarray,
    seed: int,
) -> tuple[xgb.Booster, int, list[float], list[float], dict[str, float]]:
    """Fit v1.1 regularized XGBoost Compact with early stopping & gain importances."""
    pos_tr = int(np.sum(y_tr == 1))
    pos_va = int(np.sum(y_va == 1))
    neg_va = int(np.sum(y_va == 0))
    has_val = len(y_va) > 0
    # Require >= 20 val positives for reliable spatial-block early stopping;
    # otherwise fit a conservatively regularized 120-round model (still logging val logloss).
    use_early_stopping = has_val and pos_va >= 20 and neg_va >= 20

    if pos_tr >= 2000:
        params: dict[str, Any] = {
            "n_estimators": 250 if use_early_stopping else 120,
            "max_depth": 4,
            "learning_rate": 0.05,
            "subsample": 0.85,
            "colsample_bytree": 0.85,
            "min_child_weight": 5,
            "reg_lambda": 2.0,
            "reg_alpha": 0.0,
        }
    else:
        params = {
            "n_estimators": 250 if use_early_stopping else 120,
            "max_depth": 3,
            "learning_rate": 0.05,
            "subsample": 0.80,
            "colsample_bytree": 0.80,
            "min_child_weight": 10,
            "reg_lambda": 5.0,
            "reg_alpha": 0.5,
        }

    clf_xgb = xgb.XGBClassifier(
        **params,
        early_stopping_rounds=15 if use_early_stopping else None,
        tree_method="hist",
        objective="binary:logistic",
        eval_metric="logloss",
        random_state=seed,
        n_jobs=-1,
    )

    if has_val:
        clf_xgb.fit(
            X_tr_c,
            y_tr,
            eval_set=[(X_tr_c, y_tr), (X_va_c, y_va)],
            verbose=False,
        )
    else:
        clf_xgb.fit(
            X_tr_c,
            y_tr,
            eval_set=[(X_tr_c, y_tr)],
            verbose=False,
        )

    evals_res = clf_xgb.evals_result()
    train_curve = [float(v) for v in evals_res.get("validation_0", {}).get("logloss", [])]
    val_curve = [float(v) for v in evals_res.get("validation_1", {}).get("logloss", [])]

    raw_booster = clf_xgb.get_booster()
    n_rounds = int(raw_booster.num_boosted_rounds())
    best_iter = int(getattr(clf_xgb, "best_iteration", max(0, n_rounds - 1)))
    best_iter = max(0, min(best_iter, max(0, n_rounds - 1)))

    # Trim post-early-stopping trees so saved UBJ & inplace_predict match best_iteration exactly
    booster = raw_booster[: best_iter + 1] if n_rounds > 0 else raw_booster
    booster.set_param({"nthread": 1})

    raw_gain = booster.get_score(importance_type="gain")
    gain_by_col: dict[str, float] = {col: 0.0 for col in ENV_FEATURE_COLS}
    for fkey, gval in raw_gain.items():
        if fkey.startswith("f") and fkey[1:].isdigit():
            idx = int(fkey[1:])
            if 0 <= idx < len(ENV_FEATURE_COLS):
                gain_by_col[ENV_FEATURE_COLS[idx]] = float(gval)
        elif fkey in gain_by_col:
            gain_by_col[fkey] = float(gval)

    total_gain = sum(gain_by_col.values())
    if total_gain > 0.0:
        gain_by_col = {k: v / total_gain for k, v in gain_by_col.items()}

    return booster, best_iter, train_curve, val_curve, gain_by_col


def _compute_suitability(prob: np.ndarray, prior: float) -> np.ndarray:
    """Compute Bayes relative suitability score S = P / max(P + prior, 1e-9)."""
    p = np.asarray(prob, dtype=np.float64)
    return p / np.maximum(p + float(prior), 1e-9)


def _scan_group_suitability_thresholds(
    pooled_by_crop: dict[str, tuple[np.ndarray, np.ndarray]],
    crop_ids: list[str],
) -> tuple[dict[str, float], dict[str, dict[str, Any]]]:
    """Scan s_thr in [0.45..0.85] per risk tier maximizing mean crop F_beta."""
    grid = np.linspace(0.45, 0.85, 41)
    tier_order = ("perennial_high_capex", "staple_mid_cycle", "short_cycle_veg")
    chosen: dict[str, float] = {}
    tier_audit: dict[str, dict[str, Any]] = {}

    for tier in tier_order:
        beta = float(RISK_TIER_BETA[tier])
        default_thr = float(DEFAULT_GROUP_SUITABILITY_THRESHOLDS[tier])
        tier_crops = [
            cid
            for cid in crop_ids
            if get_crop_risk_tier(cid) == tier and cid in pooled_by_crop
        ]
        valid_crops = [
            cid
            for cid in tier_crops
            if int(np.sum(pooled_by_crop[cid][0] == 1)) >= MIN_TEST_POS
            and int(np.sum(pooled_by_crop[cid][0] == 0)) >= 1
        ]
        if not valid_crops:
            valid_crops = [
                cid
                for cid in tier_crops
                if int(np.sum(pooled_by_crop[cid][0] == 1)) >= 1
                and int(np.sum(pooled_by_crop[cid][0] == 0)) >= 1
            ]

        if not valid_crops:
            chosen[tier] = round(default_thr, 4)
            tier_audit[tier] = {
                "beta": beta,
                "n_crops": 0,
                "crops": [],
                "suitability_threshold": chosen[tier],
                "oof_fbeta": None,
                "oof_f1": None,
                "oof_precision": None,
                "oof_recall": None,
            }
            continue

        best_thr = default_thr
        best_fbeta = -1.0
        best_stats: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)

        for s_thr in grid:
            fbetas: list[float] = []
            f1s: list[float] = []
            precs: list[float] = []
            recs: list[float] = []
            for cid in valid_crops:
                y_c, s_c = pooled_by_crop[cid]
                preds = (s_c >= s_thr).astype(np.int8)
                fbetas.append(float(fbeta_score(y_c, preds, beta=beta, zero_division=0)))
                f1s.append(float(f1_score(y_c, preds, zero_division=0)))
                precs.append(float(precision_score(y_c, preds, zero_division=0)))
                recs.append(float(recall_score(y_c, preds, zero_division=0)))

            m_fbeta = float(np.mean(fbetas))
            if m_fbeta > best_fbeta + 1e-12 or (
                abs(m_fbeta - best_fbeta) <= 1e-12
                and abs(float(s_thr) - default_thr) < abs(best_thr - default_thr)
            ):
                best_fbeta = m_fbeta
                best_thr = float(s_thr)
                best_stats = (
                    m_fbeta,
                    float(np.mean(f1s)),
                    float(np.mean(precs)),
                    float(np.mean(recs)),
                )

        chosen[tier] = round(best_thr, 4)
        tier_audit[tier] = {
            "beta": beta,
            "n_crops": len(valid_crops),
            "crops": list(valid_crops),
            "suitability_threshold": chosen[tier],
            "oof_fbeta": round(best_stats[0], 4),
            "oof_f1": round(best_stats[1], 4),
            "oof_precision": round(best_stats[2], 4),
            "oof_recall": round(best_stats[3], 4),
        }

    return chosen, tier_audit


def _tune_group_suitability_thresholds_oof(
    dev_df: pd.DataFrame,
    crop_ids: list[str],
    feature_cols: list[str],
    seed: int = 42,
    n_folds: int = 5,
) -> tuple[dict[str, float], dict[str, Any]]:
    """Tune 3-tier suitability thresholds strictly via 5-Fold Spatial OOF inside dev_df (train+val).

    Fold-isolated priors: each fold k computes fold_train_prior strictly on fold_tr (never global,
    never fold_oof, never test) and converts p_oof -> s_oof using ONLY that fold_train_prior.
    """
    if "split" in dev_df.columns and (dev_df["split"] == "test").any():
        raise ValueError(
            "Held-out 'test' rows must NEVER be passed to _tune_group_suitability_thresholds_oof"
        )

    dev_df = dev_df.reset_index(drop=True)
    if "spatial_block" in dev_df.columns:
        blocks = dev_df["spatial_block"].astype(str).to_numpy()
    else:
        blocks = assign_spatial_blocks(
            dev_df["lon"].to_numpy(dtype=np.float64),
            dev_df["lat"].to_numpy(dtype=np.float64),
            block_deg=2.0,
        )

    fold_ids = _assign_spatial_kfolds(blocks, n_folds=n_folds, seed=seed)
    actual_folds = int(np.max(fold_ids)) + 1

    oof_y_lists: dict[str, list[np.ndarray]] = {cid: [] for cid in crop_ids}
    oof_s_lists: dict[str, list[np.ndarray]] = {cid: [] for cid in crop_ids}
    fold_priors_by_crop: dict[str, list[float]] = {cid: [] for cid in crop_ids}

    empty_X = np.empty((0, len(feature_cols)), dtype=np.float32)
    empty_y = np.empty(0, dtype=np.int8)

    print(
        f"[oof-thr] Tuning 3-tier Suitability thresholds via {actual_folds}-Fold Spatial OOF "
        f"on dev_df (n={len(dev_df):,}, test excluded)...",
        flush=True,
    )

    for k in range(actual_folds):
        oof_mask = fold_ids == k
        tr_mask = ~oof_mask
        fold_tr = dev_df.loc[tr_mask].reset_index(drop=True)
        fold_oof = dev_df.loc[oof_mask].reset_index(drop=True)

        fold_medians = _compute_train_medians(fold_tr, feature_cols)
        X_tr = _impute_features(fold_tr, feature_cols, fold_medians)
        X_oof = _impute_features(fold_oof, feature_cols, fold_medians)

        for cid in crop_ids:
            y_tr_all = fold_tr[cid].to_numpy(dtype=np.int8)
            y_oof_all = fold_oof[cid].to_numpy(dtype=np.int8)
            m_tr = y_tr_all != -1
            m_oof = y_oof_all != -1

            y_tr = y_tr_all[m_tr]
            y_oof = y_oof_all[m_oof]
            fold_train_prior = float(np.mean(y_tr == 1)) if y_tr.size > 0 else 0.0
            fold_priors_by_crop[cid].append(fold_train_prior)

            if y_oof.size == 0:
                continue

            pos_tr = int(np.sum(y_tr == 1))
            neg_tr = int(np.sum(y_tr == 0))
            if pos_tr < MIN_TRAIN_POS or neg_tr < MIN_TRAIN_POS:
                p_oof = np.full(len(y_oof), fold_train_prior, dtype=np.float32)
            else:
                booster, _, _, _, _ = _fit_xgb_crop(
                    X_tr[m_tr], y_tr, empty_X, empty_y, seed=seed + 31 * k
                )
                p_oof = np.clip(
                    np.asarray(
                        booster.inplace_predict(X_oof[m_oof]), dtype=np.float32
                    ).ravel(),
                    0.0,
                    1.0,
                )

            s_oof = _compute_suitability(p_oof, fold_train_prior)
            oof_y_lists[cid].append(y_oof)
            oof_s_lists[cid].append(s_oof)

    pooled_by_crop: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    for cid in crop_ids:
        if oof_y_lists[cid]:
            pooled_by_crop[cid] = (
                np.concatenate(oof_y_lists[cid]),
                np.concatenate(oof_s_lists[cid]),
            )

    group_thresholds, tier_audit = _scan_group_suitability_thresholds(
        pooled_by_crop=pooled_by_crop,
        crop_ids=crop_ids,
    )

    per_crop_fold_priors: dict[str, dict[str, Any]] = {}
    n_varying = 0
    for cid in crop_ids:
        priors = fold_priors_by_crop[cid]
        p_min = float(min(priors)) if priors else 0.0
        p_max = float(max(priors)) if priors else 0.0
        p_std = float(np.std(priors, ddof=0)) if priors else 0.0
        if p_max > p_min + 1e-12:
            n_varying += 1
        per_crop_fold_priors[cid] = {
            "min_fold_prior": round(p_min, 6),
            "max_fold_prior": round(p_max, 6),
            "std_fold_prior": round(p_std, 6),
            "fold_priors": [round(float(p), 6) for p in priors],
        }

    for tier, info in tier_audit.items():
        print(
            f"  [oof-thr] {tier:<22} (beta={info['beta']:.1f}, n={info['n_crops']:2d}) -> "
            f"s_thr={info['suitability_threshold']:.2f} | "
            f"OOF F_beta={info['oof_fbeta']} | F1={info['oof_f1']} | "
            f"P={info['oof_precision']} | R={info['oof_recall']}",
            flush=True,
        )

    oof_audit: dict[str, Any] = {
        "n_folds": actual_folds,
        "n_dev_rows": int(len(dev_df)),
        "fold_isolated_prior_verified": True,
        "test_split_excluded": True,
        "n_crops_with_varying_fold_priors": n_varying,
        "group_suitability_thresholds": group_thresholds,
        "tiers": tier_audit,
        "per_crop_fold_priors": per_crop_fold_priors,
    }
    return group_thresholds, oof_audit


def _evaluate_split(
    y_split_df: pd.DataFrame,
    probs_map: dict[str, np.ndarray],
    thresholds: dict[str, float],
    crop_ids: list[str],
    train_pos_map: dict[str, int],
    split_name: str,
    verbose_skip: bool = False,
    priors_map: dict[str, float] | None = None,
    group_suitability_thresholds: dict[str, float] | None = None,
) -> tuple[
    dict[str, float | None],
    dict[str, dict[str, float | None]],
    list[dict[str, float]],
]:
    aucs: list[float] = []
    pr_aucs: list[float] = []
    f1s: list[float] = []
    precs: list[float] = []
    recs: list[float] = []
    fbetas: list[float] = []
    briers: list[float] = []
    pooled_y: list[np.ndarray] = []
    pooled_p: list[np.ndarray] = []
    per_crop: dict[str, dict[str, float | None]] = {}

    use_group_suit = (
        group_suitability_thresholds is not None and priors_map is not None
    )

    for cid in crop_ids:
        y_raw = y_split_df[cid].to_numpy(dtype=np.int8)
        mask = y_raw != -1
        y_eval = y_raw[mask]
        p_eval = probs_map[cid][mask]

        pos = int(np.sum(y_eval == 1))
        neg = int(np.sum(y_eval == 0))
        train_pos = train_pos_map[cid]

        if y_eval.size > 0:
            brier = float(brier_score_loss(y_eval, p_eval))
            briers.append(brier)
            pooled_y.append(y_eval)
            pooled_p.append(p_eval)
        else:
            brier = None

        if train_pos < MIN_TRAIN_POS or pos < MIN_TEST_POS or neg < 1:
            if verbose_skip:
                print(
                    f"  [skip-metric] crop={cid:<16} train_pos={train_pos} "
                    f"{split_name}_pos={pos} {split_name}_neg={neg} -> AUC/PR-AUC=None",
                    flush=True,
                )
            auc_val: float | None = None
            pr_val: float | None = None
            f1_val: float | None = None
            prec_val: float | None = None
            rec_val: float | None = None
            fbeta_val: float | None = None
        else:
            auc_val = float(roc_auc_score(y_eval, p_eval))
            pr_val = float(average_precision_score(y_eval, p_eval))
            tier = get_crop_risk_tier(cid)
            beta = float(RISK_TIER_BETA[tier])
            if use_group_suit:
                s_thr = float(
                    group_suitability_thresholds.get(
                        tier, DEFAULT_GROUP_SUITABILITY_THRESHOLDS["staple_mid_cycle"]
                    )
                )
                s_eval = _compute_suitability(p_eval, float(priors_map[cid]))
                preds = (s_eval >= s_thr).astype(np.int8)
            else:
                preds = (p_eval >= thresholds[cid]).astype(np.int8)
            f1_val = float(f1_score(y_eval, preds, zero_division=0))
            prec_val = float(precision_score(y_eval, preds, zero_division=0))
            rec_val = float(recall_score(y_eval, preds, zero_division=0))
            fbeta_val = float(fbeta_score(y_eval, preds, beta=beta, zero_division=0))
            aucs.append(auc_val)
            pr_aucs.append(pr_val)
            f1s.append(f1_val)
            precs.append(prec_val)
            recs.append(rec_val)
            fbetas.append(fbeta_val)

        per_crop[cid] = {
            "pos": float(pos),
            "auc": auc_val,
            "pr_auc": pr_val,
            "f1": f1_val,
            "precision": prec_val,
            "recall": rec_val,
            "fbeta": fbeta_val,
            "brier": brier,
        }

    if pooled_y:
        all_y = np.concatenate(pooled_y)
        all_p = np.concatenate(pooled_p)
        ece, bins_info = _compute_ece(all_y, all_p, n_bins=10)
    else:
        ece, bins_info = float("nan"), []

    summary: dict[str, float | None] = {
        "macro_roc_auc": float(np.mean(aucs)) if aucs else None,
        "macro_pr_auc": float(np.mean(pr_aucs)) if pr_aucs else None,
        "macro_f1": float(np.mean(f1s)) if f1s else None,
        "macro_precision": float(np.mean(precs)) if precs else None,
        "macro_recall": float(np.mean(recs)) if recs else None,
        "macro_fbeta_weighted": float(np.mean(fbetas)) if fbetas else None,
        "crops_f1_lt_015": int(sum(1 for v in f1s if v < 0.15)),
        "mean_brier": float(np.mean(briers)) if briers else None,
        "ece_10bin": None if np.isnan(ece) else float(ece),
        "n_evaluated_crops": len(aucs),
    }
    return summary, per_crop, bins_info


def _assign_spatial_kfolds(
    blocks: np.ndarray, n_folds: int = 5, seed: int = 42
) -> np.ndarray:
    """Group 2-deg spatial blocks into n_folds disjoint, size-balanced folds."""
    block_sizes: dict[str, int] = {}
    for b in blocks:
        key = str(b)
        block_sizes[key] = block_sizes.get(key, 0) + 1

    unique_blocks = sorted(block_sizes.keys())
    rng = np.random.default_rng(seed)
    tie_breakers = {b: float(rng.random()) for b in unique_blocks}
    ordered = sorted(
        unique_blocks,
        key=lambda b: (-block_sizes[b], tie_breakers[b]),
    )

    k = max(2, min(int(n_folds), len(unique_blocks)))
    fold_loads = [0] * k
    block_to_fold: dict[str, int] = {}
    for b in ordered:
        best_f = int(np.argmin(fold_loads))
        block_to_fold[b] = best_f
        fold_loads[best_f] += block_sizes[b]

    return np.array([block_to_fold[str(b)] for b in blocks], dtype=np.int32)


def _run_spatial_5fold_cv(
    df: pd.DataFrame,
    crops_cfg: list[dict[str, Any]],
    crop_ids: list[str],
    seed: int = 42,
    n_folds: int = 5,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Run 5-Fold Spatial Block Cross-Validation (70/10/20 inner split) for XGBoost Compact."""
    if "spatial_block" in df.columns:
        blocks = df["spatial_block"].astype(str).to_numpy()
    else:
        blocks = assign_spatial_blocks(
            df["lon"].to_numpy(dtype=np.float64),
            df["lat"].to_numpy(dtype=np.float64),
            block_deg=2.0,
        )

    fold_ids = _assign_spatial_kfolds(blocks, n_folds=n_folds, seed=seed)
    actual_folds = int(np.max(fold_ids)) + 1

    cg_ids = [str(c["crop_id"]) for c in crops_cfg if c.get("label_strategy") == "cropgrids"]
    gbif_ids = [str(c["crop_id"]) for c in crops_cfg if c.get("label_strategy") == "gbif"]

    fold_rows: list[dict[str, Any]] = []
    print(f"[cv5] Running {actual_folds}-Fold Spatial Block CV for xgboost_compact...", flush=True)

    for f in range(actual_folds):
        test_mask = fold_ids == f
        rem_mask = ~test_mask
        rem_blocks = sorted(set(blocks[rem_mask]))
        rem_block_sizes = {
            b: int(np.sum(blocks[rem_mask] == b)) for b in rem_blocks
        }
        rng_f = np.random.default_rng(seed + 101 + f)
        perm_blocks = list(rng_f.permutation(rem_blocks))
        target_val_rows = 0.125 * int(np.sum(rem_mask))  # 12.5% of 80% = 10% total!
        val_blocks: set[str] = set()
        val_count = 0
        for b in perm_blocks:
            if val_count < target_val_rows or not val_blocks:
                val_blocks.add(str(b))
                val_count += rem_block_sizes[str(b)]
            if val_count >= target_val_rows and len(val_blocks) < len(rem_blocks):
                break
        # Ensure at least one train block exists
        if len(val_blocks) == len(rem_blocks) and len(rem_blocks) > 1:
            val_blocks.pop()

        val_mask = rem_mask & np.isin(blocks, list(val_blocks))
        train_mask = rem_mask & (~val_mask)

        tr_df = df.loc[train_mask].reset_index(drop=True)
        va_df = df.loc[val_mask].reset_index(drop=True)
        te_df = df.loc[test_mask].reset_index(drop=True)

        medians = _compute_train_medians(tr_df, ENV_FEATURE_COLS)
        X_tr = _impute_features(tr_df, ENV_FEATURE_COLS, medians)
        X_va = _impute_features(va_df, ENV_FEATURE_COLS, medians)
        X_te = _impute_features(te_df, ENV_FEATURE_COLS, medians)

        te_probs: dict[str, np.ndarray] = {}
        fold_thresholds: dict[str, float] = {}
        fold_train_pos: dict[str, int] = {}
        fold_train_priors: dict[str, float] = {}
        val_suit_by_crop: dict[str, tuple[np.ndarray, np.ndarray]] = {}

        for cid in crop_ids:
            y_tr_all = tr_df[cid].to_numpy(dtype=np.int8)
            y_va_all = va_df[cid].to_numpy(dtype=np.int8)
            m_tr = y_tr_all != -1
            m_va = y_va_all != -1
            y_tr = y_tr_all[m_tr]
            y_va = y_va_all[m_va]
            pos_tr = int(np.sum(y_tr == 1))
            neg_tr = int(np.sum(y_tr == 0))
            fold_train_pos[cid] = pos_tr
            fold_train_prior = float(pos_tr / len(y_tr)) if len(y_tr) > 0 else 0.0
            fold_train_priors[cid] = fold_train_prior

            if pos_tr < MIN_TRAIN_POS or neg_tr < MIN_TRAIN_POS:
                p_va_full = np.full(len(va_df), fold_train_prior, dtype=np.float32)
                te_probs[cid] = np.full(len(te_df), fold_train_prior, dtype=np.float32)
                fold_thresholds[cid] = 0.5
                if y_va.size > 0:
                    val_suit_by_crop[cid] = (
                        y_va,
                        _compute_suitability(p_va_full[m_va], fold_train_prior),
                    )
                continue

            booster, _, _, _, _ = _fit_xgb_crop(
                X_tr[m_tr], y_tr, X_va[m_va], y_va, seed=seed + f
            )
            p_va = np.clip(
                np.asarray(booster.inplace_predict(X_va), dtype=np.float32).ravel(),
                0.0,
                1.0,
            )
            p_te = np.clip(
                np.asarray(booster.inplace_predict(X_te), dtype=np.float32).ravel(),
                0.0,
                1.0,
            )
            te_probs[cid] = p_te
            fold_thresholds[cid] = _tune_f1_threshold(y_va, p_va[m_va])
            if y_va.size > 0:
                val_suit_by_crop[cid] = (
                    y_va,
                    _compute_suitability(p_va[m_va], fold_train_prior),
                )

        # Tune 3-tier suitability thresholds strictly on outer fold_va using ONLY fold_train_prior
        fold_group_thr, _ = _scan_group_suitability_thresholds(
            pooled_by_crop=val_suit_by_crop,
            crop_ids=crop_ids,
        )

        all_sum, _, _ = _evaluate_split(
            te_df,
            te_probs,
            fold_thresholds,
            crop_ids,
            fold_train_pos,
            f"cv_fold_{f+1}",
            priors_map=fold_train_priors,
            group_suitability_thresholds=fold_group_thr,
        )
        cg_sum = (
            _evaluate_split(
                te_df,
                te_probs,
                fold_thresholds,
                cg_ids,
                fold_train_pos,
                f"cv_cg_{f+1}",
                priors_map=fold_train_priors,
                group_suitability_thresholds=fold_group_thr,
            )[0]
            if cg_ids
            else {}
        )
        gb_sum = (
            _evaluate_split(
                te_df,
                te_probs,
                fold_thresholds,
                gbif_ids,
                fold_train_pos,
                f"cv_gb_{f+1}",
                priors_map=fold_train_priors,
                group_suitability_thresholds=fold_group_thr,
            )[0]
            if gbif_ids
            else {}
        )

        row = {
            "fold": f + 1,
            "n_train": int(len(tr_df)),
            "n_val": int(len(va_df)),
            "n_test": int(len(te_df)),
            "macro_roc_auc": _round_opt(all_sum.get("macro_roc_auc"), 4),
            "macro_pr_auc": _round_opt(all_sum.get("macro_pr_auc"), 4),
            "macro_f1": _round_opt(all_sum.get("macro_f1"), 4),
            "macro_precision": _round_opt(all_sum.get("macro_precision"), 4),
            "macro_recall": _round_opt(all_sum.get("macro_recall"), 4),
            "macro_fbeta_weighted": _round_opt(all_sum.get("macro_fbeta_weighted"), 4),
            "mean_brier": _round_opt(all_sum.get("mean_brier"), 4),
            "cg_macro_roc_auc": _round_opt(cg_sum.get("macro_roc_auc"), 4),
            "gbif_macro_roc_auc": _round_opt(gb_sum.get("macro_roc_auc"), 4),
            "thr_perennial_high_capex": fold_group_thr["perennial_high_capex"],
            "thr_staple_mid_cycle": fold_group_thr["staple_mid_cycle"],
            "thr_short_cycle_veg": fold_group_thr["short_cycle_veg"],
        }
        fold_rows.append(row)
        print(
            f"  [cv5] fold {f+1}/{actual_folds}: n_test={len(te_df):,} | "
            f"AUC={row['macro_roc_auc']} | PR-AUC={row['macro_pr_auc']} | "
            f"F1={row['macro_f1']} | P={row['macro_precision']} | R={row['macro_recall']} | "
            f"Brier={row['mean_brier']}",
            flush=True,
        )

    cv_df = pd.DataFrame(fold_rows)

    def _mean_std(col: str) -> tuple[float | None, float | None]:
        vals = pd.to_numeric(cv_df[col], errors="coerce").dropna().to_numpy(dtype=np.float64)
        if vals.size == 0:
            return None, None
        return round(float(np.mean(vals)), 4), round(float(np.std(vals, ddof=0)), 4)

    auc_m, auc_s = _mean_std("macro_roc_auc")
    pr_m, pr_s = _mean_std("macro_pr_auc")
    f1_m, f1_s = _mean_std("macro_f1")
    prec_m, prec_s = _mean_std("macro_precision")
    rec_m, rec_s = _mean_std("macro_recall")
    fb_m, fb_s = _mean_std("macro_fbeta_weighted")
    br_m, br_s = _mean_std("mean_brier")
    cg_auc_m, cg_auc_s = _mean_std("cg_macro_roc_auc")
    gb_auc_m, gb_auc_s = _mean_std("gbif_macro_roc_auc")

    cv_summary: dict[str, Any] = {
        "n_folds": actual_folds,
        "fold_isolated_prior_verified": True,
        "cv5_macro_roc_auc_mean": auc_m,
        "cv5_macro_roc_auc_std": auc_s,
        "cv5_macro_pr_auc_mean": pr_m,
        "cv5_macro_pr_auc_std": pr_s,
        "cv5_macro_f1_mean": f1_m,
        "cv5_macro_f1_std": f1_s,
        "cv5_macro_precision_mean": prec_m,
        "cv5_macro_precision_std": prec_s,
        "cv5_macro_recall_mean": rec_m,
        "cv5_macro_recall_std": rec_s,
        "cv5_macro_fbeta_weighted_mean": fb_m,
        "cv5_macro_fbeta_weighted_std": fb_s,
        "cv5_mean_brier_mean": br_m,
        "cv5_mean_brier_std": br_s,
        "cv5_cg_macro_roc_auc_mean": cg_auc_m,
        "cv5_cg_macro_roc_auc_std": cg_auc_s,
        "cv5_gbif_macro_roc_auc_mean": gb_auc_m,
        "cv5_gbif_macro_roc_auc_std": gb_auc_s,
        "folds": fold_rows,
    }
    return cv_df, cv_summary


def _discover_raster_paths(
    worldclim_dir: Path | None,
    soilgrids_dir: Path | None,
) -> tuple[dict[str, Path] | None, dict[str, Path] | None]:
    if worldclim_dir is None or soilgrids_dir is None:
        return None, None

    wc_dir = Path(worldclim_dir)
    sg_dir = Path(soilgrids_dir)
    if not wc_dir.is_dir() or not sg_dir.is_dir():
        return None, None

    wc_tifs: dict[str, Path] = {}
    for bio_id in WORLDCLIM_BIO_IDS:
        matches = sorted(wc_dir.glob(f"bio{bio_id}_*_sea.tif"))
        if not matches:
            return None, None
        wc_tifs[f"bio{bio_id}"] = matches[0]
    elev_matches = sorted(wc_dir.glob("elev_m_*_sea.tif"))
    if not elev_matches:
        return None, None
    wc_tifs["elev_m"] = elev_matches[0]

    sg_tifs: dict[str, Path] = {}
    for prop in SOILGRIDS_PROPERTIES:
        p = sg_dir / f"{prop}_0-15cm_mean_sea.tif"
        if not p.is_file():
            return None, None
        sg_tifs[prop] = p

    return wc_tifs, sg_tifs


def _build_vietnam_regional_validation(
    model: CropSDMModel,
    df_all: pd.DataFrame,
    worldclim_dir: Path | None,
    soilgrids_dir: Path | None,
) -> pd.DataFrame:
    wc_tifs, sg_tifs = _discover_raster_paths(worldclim_dir, soilgrids_dir)
    lons = np.array([r[1] for r in VIETNAM_8_REGIONS], dtype=np.float64)
    lats = np.array([r[2] for r in VIETNAM_8_REGIONS], dtype=np.float64)

    raster_df: pd.DataFrame | None = None
    if wc_tifs is not None and sg_tifs is not None:
        raster_df = sample_environment_features(
            lons=lons,
            lats=lats,
            worldclim_tifs=wc_tifs,
            soilgrids_tifs=sg_tifs,
        )

    valid_coords = df_all[["lon", "lat"]].to_numpy(dtype=np.float64)
    rows: list[dict[str, Any]] = []

    for idx, (region_name, lon, lat) in enumerate(VIETNAM_8_REGIONS):
        dists = (valid_coords[:, 0] - lon) ** 2 + (valid_coords[:, 1] - lat) ** 2
        nearest_idx = int(np.argmin(dists))
        nearest_row = df_all.iloc[nearest_idx]

        env_feats: dict[str, float] = {}
        if raster_df is not None:
            r_row = raster_df.iloc[idx]
            filled_any = False
            all_missing = True
            for col in ENV_FEATURE_COLS:
                val = float(r_row[col])
                if np.isfinite(val):
                    env_feats[col] = val
                    all_missing = False
                else:
                    env_feats[col] = float(nearest_row[col])
                    filled_any = True
            if all_missing:
                feat_source = "nearest_cell"
            elif filled_any:
                feat_source = "raster+nearest_fill"
            else:
                feat_source = "raster"
        else:
            for col in ENV_FEATURE_COLS:
                env_feats[col] = float(nearest_row[col])
            feat_source = "nearest_cell"

        recs = model.recommend(env_feats, top_k=5, rank_by="suitability")
        rec_entry: dict[str, Any] = {
            "region": region_name,
            "lon": lon,
            "lat": lat,
            "feature_source": feat_source,
            "bio1": round(float(env_feats["bio1"]), 2),
            "bio12": round(float(env_feats["bio12"]), 1),
            "elev_m": round(float(env_feats["elev_m"]), 1),
            "soil_ph": round(float(env_feats["soil_ph"]), 2),
            "soil_clay_pct": round(float(env_feats["soil_clay_pct"]), 1),
            "soil_sand_pct": round(float(env_feats["soil_sand_pct"]), 1),
        }
        summary_parts: list[str] = []
        for k in range(1, 6):
            if k <= len(recs):
                item = recs[k - 1]
                rec_entry[f"top{k}_crop"] = item["crop_id"]
                rec_entry[f"top{k}_name_vi"] = item["name_vi"]
                rec_entry[f"top{k}_suitability"] = round(float(item["suitability_score"]), 4)
                rec_entry[f"top{k}_prob"] = round(float(item["probability"]), 4)
                rec_entry[f"top{k}_lift"] = round(float(item["ecological_lift"]), 2)
                rec_entry[f"top{k}_risk_tier"] = str(item["risk_tier"])
                rec_entry[f"top{k}_suitability_threshold"] = round(
                    float(item["suitability_threshold"]), 4
                )
                rec_entry[f"top{k}_recommendation_tier"] = str(
                    item["recommendation_tier"]
                )
                rec_entry[f"top{k}_recommended"] = bool(item["recommended"])
                summary_parts.append(
                    f"{item['name_vi']} (S={item['suitability_score']:.2f}, P={item['probability'] * 100:.1f}%, {item['recommendation_tier']})"
                )
            else:
                rec_entry[f"top{k}_crop"] = ""
                rec_entry[f"top{k}_name_vi"] = ""
                rec_entry[f"top{k}_suitability"] = np.nan
                rec_entry[f"top{k}_prob"] = np.nan
                rec_entry[f"top{k}_lift"] = np.nan
                rec_entry[f"top{k}_risk_tier"] = ""
                rec_entry[f"top{k}_suitability_threshold"] = np.nan
                rec_entry[f"top{k}_recommendation_tier"] = ""
                rec_entry[f"top{k}_recommended"] = False
        rec_entry["top5_summary"] = " | ".join(summary_parts)
        rows.append(rec_entry)

    return pd.DataFrame(rows)


def _mean_padded_curve(curves: list[list[float]]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    non_empty = [c for c in curves if len(c) > 0]
    if not non_empty:
        return np.array([]), np.array([]), np.array([])
    max_len = max(len(c) for c in non_empty)
    mat = np.empty((len(non_empty), max_len), dtype=np.float64)
    for i, c in enumerate(non_empty):
        mat[i, : len(c)] = c
        if len(c) < max_len:
            mat[i, len(c) :] = c[-1]
    rounds = np.arange(1, max_len + 1)
    mean_v = np.mean(mat, axis=0)
    std_v = np.std(mat, axis=0)
    return rounds, mean_v, std_v


def _export_charts(
    charts_dir: Path,
    df_all: pd.DataFrame,
    benchmark_df: pd.DataFrame,
    per_crop_df: pd.DataFrame,
    reliability_by_model: dict[str, tuple[float | None, list[dict[str, float]]]],
    vn_val_df: pd.DataFrame,
    learning_curves: dict[str, dict[str, Any]],
    tvt_df: pd.DataFrame,
    cv5_df: pd.DataFrame,
    cv5_summary: dict[str, Any],
    feature_importances: dict[str, dict[str, float]],
) -> None:
    charts_dir.mkdir(parents=True, exist_ok=True)
    plt.rcParams.update(
        {
            "font.family": "DejaVu Sans",
            "axes.edgecolor": "#444444",
            "axes.linewidth": 0.8,
        }
    )

    # ------------------------------------------------------------------
    # Chart 01: Spatial Blocks (70/10/20) & 29-Crop Data Coverage
    # ------------------------------------------------------------------
    fig, (ax1, ax2) = plt.subplots(
        1, 2, figsize=(15.5, 7.2), gridspec_kw={"width_ratios": [1.05, 1.15]}
    )
    split_colors = {"train": "#2563EB", "val": "#F59E0B", "test": "#10B981"}
    df_sea = df_all.loc[df_all["in_sea"].astype(bool)] if "in_sea" in df_all.columns else df_all
    if df_sea.empty:
        df_sea = df_all
    n_out_sea = int(len(df_all) - len(df_sea))

    for split_name in ("train", "val", "test"):
        sub = df_sea.loc[df_sea["split"] == split_name]
        if len(sub) > 15000:
            sub = sub.sample(n=15000, random_state=42)
        tot_s = int((df_all["split"] == split_name).sum())
        pct_s = 100.0 * tot_s / max(1, len(df_all))
        ax1.scatter(
            sub["lon"],
            sub["lat"],
            s=4,
            alpha=0.55,
            c=split_colors[split_name],
            label=f"{split_name.upper()} (n={tot_s:,}, {pct_s:.1f}%)",
            edgecolors="none",
        )
    vn_rect = mpatches.Rectangle(
        (102.0, 8.0), 8.0, 16.0, linewidth=1.6, edgecolor="#DC2626", facecolor="none", linestyle="--"
    )
    ax1.add_patch(vn_rect)
    ax1.text(102.2, 24.3, "Vietnam Core", color="#DC2626", fontsize=9, fontweight="bold")
    subtitle_extra = f" (+{n_out_sea:,} global tropical rows)" if n_out_sea > 0 else ""
    ax1.set_title(
        f"70/10/20 Spatial-Block Split — SEA + VN{subtitle_extra}",
        fontsize=11.5,
        fontweight="bold",
    )
    ax1.set_xlabel("Longitude (°E)")
    ax1.set_ylabel("Latitude (°N)")
    ax1.grid(True, linestyle=":", alpha=0.4)
    ax1.legend(loc="lower left", markerscale=3, frameon=True, fontsize=8.5)

    cov_df = per_crop_df.copy()
    cov_df["total_pos"] = cov_df["train_pos"] + cov_df["val_pos"] + cov_df["test_pos"]
    cov_df = cov_df.sort_values("total_pos", ascending=True)
    bar_colors = [
        "#0284C7" if s == "cropgrids" else "#EA580C" for s in cov_df["label_strategy"]
    ]
    y_pos = np.arange(len(cov_df))
    ax2.barh(y_pos, cov_df["total_pos"], color=bar_colors, alpha=0.88, height=0.75)
    ax2.set_yticks(y_pos)
    ax2.set_yticklabels(
        [f"{r['crop_id']} ({r['name_vi']})" for _, r in cov_df.iterrows()],
        fontsize=8 if len(cov_df) > 20 else 9,
    )
    if cov_df["total_pos"].max() > 20 * max(1, cov_df["total_pos"].min()):
        ax2.set_xscale("log")
        ax2.set_xlabel("Positive Cells (log scale)")
    else:
        ax2.set_xlabel("Positive Cells")
    ax2.set_title(
        f"Positive Coverage Across {len(cov_df)} Crops (v1.2)",
        fontsize=11.5,
        fontweight="bold",
    )
    ax2.grid(True, axis="x", linestyle=":", alpha=0.4)
    legend_handles = [
        mpatches.Patch(color="#0284C7", label="CROPGRIDS v1.08 (SEA >=50ha)"),
        mpatches.Patch(color="#EA580C", label="Global Tropical GBIF (5 species)"),
    ]
    ax2.legend(handles=legend_handles, loc="lower right", frameon=True, fontsize=8.5)

    fig.tight_layout()
    fig.savefig(charts_dir / "01_spatial_blocks_and_data_coverage.png", dpi=200)
    plt.close(fig)

    # ------------------------------------------------------------------
    # Chart 02: Model Benchmark Comparison
    # ------------------------------------------------------------------
    fig, axes = plt.subplots(2, 2, figsize=(14, 9.5))
    models = list(benchmark_df["model"])
    x = np.arange(len(models))
    width = 0.25
    colors = ["#64748B", "#0EA5E9", "#16A34A"]

    def _vals(col: str) -> list[float]:
        return [0.0 if pd.isna(v) else float(v) for v in benchmark_df[col]]

    ax = axes[0, 0]
    ax.bar(x - width, _vals("test_macro_roc_auc"), width, label="Macro ROC-AUC", color="#2563EB")
    ax.bar(x, _vals("test_macro_pr_auc"), width, label="Macro PR-AUC", color="#0EA5E9")
    ax.bar(x + width, _vals("test_macro_f1"), width, label="Macro F1", color="#10B981")
    ax.set_xticks(x)
    ax.set_xticklabels(models, rotation=10)
    ax.set_ylim(0, 1.08)
    ax.set_title("Spatial-Block Test Metrics (Higher is Better)", fontweight="bold")
    ax.grid(True, axis="y", linestyle=":", alpha=0.4)
    ax.legend(fontsize=8.5)

    ax = axes[0, 1]
    ax.bar(x - width, _vals("vn_test_macro_roc_auc"), width, label="VN ROC-AUC", color="#7C3AED")
    ax.bar(x, _vals("vn_test_macro_pr_auc"), width, label="VN PR-AUC", color="#EC4899")
    ax.bar(x + width, _vals("vn_test_macro_f1"), width, label="VN Macro F1", color="#F59E0B")
    ax.set_xticks(x)
    ax.set_xticklabels(models, rotation=10)
    ax.set_ylim(0, 1.08)
    ax.set_title("Vietnam-Only Test Metrics (Higher is Better)", fontweight="bold")
    ax.grid(True, axis="y", linestyle=":", alpha=0.4)
    ax.legend(fontsize=8.5)

    ax = axes[1, 0]
    ax.bar(x - 0.16, _vals("test_mean_brier"), 0.30, label="Mean Brier", color="#EA580C")
    ax.bar(x + 0.16, _vals("test_ece_10bin"), 0.30, label="ECE (10 bins)", color="#DC2626")
    ax.set_xticks(x)
    ax.set_xticklabels(models, rotation=10)
    ax.set_title("Probability Calibration (Lower is Better)", fontweight="bold")
    ax.grid(True, axis="y", linestyle=":", alpha=0.4)
    ax.legend(fontsize=8.5)

    ax = axes[1, 1]
    sizes = _vals("artifact_size_mb")
    latencies = _vals("inference_ms_per_req")
    ax_r = ax.twinx()
    b1 = ax.bar(x - 0.16, sizes, 0.30, label="Artifact Size (MB)", color=colors, alpha=0.85)
    b2 = ax_r.bar(x + 0.16, latencies, 0.30, label="Latency (ms/req)", color="#1E293B", alpha=0.75)
    ax.set_xticks(x)
    ax.set_xticklabels(models, rotation=10)
    ax.set_ylabel("Artifact Size (MB)")
    ax_r.set_ylabel("Single-Request Latency (ms)")
    ax.set_title("VPS Deployment Efficiency (Fair Timed, nthread=1)", fontweight="bold")
    ax.grid(True, axis="y", linestyle=":", alpha=0.4)
    for bar, val in zip(b1, sizes):
        ax.text(bar.get_x() + bar.get_width() / 2, val, f"{val:.2f}MB", ha="center", va="bottom", fontsize=8)
    for bar, val in zip(b2, latencies):
        ax_r.text(bar.get_x() + bar.get_width() / 2, val, f"{val:.2f}ms", ha="center", va="bottom", fontsize=8)

    fig.suptitle("Crop SDM v1.2 Lightweight Model Benchmark", fontsize=14, fontweight="bold")
    fig.tight_layout()
    fig.savefig(charts_dir / "02_model_benchmark_comparison.png", dpi=200)
    plt.close(fig)

    # ------------------------------------------------------------------
    # Chart 03: Per-Crop Test ROC-AUC & Reliability Curve
    # ------------------------------------------------------------------
    fig, (ax1, ax2) = plt.subplots(
        1, 2, figsize=(15.5, 7.5), gridspec_kw={"width_ratios": [1.25, 1.0]}
    )
    valid_auc_df = per_crop_df.dropna(subset=["test_auc"]).sort_values("test_auc", ascending=True)
    y_pos = np.arange(len(valid_auc_df))
    c_bars = [
        "#0284C7" if s == "cropgrids" else "#EA580C" for s in valid_auc_df["label_strategy"]
    ]
    ax1.barh(y_pos, valid_auc_df["test_auc"], color=c_bars, alpha=0.88, height=0.75)
    ax1.set_yticks(y_pos)
    ax1.set_yticklabels(
        [f"{r['crop_id']} ({r['name_vi']})" for _, r in valid_auc_df.iterrows()],
        fontsize=8 if len(valid_auc_df) > 20 else 9,
    )
    if len(valid_auc_df) > 0:
        mean_auc = float(valid_auc_df["test_auc"].mean())
        ax1.axvline(
            mean_auc,
            color="#111827",
            linestyle="--",
            linewidth=1.3,
            label=f"Macro Mean = {mean_auc:.3f}",
        )
    ax1.set_xlim(0.0, 1.05)
    ax1.set_xlabel("Spatial-Block Test ROC-AUC")
    ax1.set_title(
        f"Per-Crop Test ROC-AUC ({len(valid_auc_df)} Crops, XGBoost Compact v1.2)",
        fontsize=11.5,
        fontweight="bold",
    )
    ax1.grid(True, axis="x", linestyle=":", alpha=0.4)
    handles = [
        mpatches.Patch(color="#0284C7", label="CROPGRIDS v1.08"),
        mpatches.Patch(color="#EA580C", label="Global Tropical GBIF"),
    ]
    if len(valid_auc_df) > 0:
        handles.append(
            plt.Line2D([0], [0], color="#111827", linestyle="--", label=f"Macro Mean = {mean_auc:.3f}")
        )
    ax1.legend(handles=handles, loc="lower right", frameon=True, fontsize=8.5)

    ax2.plot([0, 1], [0, 1], "k--", linewidth=1.2, label="Perfect Calibration")
    model_styles = {
        "logistic_baseline": ("#64748B", "s"),
        "mlp_compact": ("#0EA5E9", "^"),
        "xgboost_compact": ("#16A34A", "o"),
    }
    for m_name, (ece_val, bins_info) in reliability_by_model.items():
        if not bins_info:
            continue
        xs = [b["mean_pred"] for b in bins_info]
        ys = [b["frac_pos"] for b in bins_info]
        col, mk = model_styles.get(m_name, ("#333333", "o"))
        ece_str = f"{ece_val:.4f}" if ece_val is not None else "n/a"
        ax2.plot(xs, ys, marker=mk, linewidth=2.0, color=col, label=f"{m_name} (ECE={ece_str})")
    ax2.set_xlim(0.0, 1.0)
    ax2.set_ylim(0.0, 1.0)
    ax2.set_xlabel("Mean Predicted Probability")
    ax2.set_ylabel("Observed Positive Frequency")
    ax2.set_title("Reliability Diagram (Spatial-Block Test)", fontsize=11.5, fontweight="bold")
    ax2.grid(True, linestyle=":", alpha=0.4)
    ax2.legend(loc="upper left", frameon=True, fontsize=9)

    fig.tight_layout()
    fig.savefig(charts_dir / "03_per_crop_auc_and_calibration.png", dpi=200)
    plt.close(fig)

    # ------------------------------------------------------------------
    # Chart 04: Vietnam 8-Region Ecological Showcase (Relative Suitability + Prob %)
    # ------------------------------------------------------------------
    fig, axes = plt.subplots(2, 4, figsize=(19, 9.2))
    axes_flat = axes.ravel()
    for idx, row in vn_val_df.iterrows():
        if idx >= len(axes_flat):
            break
        ax = axes_flat[idx]
        names: list[str] = []
        suits: list[float] = []
        probs: list[float] = []
        bar_cols: list[str] = []
        for k in range(1, 6):
            cname = str(row.get(f"top{k}_name_vi", "") or row.get(f"top{k}_crop", ""))
            suit = row.get(f"top{k}_suitability", np.nan)
            prob = row.get(f"top{k}_prob", np.nan)
            if cname and pd.notna(suit) and pd.notna(prob):
                names.append(cname)
                suits.append(float(suit) * 100.0)
                probs.append(float(prob) * 100.0)
                bar_cols.append(
                    "#16A34A" if bool(row.get(f"top{k}_recommended", False)) else "#0EA5E9"
                )

        names_rev = names[::-1]
        suits_rev = suits[::-1]
        probs_rev = probs[::-1]
        cols_rev = bar_cols[::-1]
        y_pos = np.arange(len(names_rev))
        bars = ax.barh(y_pos, suits_rev, color=cols_rev, alpha=0.9, height=0.65)
        ax.set_yticks(y_pos)
        ax.set_yticklabels(names_rev, fontsize=8.8)
        ax.set_xlim(0, 142)
        ax.axvline(50.0, color="#64748B", linestyle=":", linewidth=1.0)
        ax.set_xlabel("Relative Suitability (%) [P/(P+prior)]", fontsize=8)
        ax.set_title(
            f"{row['region']}\nT={row['bio1']:.1f}°C | Rain={row['bio12']:.0f}mm | "
            f"Elev={row['elev_m']:.0f}m | pH={row['soil_ph']:.1f}",
            fontsize=8.8,
            fontweight="bold",
        )
        ax.grid(True, axis="x", linestyle=":", alpha=0.4)
        for bar, s_val, p_val in zip(bars, suits_rev, probs_rev):
            ax.text(
                s_val + 1.5,
                bar.get_y() + bar.get_height() / 2,
                f"S={s_val:.0f}% (P={p_val:.0f}%)",
                va="center",
                fontsize=7.6,
            )

    fig.suptitle(
        "Vietnam 8-Region Ecological Showcase — Bayes Relative Suitability & 3-Tier Risk Thresholds (XGBoost v1.2)",
        fontsize=13.5,
        fontweight="bold",
    )
    fig.tight_layout(rect=[0, 0, 1, 0.95])
    fig.savefig(charts_dir / "04_vietnam_8_regions_showcase.png", dpi=200)
    plt.close(fig)

    # ------------------------------------------------------------------
    # Chart 05: Learning Curve & Overfitting Check (Train vs Val LogLoss)
    # ------------------------------------------------------------------
    fig = plt.figure(figsize=(16, 9.5))
    gs = fig.add_gridspec(2, 4, height_ratios=[1.1, 1.0], hspace=0.35, wspace=0.28)

    # Top-left: Mean CROPGRIDS Train vs Val LogLoss
    ax_cg = fig.add_subplot(gs[0, 0:2])
    cg_tr_curves = [
        v["train_logloss"] for v in learning_curves.values() if v["label_strategy"] == "cropgrids"
    ]
    cg_va_curves = [
        v["val_logloss"] for v in learning_curves.values() if v["label_strategy"] == "cropgrids"
    ]
    cg_best = [
        v["best_iteration"] for v in learning_curves.values() if v["label_strategy"] == "cropgrids"
    ]
    r_tr, m_tr, s_tr = _mean_padded_curve(cg_tr_curves)
    r_va, m_va, s_va = _mean_padded_curve(cg_va_curves)
    if r_tr.size > 0:
        ax_cg.plot(r_tr, m_tr, color="#2563EB", linewidth=2.0, label="Mean Train LogLoss")
        ax_cg.fill_between(r_tr, m_tr - s_tr, m_tr + s_tr, color="#2563EB", alpha=0.14)
    if r_va.size > 0:
        ax_cg.plot(r_va, m_va, color="#EA580C", linewidth=2.0, label="Mean Val LogLoss")
        ax_cg.fill_between(r_va, m_va - s_va, m_va + s_va, color="#EA580C", alpha=0.14)
    if cg_best:
        mean_b = float(np.mean(cg_best)) + 1.0
        ax_cg.axvline(
            mean_b, color="#16A34A", linestyle="--", linewidth=1.4, label=f"Mean best_iter={mean_b:.0f}"
        )
    ax_cg.set_title(f"Mean LogLoss Curve — CROPGRIDS ({len(cg_tr_curves)} crops)", fontweight="bold")
    ax_cg.set_xlabel("Boosting Round")
    ax_cg.set_ylabel("Binary LogLoss")
    ax_cg.grid(True, linestyle=":", alpha=0.4)
    ax_cg.legend(fontsize=8.5)

    # Top-right: Mean GBIF Train vs Val LogLoss
    ax_gb = fig.add_subplot(gs[0, 2:4])
    gb_tr_curves = [
        v["train_logloss"] for v in learning_curves.values() if v["label_strategy"] == "gbif"
    ]
    gb_va_curves = [
        v["val_logloss"] for v in learning_curves.values() if v["label_strategy"] == "gbif"
    ]
    gb_best = [
        v["best_iteration"] for v in learning_curves.values() if v["label_strategy"] == "gbif"
    ]
    r_tr, m_tr, s_tr = _mean_padded_curve(gb_tr_curves)
    r_va, m_va, s_va = _mean_padded_curve(gb_va_curves)
    if r_tr.size > 0:
        ax_gb.plot(r_tr, m_tr, color="#2563EB", linewidth=2.0, label="Mean Train LogLoss")
        ax_gb.fill_between(r_tr, m_tr - s_tr, m_tr + s_tr, color="#2563EB", alpha=0.14)
    if r_va.size > 0:
        ax_gb.plot(r_va, m_va, color="#EA580C", linewidth=2.0, label="Mean Val LogLoss")
        ax_gb.fill_between(r_va, m_va - s_va, m_va + s_va, color="#EA580C", alpha=0.14)
    if gb_best:
        mean_b = float(np.mean(gb_best)) + 1.0
        ax_gb.axvline(
            mean_b, color="#16A34A", linestyle="--", linewidth=1.4, label=f"Mean best_iter={mean_b:.0f}"
        )
    ax_gb.set_title(f"Mean LogLoss Curve — Global Tropical GBIF ({len(gb_tr_curves)} crops)", fontweight="bold")
    ax_gb.set_xlabel("Boosting Round")
    ax_gb.set_ylabel("Binary LogLoss")
    ax_gb.grid(True, linestyle=":", alpha=0.4)
    ax_gb.legend(fontsize=8.5)

    # Bottom row: 4 representative crops
    preferred_reps = ["rice", "coffee_arabica", "coffee_robusta", "durian"]
    rep_crops = [c for c in preferred_reps if c in learning_curves]
    for c in learning_curves:
        if len(rep_crops) >= 4:
            break
        if c not in rep_crops:
            rep_crops.append(c)

    for j in range(4):
        ax_rep = fig.add_subplot(gs[1, j])
        if j < len(rep_crops):
            cid = rep_crops[j]
            info = learning_curves[cid]
            tr_c = info["train_logloss"]
            va_c = info["val_logloss"]
            bi = int(info["best_iteration"]) + 1
            if tr_c:
                ax_rep.plot(range(1, len(tr_c) + 1), tr_c, color="#2563EB", linewidth=1.8, label="Train")
            if va_c:
                ax_rep.plot(range(1, len(va_c) + 1), va_c, color="#EA580C", linewidth=1.8, label="Val")
            ax_rep.axvline(bi, color="#16A34A", linestyle="--", linewidth=1.3, label=f"best={bi}")
            ax_rep.set_title(f"{cid} ({info['name_vi']})", fontsize=10, fontweight="bold")
            ax_rep.set_xlabel("Boosting Round", fontsize=8.5)
            ax_rep.set_ylabel("LogLoss", fontsize=8.5)
            ax_rep.grid(True, linestyle=":", alpha=0.4)
            ax_rep.legend(fontsize=7.8)
        else:
            ax_rep.axis("off")

    fig.suptitle(
        "XGBoost Compact v1.2 Early-Stopping Learning Curves (Overfitting Check)",
        fontsize=13.5,
        fontweight="bold",
    )
    fig.savefig(charts_dir / "05_learning_curve_overfitting_check.png", dpi=200, bbox_inches="tight")
    plt.close(fig)

    # ------------------------------------------------------------------
    # Chart 06: Train vs Val vs Test Gap & 5-Fold Spatial Block CV
    # ------------------------------------------------------------------
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(15.5, 6.8))

    groups = [("all", "All Crops"), ("cropgrids", "CROPGRIDS (24)"), ("gbif", "GBIF (5)")]
    x_g = np.arange(len(groups))
    w = 0.24
    split_palette = {"train": "#2563EB", "val": "#F59E0B", "test": "#10B981"}

    for s_idx, split_name in enumerate(("train", "val", "test")):
        vals: list[float] = []
        for g_key, _ in groups:
            sub = tvt_df[(tvt_df["group"] == g_key) & (tvt_df["split"] == split_name)]
            v = float(sub["macro_roc_auc"].iloc[0]) if (not sub.empty and pd.notna(sub["macro_roc_auc"].iloc[0])) else 0.0
            vals.append(v)
        bars = ax1.bar(
            x_g + (s_idx - 1) * w,
            vals,
            w,
            label=split_name.upper(),
            color=split_palette[split_name],
            alpha=0.9,
        )
        for b, v in zip(bars, vals):
            if v > 0:
                ax1.text(b.get_x() + b.get_width() / 2, v + 0.01, f"{v:.3f}", ha="center", va="bottom", fontsize=8)

    ax1.set_xticks(x_g)
    ax1.set_xticklabels([lbl for _, lbl in groups], fontsize=10)
    ax1.set_ylim(0, 1.09)
    ax1.set_ylabel("Macro ROC-AUC")
    ax1.set_title("Train vs Val vs Test Generalization Gap (XGBoost v1.2)", fontsize=11.5, fontweight="bold")
    ax1.grid(True, axis="y", linestyle=":", alpha=0.4)
    ax1.legend(loc="lower right", frameon=True)

    # Right: 5-Fold Spatial CV Mean +/- Std
    cv_metrics = [
        ("macro_roc_auc", "ROC-AUC", "cv5_macro_roc_auc_mean", "cv5_macro_roc_auc_std", "#2563EB"),
        ("macro_pr_auc", "PR-AUC", "cv5_macro_pr_auc_mean", "cv5_macro_pr_auc_std", "#0EA5E9"),
        ("macro_f1", "Macro F1", "cv5_macro_f1_mean", "cv5_macro_f1_std", "#10B981"),
        ("mean_brier", "Mean Brier\n(lower better)", "cv5_mean_brier_mean", "cv5_mean_brier_std", "#EA580C"),
    ]
    x_m = np.arange(len(cv_metrics))
    means = [float(cv5_summary.get(m_k) or 0.0) for _, _, m_k, _, _ in cv_metrics]
    stds = [float(cv5_summary.get(s_k) or 0.0) for _, _, _, s_k, _ in cv_metrics]
    cols_m = [c for _, _, _, _, c in cv_metrics]

    bars = ax2.bar(
        x_m,
        means,
        yerr=stds,
        capsize=6,
        color=cols_m,
        alpha=0.82,
        width=0.52,
        error_kw={"ecolor": "#111827", "elinewidth": 1.6},
    )
    for i, (col_key, _, _, _, _) in enumerate(cv_metrics):
        if col_key in cv5_df.columns:
            pts = pd.to_numeric(cv5_df[col_key], errors="coerce").dropna().to_numpy()
            jitter = np.linspace(-0.12, 0.12, len(pts)) if len(pts) > 1 else np.array([0.0])
            ax2.scatter(
                np.full(len(pts), i) + jitter,
                pts,
                color="#111827",
                s=22,
                zorder=5,
                alpha=0.85,
                label="Individual Folds" if i == 0 else None,
            )
    for b, m_v, s_v in zip(bars, means, stds):
        ax2.text(
            b.get_x() + b.get_width() / 2,
            m_v + s_v + 0.025,
            f"{m_v:.3f}\n±{s_v:.3f}",
            ha="center",
            va="bottom",
            fontsize=8.5,
            fontweight="bold",
        )
    ax2.set_xticks(x_m)
    ax2.set_xticklabels([lbl for _, lbl, _, _, _ in cv_metrics], fontsize=9.5)
    ax2.set_ylim(0, 1.12)
    ax2.set_ylabel("Score")
    ax2.set_title(
        f"{cv5_summary.get('n_folds', 5)}-Fold Spatial Block CV (2°×2° Disjoint Blocks, Mean ± Std)",
        fontsize=11.5,
        fontweight="bold",
    )
    ax2.grid(True, axis="y", linestyle=":", alpha=0.4)
    ax2.legend(loc="upper right", frameon=True)

    fig.tight_layout()
    fig.savefig(charts_dir / "06_train_val_test_and_5fold_cv.png", dpi=200)
    plt.close(fig)

    # ------------------------------------------------------------------
    # Chart 07: Feature Importance (Global Top 17 + Arabica vs Robusta)
    # ------------------------------------------------------------------
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(15.5, 7.2))

    # Left: Global mean normalized gain importance across all fitted crops
    if feature_importances:
        imp_df = pd.DataFrame.from_dict(feature_importances, orient="index")
        global_imp = (imp_df.mean(axis=0) * 100.0).sort_values(ascending=True)
    else:
        global_imp = pd.Series({c: 0.0 for c in ENV_FEATURE_COLS})

    y_pos = np.arange(len(global_imp))
    g_colors = ["#0EA5E9" if c.startswith(("bio", "elev")) else "#D97706" for c in global_imp.index]
    bars = ax1.barh(y_pos, global_imp.values, color=g_colors, alpha=0.88, height=0.72)
    ax1.set_yticks(y_pos)
    ax1.set_yticklabels(list(global_imp.index), fontsize=9.5)
    ax1.set_xlabel("Mean Normalized Gain Importance (%)")
    ax1.set_title("Global Top-17 Environmental Feature Importance (All Crops)", fontsize=11.5, fontweight="bold")
    ax1.grid(True, axis="x", linestyle=":", alpha=0.4)
    for bar, val in zip(bars, global_imp.values):
        ax1.text(val + 0.25, bar.get_y() + bar.get_height() / 2, f"{val:.1f}%", va="center", fontsize=8)
    ax1.legend(
        handles=[
            mpatches.Patch(color="#0EA5E9", label="Climate & Elevation (WorldClim)"),
            mpatches.Patch(color="#D97706", label="Topsoil 0-15cm (SoilGrids)"),
        ],
        loc="lower right",
        frameon=True,
        fontsize=8.5,
    )

    # Right: Side-by-side Arabica vs Robusta (with fallback for mini unit tests)
    if "coffee_arabica" in feature_importances and "coffee_robusta" in feature_importances:
        c_left, lbl_left = "coffee_arabica", "Coffee Arabica (Cà phê Arabica)"
        c_right, lbl_right = "coffee_robusta", "Coffee Robusta (Cà phê Robusta)"
    else:
        avail_cids = list(feature_importances.keys())
        c_left = avail_cids[0] if len(avail_cids) >= 1 else None
        c_right = avail_cids[1] if len(avail_cids) >= 2 else c_left
        lbl_left = c_left or "Crop A"
        lbl_right = c_right or "Crop B"

    if c_left is not None and c_right is not None:
        imp_l = pd.Series(feature_importances[c_left]) * 100.0
        imp_r = pd.Series(feature_importances[c_right]) * 100.0
        combined_order = (imp_l + imp_r).sort_values(ascending=True).index.tolist()
        y_c = np.arange(len(combined_order))
        h = 0.38
        ax2.barh(y_c + h / 2, [imp_l[f] for f in combined_order], height=h, color="#7C3AED", alpha=0.88, label=lbl_left)
        ax2.barh(y_c - h / 2, [imp_r[f] for f in combined_order], height=h, color="#EA580C", alpha=0.88, label=lbl_right)
        ax2.set_yticks(y_c)
        ax2.set_yticklabels(combined_order, fontsize=9.5)
        ax2.set_xlabel("Normalized Gain Importance (%)")
        ax2.set_title(
            f"Ecological Niche Separation: {c_left} vs {c_right}",
            fontsize=11.5,
            fontweight="bold",
        )
        ax2.grid(True, axis="x", linestyle=":", alpha=0.4)
        ax2.legend(loc="lower right", frameon=True, fontsize=9)
    else:
        ax2.axis("off")

    fig.tight_layout()
    fig.savefig(charts_dir / "07_feature_importance.png", dpi=200)
    plt.close(fig)


def train_and_evaluate_crop_sdm(
    dataset_csv: Path,
    crops_cfg_path: Path,
    out_dir: Path,
    worldclim_dir: Path | None = None,
    soilgrids_dir: Path | None = None,
    seed: int = 42,
) -> dict[str, Any]:
    """Train, benchmark, calibrate, tune 3-tier OOF thresholds, run 5-fold CV, and export v1.2 bundle."""
    t_start = time.perf_counter()
    dataset_csv = Path(dataset_csv)
    crops_cfg_path = Path(crops_cfg_path)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    df = pd.read_csv(dataset_csv)
    crops_cfg: list[dict[str, Any]] = json.loads(
        crops_cfg_path.read_text(encoding="utf-8")
    )
    crop_ids = [str(c["crop_id"]) for c in crops_cfg]
    cg_ids = [str(c["crop_id"]) for c in crops_cfg if c.get("label_strategy") == "cropgrids"]
    gbif_ids = [str(c["crop_id"]) for c in crops_cfg if c.get("label_strategy") == "gbif"]

    if "split" not in df.columns:
        raise ValueError("Dataset CSV must contain an existing 'split' column")

    train_df = df.loc[df["split"] == "train"].reset_index(drop=True)
    val_df = df.loc[df["split"] == "val"].reset_index(drop=True)
    test_df = df.loc[df["split"] == "test"].reset_index(drop=True)
    if train_df.empty or val_df.empty or test_df.empty:
        raise ValueError(
            f"Expected non-empty train/val/test splits; got "
            f"train={len(train_df)}, val={len(val_df)}, test={len(test_df)}"
        )

    vn_mask_test = (
        test_df["in_vietnam"].astype(bool).to_numpy()
        if "in_vietnam" in test_df.columns
        else np.ones(len(test_df), dtype=bool)
    )
    vn_test_df = test_df.loc[vn_mask_test].reset_index(drop=True)

    # Train-only median imputation (zero leakage!)
    train_medians = _compute_train_medians(train_df, ENV_FEATURE_COLS)
    X_train = _impute_features(train_df, ENV_FEATURE_COLS, train_medians)
    X_val = _impute_features(val_df, ENV_FEATURE_COLS, train_medians)
    X_test = _impute_features(test_df, ENV_FEATURE_COLS, train_medians)

    # Train-only StandardScaler for Logistic Regression & MLP
    scaler = StandardScaler()
    X_train_sc = scaler.fit_transform(X_train).astype(np.float32)
    X_val_sc = scaler.transform(X_val).astype(np.float32)
    X_test_sc = scaler.transform(X_test).astype(np.float32)

    logistic_models: dict[str, Any] = {}
    mlp_models: dict[str, Any] = {}
    xgb_boosters: dict[str, xgb.Booster | None] = {}

    train_probs_xgb: dict[str, np.ndarray] = {}
    val_probs: dict[str, dict[str, np.ndarray]] = {
        "logistic_baseline": {},
        "mlp_compact": {},
        "xgboost_compact": {},
    }
    test_probs: dict[str, dict[str, np.ndarray]] = {
        "logistic_baseline": {},
        "mlp_compact": {},
        "xgboost_compact": {},
    }
    vn_test_probs: dict[str, dict[str, np.ndarray]] = {
        "logistic_baseline": {},
        "mlp_compact": {},
        "xgboost_compact": {},
    }
    thresholds: dict[str, dict[str, float]] = {
        "logistic_baseline": {},
        "mlp_compact": {},
        "xgboost_compact": {},
    }

    train_pos_map: dict[str, int] = {}
    val_pos_map: dict[str, int] = {}
    fallback_probs: dict[str, float] = {}
    best_iterations: dict[str, int | None] = {}
    learning_curves: dict[str, dict[str, Any]] = {}
    feature_importances: dict[str, dict[str, float]] = {}

    print(
        f"[train] v1.2 Rows: train={len(train_df):,}, val={len(val_df):,}, "
        f"test={len(test_df):,} (vn_test={len(vn_test_df):,}) | crops={len(crop_ids)}",
        flush=True,
    )

    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", category=ConvergenceWarning)
        for idx, entry in enumerate(crops_cfg, start=1):
            cid = str(entry["crop_id"])
            strategy = str(entry.get("label_strategy", "cropgrids"))
            y_tr_all = train_df[cid].to_numpy(dtype=np.int8)
            y_va_all = val_df[cid].to_numpy(dtype=np.int8)

            mask_tr = y_tr_all != -1
            mask_va = y_va_all != -1

            y_tr = y_tr_all[mask_tr]
            y_va = y_va_all[mask_va]

            pos_tr = int(np.sum(y_tr == 1))
            neg_tr = int(np.sum(y_tr == 0))
            pos_va = int(np.sum(y_va == 1))
            train_pos_map[cid] = pos_tr
            val_pos_map[cid] = pos_va

            prior = float(pos_tr / len(y_tr)) if len(y_tr) > 0 else 0.0
            fallback_probs[cid] = prior

            if pos_tr < MIN_TRAIN_POS or neg_tr < MIN_TRAIN_POS:
                print(
                    f"  [{idx:02d}/{len(crop_ids):02d}] {cid:<16} SKIP fit "
                    f"(train_pos={pos_tr}, train_neg={neg_tr}, prior={prior:.4f})",
                    flush=True,
                )
                logistic_models[cid] = None
                mlp_models[cid] = None
                xgb_boosters[cid] = None
                best_iterations[cid] = None
                train_probs_xgb[cid] = np.full(len(train_df), prior, dtype=np.float32)
                for m in ("logistic_baseline", "mlp_compact", "xgboost_compact"):
                    val_probs[m][cid] = np.full(len(val_df), prior, dtype=np.float32)
                    test_probs[m][cid] = np.full(len(test_df), prior, dtype=np.float32)
                    vn_test_probs[m][cid] = np.full(len(vn_test_df), prior, dtype=np.float32)
                    thresholds[m][cid] = 0.5
                continue

            X_tr_c = X_train[mask_tr]
            X_va_c = X_val[mask_va]
            X_tr_sc_c = X_train_sc[mask_tr]

            # 1. Logistic Regression baseline
            lr = LogisticRegression(
                C=1.0,
                max_iter=300,
                class_weight="balanced",
                random_state=seed,
            )
            lr.fit(X_tr_sc_c, y_tr)
            logistic_models[cid] = lr
            p_va_lr = _safe_predict_sklearn(lr, X_val_sc)
            p_te_lr = _safe_predict_sklearn(lr, X_test_sc)
            val_probs["logistic_baseline"][cid] = p_va_lr
            test_probs["logistic_baseline"][cid] = p_te_lr
            vn_test_probs["logistic_baseline"][cid] = p_te_lr[vn_mask_test]
            thresholds["logistic_baseline"][cid] = _tune_f1_threshold(y_va, p_va_lr[mask_va])

            # 2. Compact MLP (standard calibrated log-loss)
            use_es = (len(y_tr) >= 50) and (pos_tr >= 12) and (neg_tr >= 12)
            mlp = MLPClassifier(
                hidden_layer_sizes=(48, 24),
                max_iter=80,
                early_stopping=use_es,
                random_state=seed,
            )
            mlp.fit(X_tr_sc_c, y_tr)
            mlp_models[cid] = mlp
            p_va_mlp = _safe_predict_sklearn(mlp, X_val_sc)
            p_te_mlp = _safe_predict_sklearn(mlp, X_test_sc)
            val_probs["mlp_compact"][cid] = p_va_mlp
            test_probs["mlp_compact"][cid] = p_te_mlp
            vn_test_probs["mlp_compact"][cid] = p_te_mlp[vn_mask_test]
            thresholds["mlp_compact"][cid] = _tune_f1_threshold(y_va, p_va_mlp[mask_va])

            # 3. Compact XGBoost v1.1 with Early Stopping & adaptive regularization
            booster, best_iter, tr_curve, va_curve, gain_dict = _fit_xgb_crop(
                X_tr_c, y_tr, X_va_c, y_va, seed=seed
            )
            xgb_boosters[cid] = booster
            best_iterations[cid] = best_iter
            feature_importances[cid] = gain_dict
            learning_curves[cid] = {
                "name_vi": str(entry.get("name_vi", cid)),
                "label_strategy": strategy,
                "best_iteration": best_iter,
                "train_logloss": tr_curve,
                "val_logloss": va_curve,
            }

            p_tr_xgb = np.clip(
                np.asarray(booster.inplace_predict(X_train), dtype=np.float32).ravel(), 0.0, 1.0
            )
            p_va_xgb = np.clip(
                np.asarray(booster.inplace_predict(X_val), dtype=np.float32).ravel(), 0.0, 1.0
            )
            p_te_xgb = np.clip(
                np.asarray(booster.inplace_predict(X_test), dtype=np.float32).ravel(), 0.0, 1.0
            )
            train_probs_xgb[cid] = p_tr_xgb
            val_probs["xgboost_compact"][cid] = p_va_xgb
            test_probs["xgboost_compact"][cid] = p_te_xgb
            vn_test_probs["xgboost_compact"][cid] = p_te_xgb[vn_mask_test]
            thresholds["xgboost_compact"][cid] = _tune_f1_threshold(y_va, p_va_xgb[mask_va])

            if idx % 10 == 0 or idx == len(crop_ids):
                print(
                    f"  [{idx:02d}/{len(crop_ids):02d}] trained up to {cid:<16} "
                    f"(train_pos={pos_tr:,}, best_iter={best_iter})",
                    flush=True,
                )

    # Tune 3-tier Group Suitability Thresholds strictly via 5-Fold Spatial OOF on dev_df (train + val)
    # NEVER touching held-out 20% test_df!
    dev_df = df.loc[df["split"].isin(["train", "val"])].reset_index(drop=True)
    group_suitability_thresholds, oof_threshold_audit = (
        _tune_group_suitability_thresholds_oof(
            dev_df=dev_df,
            crop_ids=crop_ids,
            feature_cols=ENV_FEATURE_COLS,
            seed=seed,
            n_folds=5,
        )
    )

    # Save XGBoost zero-pickle UBJ ZIP bundle & MLP joblib backup
    xgb_zip_path = out_dir / XGB_BUNDLE_FILENAME
    with zipfile.ZipFile(
        xgb_zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6
    ) as zf:
        for cid in crop_ids:
            booster = xgb_boosters[cid]
            if booster is not None:
                booster.set_param({"nthread": 1})
                raw_ubj = bytes(booster.save_raw(raw_format="ubj"))
                zf.writestr(f"{cid}.ubj", raw_ubj)

    mlp_joblib_path = out_dir / MLP_BACKUP_FILENAME
    joblib.dump({"scaler": scaler, "models": mlp_models}, mlp_joblib_path, compress=3)

    # Write preliminary metadata with train_prior & 3-tier group thresholds so CropSDMModel.from_dir() works faithfully
    crops_meta: list[dict[str, Any]] = []
    for entry in crops_cfg:
        cid = str(entry["crop_id"])
        strategy = str(entry.get("label_strategy", "cropgrids"))
        prior_r = round(float(fallback_probs[cid]), 6)
        tier = get_crop_risk_tier(cid)
        crops_meta.append(
            {
                "crop_id": cid,
                "name_vi": str(entry.get("name_vi", cid)),
                "group": str(entry.get("group", "unknown")),
                "scientific_name": str(entry.get("scientific_name", "")),
                "label_strategy": strategy,
                "label_source": strategy,
                "risk_tier": tier,
                "suitability_threshold": group_suitability_thresholds[tier],
                "train_prior": prior_r,
                "fallback_prob": prior_r,
                "best_iteration": best_iterations[cid],
            }
        )

    metadata: dict[str, Any] = {
        "model_version": MODEL_VERSION,
        "pipeline_version": PIPELINE_VERSION,
        "synthetic_fao_rows": 0,
        "zero_synthetic_fao_confirmed": True,
        "zero_pickle_xgb_bundle": True,
        "fold_isolated_prior_verified": True,
        "feature_cols": list(ENV_FEATURE_COLS),
        "train_medians": {k: round(float(v), 6) for k, v in train_medians.items()},
        "crops": crops_meta,
        "thresholds": thresholds["xgboost_compact"],
        "mlp_thresholds": thresholds["mlp_compact"],
        "group_suitability_thresholds": group_suitability_thresholds,
        "risk_tier_beta": dict(RISK_TIER_BETA),
        "oof_threshold_audit": oof_threshold_audit,
        "dataset_stats": {
            "total_rows": int(len(df)),
            "in_sea_rows": int(df["in_sea"].astype(bool).sum()) if "in_sea" in df.columns else int(len(df)),
            "vietnam_rows": int(df["in_vietnam"].astype(bool).sum()) if "in_vietnam" in df.columns else 0,
            "n_crops": len(crop_ids),
            "n_features": len(ENV_FEATURE_COLS),
            "split_counts": {
                "train": int(len(train_df)),
                "val": int(len(val_df)),
                "test": int(len(test_df)),
                "vn_test": int(len(vn_test_df)),
            },
        },
        "benchmark_summary": [],
        "citations": DATA_SOURCES_METADATA,
    }
    meta_path = out_dir / METADATA_FILENAME
    meta_path.write_text(json.dumps(metadata, indent=2, ensure_ascii=False), encoding="utf-8")

    # Fair apples-to-apples timing of all 3 models via the exact same DataFrame predict_proba path
    sample_one_df = test_df[ENV_FEATURE_COLS].iloc[[0]].copy()
    n_bench_iters = 50

    with tempfile.TemporaryDirectory() as tmp_d:
        lr_tmp = Path(tmp_d) / "lr_tmp.joblib"
        joblib.dump({"scaler": scaler, "models": logistic_models}, lr_tmp, compress=3)
        lr_size_mb = lr_tmp.stat().st_size / (1024.0 * 1024.0)
        t0 = time.perf_counter()
        lr_loaded = joblib.load(lr_tmp)
        lr_wrapper = CropSDMModel(
            backend="mlp",
            feature_cols=ENV_FEATURE_COLS,
            train_medians=train_medians,
            crops=crops_meta,
            thresholds=thresholds["logistic_baseline"],
            model_version=MODEL_VERSION,
            models=dict(lr_loaded["models"]),
            scaler=lr_loaded["scaler"],
        )
        lr_load_ms = (time.perf_counter() - t0) * 1000.0
        _ = lr_wrapper.predict_proba(sample_one_df)
        t0 = time.perf_counter()
        for _ in range(n_bench_iters):
            _ = lr_wrapper.predict_proba(sample_one_df)
        lr_inf_ms = ((time.perf_counter() - t0) * 1000.0) / n_bench_iters

    mlp_size_mb = mlp_joblib_path.stat().st_size / (1024.0 * 1024.0)
    t0 = time.perf_counter()
    mlp_wrapper = CropSDMModel.from_dir(out_dir, backend="mlp")
    mlp_load_ms = (time.perf_counter() - t0) * 1000.0
    _ = mlp_wrapper.predict_proba(sample_one_df)
    t0 = time.perf_counter()
    for _ in range(n_bench_iters):
        _ = mlp_wrapper.predict_proba(sample_one_df)
    mlp_inf_ms = ((time.perf_counter() - t0) * 1000.0) / n_bench_iters

    xgb_size_mb = xgb_zip_path.stat().st_size / (1024.0 * 1024.0)
    t0 = time.perf_counter()
    xgb_wrapper = CropSDMModel.from_dir(out_dir, backend="xgboost")
    xgb_load_ms = (time.perf_counter() - t0) * 1000.0
    _ = xgb_wrapper.predict_proba(sample_one_df)
    t0 = time.perf_counter()
    for _ in range(n_bench_iters):
        _ = xgb_wrapper.predict_proba(sample_one_df)
    xgb_inf_ms = ((time.perf_counter() - t0) * 1000.0) / n_bench_iters

    perf_stats = {
        "logistic_baseline": (lr_size_mb, lr_load_ms, lr_inf_ms),
        "mlp_compact": (mlp_size_mb, mlp_load_ms, mlp_inf_ms),
        "xgboost_compact": (xgb_size_mb, xgb_load_ms, xgb_inf_ms),
    }

    # Evaluate all 3 models on Spatial-Block Test & Vietnam-only Test
    # For xgboost_compact (v1.2), evaluate using 3-tier OOF group suitability thresholds + train_prior!
    benchmark_rows: list[dict[str, Any]] = []
    reliability_by_model: dict[str, tuple[float | None, list[dict[str, float]]]] = {}
    xgb_per_crop_test: dict[str, dict[str, float | None]] = {}
    xgb_test_raw_p_summary: dict[str, float | None] = {}
    xgb_vn_raw_p_summary: dict[str, float | None] = {}
    xgb_test_group_summary: dict[str, float | None] = {}
    xgb_vn_group_summary: dict[str, float | None] = {}
    xgb_per_crop_test_raw_p: dict[str, dict[str, float | None]] = {}

    for m_name in ("logistic_baseline", "mlp_compact", "xgboost_compact"):
        use_v12_group = m_name == "xgboost_compact"
        test_summary, per_crop_eval, bins_info = _evaluate_split(
            y_split_df=test_df,
            probs_map=test_probs[m_name],
            thresholds=thresholds[m_name],
            crop_ids=crop_ids,
            train_pos_map=train_pos_map,
            split_name="test",
            verbose_skip=use_v12_group,
            priors_map=fallback_probs if use_v12_group else None,
            group_suitability_thresholds=(
                group_suitability_thresholds if use_v12_group else None
            ),
        )
        vn_summary, _, _ = _evaluate_split(
            y_split_df=vn_test_df,
            probs_map=vn_test_probs[m_name],
            thresholds=thresholds[m_name],
            crop_ids=crop_ids,
            train_pos_map=train_pos_map,
            split_name="vn_test",
            priors_map=fallback_probs if use_v12_group else None,
            group_suitability_thresholds=(
                group_suitability_thresholds if use_v12_group else None
            ),
        )
        reliability_by_model[m_name] = (test_summary["ece_10bin"], bins_info)
        if m_name == "xgboost_compact":
            xgb_per_crop_test = per_crop_eval
            xgb_test_group_summary = test_summary
            xgb_vn_group_summary = vn_summary
            xgb_test_raw_p_summary, xgb_per_crop_test_raw_p, _ = _evaluate_split(
                y_split_df=test_df,
                probs_map=test_probs[m_name],
                thresholds=thresholds[m_name],
                crop_ids=crop_ids,
                train_pos_map=train_pos_map,
                split_name="test_raw_p",
            )
            xgb_vn_raw_p_summary, _, _ = _evaluate_split(
                y_split_df=vn_test_df,
                probs_map=vn_test_probs[m_name],
                thresholds=thresholds[m_name],
                crop_ids=crop_ids,
                train_pos_map=train_pos_map,
                split_name="vn_test_raw_p",
            )

        size_mb, load_ms, inf_ms = perf_stats[m_name]
        benchmark_rows.append(
            {
                "model": m_name,
                "test_macro_roc_auc": _round_opt(test_summary["macro_roc_auc"], 4),
                "test_macro_pr_auc": _round_opt(test_summary["macro_pr_auc"], 4),
                "test_macro_f1": _round_opt(test_summary["macro_f1"], 4),
                "test_macro_precision": _round_opt(test_summary["macro_precision"], 4),
                "test_macro_recall": _round_opt(test_summary["macro_recall"], 4),
                "test_mean_brier": _round_opt(test_summary["mean_brier"], 4),
                "test_ece_10bin": _round_opt(test_summary["ece_10bin"], 4),
                "vn_test_macro_roc_auc": _round_opt(vn_summary["macro_roc_auc"], 4),
                "vn_test_macro_pr_auc": _round_opt(vn_summary["macro_pr_auc"], 4),
                "vn_test_macro_f1": _round_opt(vn_summary["macro_f1"], 4),
                "vn_test_mean_brier": _round_opt(vn_summary["mean_brier"], 4),
                "vn_test_ece_10bin": _round_opt(vn_summary["ece_10bin"], 4),
                "artifact_size_mb": round(float(size_mb), 4),
                "load_time_ms": round(float(load_ms), 2),
                "inference_ms_per_req": round(float(inf_ms), 3),
            }
        )

    benchmark_df = pd.DataFrame(benchmark_rows)
    benchmark_df.to_csv(out_dir / "benchmark_models.csv", index=False, encoding="utf-8")

    # Side-by-side comparison on untouched held-out 20% test split (using train_prior from 70% train ONLY!)
    comparison_rows: list[dict[str, Any]] = [
        {
            "strategy": "per_crop_raw_p_val10",
            "macro_roc_auc": _round_opt(xgb_test_raw_p_summary["macro_roc_auc"], 4),
            "macro_pr_auc": _round_opt(xgb_test_raw_p_summary["macro_pr_auc"], 4),
            "macro_f1": _round_opt(xgb_test_raw_p_summary["macro_f1"], 4),
            "macro_precision": _round_opt(xgb_test_raw_p_summary["macro_precision"], 4),
            "macro_recall": _round_opt(xgb_test_raw_p_summary["macro_recall"], 4),
            "f_beta_weighted": _round_opt(xgb_test_raw_p_summary["macro_fbeta_weighted"], 4),
            "crops_f1_lt_015": int(xgb_test_raw_p_summary["crops_f1_lt_015"] or 0),
            "mean_brier": _round_opt(xgb_test_raw_p_summary["mean_brier"], 4),
            "n_evaluated_crops": int(xgb_test_raw_p_summary["n_evaluated_crops"] or 0),
            "vn_test_macro_f1": _round_opt(xgb_vn_raw_p_summary["macro_f1"], 4),
            "vn_test_macro_precision": _round_opt(xgb_vn_raw_p_summary["macro_precision"], 4),
            "vn_test_macro_recall": _round_opt(xgb_vn_raw_p_summary["macro_recall"], 4),
            "vn_test_f_beta_weighted": _round_opt(xgb_vn_raw_p_summary["macro_fbeta_weighted"], 4),
            "vn_test_crops_f1_lt_015": int(xgb_vn_raw_p_summary["crops_f1_lt_015"] or 0),
        },
        {
            "strategy": "group_suitability_oof_3tier",
            "macro_roc_auc": _round_opt(xgb_test_group_summary["macro_roc_auc"], 4),
            "macro_pr_auc": _round_opt(xgb_test_group_summary["macro_pr_auc"], 4),
            "macro_f1": _round_opt(xgb_test_group_summary["macro_f1"], 4),
            "macro_precision": _round_opt(xgb_test_group_summary["macro_precision"], 4),
            "macro_recall": _round_opt(xgb_test_group_summary["macro_recall"], 4),
            "f_beta_weighted": _round_opt(xgb_test_group_summary["macro_fbeta_weighted"], 4),
            "crops_f1_lt_015": int(xgb_test_group_summary["crops_f1_lt_015"] or 0),
            "mean_brier": _round_opt(xgb_test_group_summary["mean_brier"], 4),
            "n_evaluated_crops": int(xgb_test_group_summary["n_evaluated_crops"] or 0),
            "vn_test_macro_f1": _round_opt(xgb_vn_group_summary["macro_f1"], 4),
            "vn_test_macro_precision": _round_opt(xgb_vn_group_summary["macro_precision"], 4),
            "vn_test_macro_recall": _round_opt(xgb_vn_group_summary["macro_recall"], 4),
            "vn_test_f_beta_weighted": _round_opt(xgb_vn_group_summary["macro_fbeta_weighted"], 4),
            "vn_test_crops_f1_lt_015": int(xgb_vn_group_summary["crops_f1_lt_015"] or 0),
        },
    ]
    comparison_df = pd.DataFrame(comparison_rows)
    comparison_df.to_csv(
        out_dir / "threshold_strategy_comparison.csv", index=False, encoding="utf-8"
    )

    # Exact Train / Val / Test / VN-Test metrics for XGBoost Compact v1.2 (using 3-tier group suitability thresholds)
    xgb_thr = thresholds["xgboost_compact"]
    _, xgb_per_crop_train, _ = _evaluate_split(
        train_df,
        train_probs_xgb,
        xgb_thr,
        crop_ids,
        train_pos_map,
        "train",
        priors_map=fallback_probs,
        group_suitability_thresholds=group_suitability_thresholds,
    )
    _, xgb_per_crop_val, _ = _evaluate_split(
        val_df,
        val_probs["xgboost_compact"],
        xgb_thr,
        crop_ids,
        train_pos_map,
        "val",
        priors_map=fallback_probs,
        group_suitability_thresholds=group_suitability_thresholds,
    )

    tvt_rows: list[dict[str, Any]] = []
    split_specs = [
        ("train", train_df, train_probs_xgb),
        ("val", val_df, val_probs["xgboost_compact"]),
        ("test", test_df, test_probs["xgboost_compact"]),
        ("vn_test", vn_test_df, vn_test_probs["xgboost_compact"]),
    ]
    group_specs = [
        ("all", crop_ids),
        ("cropgrids", cg_ids),
        ("gbif", gbif_ids),
    ]
    for g_name, g_cids in group_specs:
        if not g_cids:
            continue
        for s_name, s_df, s_probs in split_specs:
            s_sum, _, _ = _evaluate_split(
                s_df,
                s_probs,
                xgb_thr,
                g_cids,
                train_pos_map,
                f"{g_name}_{s_name}",
                priors_map=fallback_probs,
                group_suitability_thresholds=group_suitability_thresholds,
            )
            tvt_rows.append(
                {
                    "group": g_name,
                    "n_crops_group": len(g_cids),
                    "n_crops_evaluated": int(s_sum.get("n_evaluated_crops") or 0),
                    "split": s_name,
                    "macro_roc_auc": _round_opt(s_sum["macro_roc_auc"], 4),
                    "macro_pr_auc": _round_opt(s_sum["macro_pr_auc"], 4),
                    "macro_f1": _round_opt(s_sum["macro_f1"], 4),
                    "macro_precision": _round_opt(s_sum["macro_precision"], 4),
                    "macro_recall": _round_opt(s_sum["macro_recall"], 4),
                    "mean_brier": _round_opt(s_sum["mean_brier"], 4),
                    "ece_10bin": _round_opt(s_sum["ece_10bin"], 4),
                }
            )
    tvt_df = pd.DataFrame(tvt_rows)
    tvt_df.to_csv(out_dir / "train_val_test_summary.csv", index=False, encoding="utf-8")

    # Export per_crop_metrics.csv for XGBoost compact v1.2
    per_crop_rows: list[dict[str, Any]] = []
    for entry in crops_cfg:
        cid = str(entry["crop_id"])
        tier = get_crop_risk_tier(cid)
        ev_tr = xgb_per_crop_train[cid]
        ev_va = xgb_per_crop_val[cid]
        ev_te = xgb_per_crop_test[cid]
        ev_te_raw = xgb_per_crop_test_raw_p[cid]
        bi = best_iterations[cid]
        lc = learning_curves.get(cid)
        tr_ll = lc["train_logloss"][bi] if (lc and bi is not None and bi < len(lc["train_logloss"])) else None
        va_ll = lc["val_logloss"][bi] if (lc and bi is not None and bi < len(lc["val_logloss"])) else None
        per_crop_rows.append(
            {
                "crop_id": cid,
                "name_vi": str(entry.get("name_vi", cid)),
                "group": str(entry.get("group", "unknown")),
                "label_strategy": str(entry.get("label_strategy", "cropgrids")),
                "risk_tier": tier,
                "suitability_threshold": round(float(group_suitability_thresholds[tier]), 4),
                "train_prior": round(float(fallback_probs[cid]), 6),
                "train_pos": int(train_pos_map[cid]),
                "val_pos": int(val_pos_map[cid]),
                "test_pos": int(ev_te["pos"]) if ev_te["pos"] is not None else 0,
                "best_iteration": bi,
                "val_threshold": round(float(xgb_thr[cid]), 4),
                "train_auc": _round_opt(ev_tr["auc"], 4),
                "val_auc": _round_opt(ev_va["auc"], 4),
                "test_auc": _round_opt(ev_te["auc"], 4),
                "test_pr_auc": _round_opt(ev_te["pr_auc"], 4),
                "test_f1": _round_opt(ev_te["f1"], 4),
                "test_precision": _round_opt(ev_te["precision"], 4),
                "test_recall": _round_opt(ev_te["recall"], 4),
                "test_fbeta": _round_opt(ev_te["fbeta"], 4),
                "test_f1_raw_p": _round_opt(ev_te_raw["f1"], 4),
                "test_brier": _round_opt(ev_te["brier"], 4),
                "train_logloss_at_best": _round_opt(tr_ll, 4),
                "val_logloss_at_best": _round_opt(va_ll, 4),
            }
        )
    per_crop_df = pd.DataFrame(per_crop_rows)
    per_crop_df.to_csv(out_dir / "per_crop_metrics.csv", index=False, encoding="utf-8")

    # Run 5-Fold Spatial Block Cross-Validation for XGBoost Compact
    cv5_df, cv5_summary = _run_spatial_5fold_cv(
        df=df,
        crops_cfg=crops_cfg,
        crop_ids=crop_ids,
        seed=seed,
        n_folds=5,
    )
    cv5_df.to_csv(out_dir / "spatial_5fold_cv.csv", index=False, encoding="utf-8")

    # Export Vietnam 8-region validation CSV (using Relative Suitability ranking)
    vn_val_df = _build_vietnam_regional_validation(
        model=xgb_wrapper,
        df_all=df,
        worldclim_dir=worldclim_dir,
        soilgrids_dir=soilgrids_dir,
    )
    vn_val_df.to_csv(
        out_dir / "vietnam_regional_validation.csv", index=False, encoding="utf-8"
    )

    # Export ALL 7 high-DPI PNG charts
    _export_charts(
        charts_dir=out_dir / "charts",
        df_all=df,
        benchmark_df=benchmark_df,
        per_crop_df=per_crop_df,
        reliability_by_model=reliability_by_model,
        vn_val_df=vn_val_df,
        learning_curves=learning_curves,
        tvt_df=tvt_df,
        cv5_df=cv5_df,
        cv5_summary=cv5_summary,
        feature_importances=feature_importances,
    )

    fitted_iters = [v for v in best_iterations.values() if v is not None]
    cg_iters = [best_iterations[c] for c in cg_ids if best_iterations.get(c) is not None]
    gb_iters = [best_iterations[c] for c in gbif_ids if best_iterations.get(c) is not None]

    metadata["benchmark_summary"] = benchmark_rows
    metadata["threshold_strategy_comparison"] = comparison_rows
    metadata["train_val_test_summary"] = tvt_rows
    metadata["spatial_5fold_cv"] = cv5_summary
    metadata["early_stopping_summary"] = {
        "n_fitted_crops": len(fitted_iters),
        "avg_best_iteration_all": round(float(np.mean(fitted_iters)), 2) if fitted_iters else None,
        "avg_best_iteration_cropgrids": round(float(np.mean(cg_iters)), 2) if cg_iters else None,
        "avg_best_iteration_gbif": round(float(np.mean(gb_iters)), 2) if gb_iters else None,
    }
    metadata["elapsed_seconds"] = round(time.perf_counter() - t_start, 2)
    meta_path.write_text(json.dumps(metadata, indent=2, ensure_ascii=False), encoding="utf-8")

    print("\n" + "=" * 78)
    print(f"Crop SDM v1.2 Training, OOF 3-Tier Thresholds, 5-Fold CV & 7 Charts Complete ({metadata['elapsed_seconds']:.1f}s)")
    print("=" * 78)
    print(benchmark_df.to_string(index=False))
    print("-" * 78)
    print("Threshold Strategy Comparison (Held-Out 20% Test, Train-Only Prior):")
    print(comparison_df.to_string(index=False))
    print("-" * 78)
    print("Group Suitability Thresholds (OOF 3-Tier):", group_suitability_thresholds)
    print("-" * 78)
    print("Train / Val / Test / VN-Test Summary (XGBoost Compact v1.2):")
    print(tvt_df.to_string(index=False))
    print("-" * 78)
    print(
        f"5-Fold Spatial CV (Fold-Isolated Prior): ROC-AUC={cv5_summary['cv5_macro_roc_auc_mean']} ± {cv5_summary['cv5_macro_roc_auc_std']} | "
        f"PR-AUC={cv5_summary['cv5_macro_pr_auc_mean']} ± {cv5_summary['cv5_macro_pr_auc_std']} | "
        f"F1={cv5_summary['cv5_macro_f1_mean']} ± {cv5_summary['cv5_macro_f1_std']} | "
        f"P={cv5_summary['cv5_macro_precision_mean']} ± {cv5_summary['cv5_macro_precision_std']} | "
        f"R={cv5_summary['cv5_macro_recall_mean']} ± {cv5_summary['cv5_macro_recall_std']} | "
        f"Brier={cv5_summary['cv5_mean_brier_mean']} ± {cv5_summary['cv5_mean_brier_std']}"
    )
    print("=" * 78 + "\n", flush=True)

    return metadata


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Train, benchmark, tune 3-tier OOF thresholds, run 5-fold Spatial CV, and export Crop SDM v1.2."
    )
    parser.add_argument(
        "--dataset",
        type=Path,
        default=_AI_PIPELINE_ROOT / "data" / "processed" / "crop_sdm_dataset.csv",
        help="Path to crop_sdm_dataset.csv",
    )
    parser.add_argument(
        "--crops-cfg",
        type=Path,
        default=_AI_PIPELINE_ROOT / "config" / "crops_vn_core.json",
        help="Path to crops_vn_core.json",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=_AI_PIPELINE_ROOT / "artifacts" / "crop_sdm",
        help="Output artifact directory",
    )
    parser.add_argument(
        "--worldclim-dir",
        type=Path,
        default=None,
        help="Optional clipped WorldClim GeoTIFF directory for Vietnam 8-region real raster sampling",
    )
    parser.add_argument(
        "--soilgrids-dir",
        type=Path,
        default=None,
        help="Optional SoilGrids GeoTIFF directory for Vietnam 8-region real raster sampling",
    )
    parser.add_argument("--seed", type=int, default=42)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    train_and_evaluate_crop_sdm(
        dataset_csv=args.dataset,
        crops_cfg_path=args.crops_cfg,
        out_dir=args.out_dir,
        worldclim_dir=args.worldclim_dir,
        soilgrids_dir=args.soilgrids_dir,
        seed=args.seed,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
