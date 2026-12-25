from __future__ import annotations

import argparse
import io
import json
import math
import sys
import time
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
import xgboost as xgb
from scipy.stats import spearmanr
from sklearn.ensemble import RandomForestClassifier, RandomForestRegressor
from sklearn.linear_model import LogisticRegression, Ridge
from sklearn.metrics import (
    accuracy_score,
    confusion_matrix,
    f1_score,
    log_loss,
    mean_absolute_error,
    precision_recall_fscore_support,
    r2_score,
    roc_auc_score,
    root_mean_squared_error,
)
from sklearn.model_selection import GroupKFold, StratifiedGroupKFold
from sklearn.neural_network import MLPClassifier
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.utils.class_weight import compute_sample_weight

_AI_PIPELINE_ROOT = Path(__file__).resolve().parents[2]
if str(_AI_PIPELINE_ROOT) not in sys.path:
    sys.path.insert(0, str(_AI_PIPELINE_ROOT))

from src.common.spatial_split import UNKNOWN_BLOCK_ID, assign_spatial_blocks
from src.soil_data.build_sensor_guard_dataset import BATCH_FEATURE_COLS
from src.soil_data.inference_soil_model import (
    FIELD_SOIL_FEATURES,
    METADATA_FILENAME,
    MODEL_VERSION,
    PEDOTRANSFER_FC_XGB_FILENAME,
    PEDOTRANSFER_FEATURES,
    PEDOTRANSFER_WP_XGB_FILENAME,
    SENSOR_GUARD_CLASSES,
    SENSOR_GUARD_XGB_FILENAME,
    SQI_FIELD_XGB_FILENAME,
    SoilModel,
)

CLASS_TO_IDX: dict[str, int] = {
    cls: idx for idx, cls in enumerate(SENSOR_GUARD_CLASSES)
}
NUM_SG_CLASSES = len(SENSOR_GUARD_CLASSES)


def _sanitize_json(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {str(k): _sanitize_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_sanitize_json(v) for v in obj]
    if isinstance(obj, (np.bool_, bool)):
        return bool(obj)
    if isinstance(obj, (np.integer, int)):
        return int(obj)
    if isinstance(obj, (np.floating, float)):
        fval = float(obj)
        return fval if math.isfinite(fval) else None
    return obj


def _compute_medians(df: pd.DataFrame, cols: list[str]) -> dict[str, float]:
    medians: dict[str, float] = {}
    for col in cols:
        if col in df.columns:
            vals = pd.to_numeric(df[col], errors="coerce").to_numpy(dtype=np.float64)
            finite = vals[np.isfinite(vals)]
            medians[col] = float(np.median(finite)) if finite.size > 0 else 0.0
        else:
            medians[col] = 0.0
    return medians


def _impute_matrix(
    df: pd.DataFrame,
    cols: list[str],
    medians: dict[str, float],
) -> np.ndarray:
    arr = np.empty((len(df), len(cols)), dtype=np.float32)
    for j, col in enumerate(cols):
        med = float(medians.get(col, 0.0))
        if not math.isfinite(med):
            med = 0.0
        if col in df.columns:
            vals = pd.to_numeric(df[col], errors="coerce").to_numpy(
                dtype=np.float32, copy=True
            )
            bad = ~np.isfinite(vals)
            if np.any(bad):
                vals[bad] = np.float32(med)
            arr[:, j] = vals
        else:
            arr[:, j] = np.float32(med)
    return arr


def _perturb_sensor_guard_features(
    df_or_X: pd.DataFrame,
    seed: int = 42,
    temp_sigma: float = 0.5,
) -> pd.DataFrame:
    """Apply deterministic un-clamped realistic sensor drift perturbation across all 4 channels.

    Rules (matching Plan 2 physical noise audit):
    - Saturated moisture [99.5, 100.5] -> perturbed strictly into [95.0, 99.95] (never clamped back to 100).
    - General in-range moisture [0, 99.5) -> ±2.5% uniform drift clipped to [0, 100].
    - Zero/near-zero EC [0, 0.5] -> [0.05, 3.0] uS/cm floor noise (never clamped back to 0).
    - Positive EC > 0.5 -> ±10% relative uniform drift (>= 0).
    - Temperature -> Gaussian N(0, temp_sigma) drift (default 0.5°C eval; 2.0°C train aug).
    - pH -> Gaussian N(0, 0.15) drift.
    - Derived features (ec_log, ec_per_moisture, moist_sat_margin) recomputed consistently.
    """
    out = df_or_X.copy()
    n = len(out)
    if n == 0:
        return out

    rng = np.random.default_rng(seed)

    moist = pd.to_numeric(out["moisture_med"], errors="coerce").to_numpy(
        dtype=np.float64, copy=True
    )
    temp = pd.to_numeric(out["temp_med"], errors="coerce").to_numpy(
        dtype=np.float64, copy=True
    )
    ec = pd.to_numeric(out["ec_med"], errors="coerce").to_numpy(
        dtype=np.float64, copy=True
    )
    ph = pd.to_numeric(out["ph_med"], errors="coerce").to_numpy(
        dtype=np.float64, copy=True
    )

    sat_mask = np.isfinite(moist) & (moist >= 99.5) & (moist <= 100.5)
    in_range_moist = np.isfinite(moist) & (moist >= 0.0) & (moist < 99.5)
    moist_pert = moist + rng.uniform(-2.5, 2.5, size=n)
    if np.any(in_range_moist):
        moist_pert[in_range_moist] = np.clip(moist_pert[in_range_moist], 0.0, 100.0)
    if np.any(sat_mask):
        moist_pert[sat_mask] = np.clip(
            moist[sat_mask] - rng.uniform(0.05, 5.0, size=int(np.sum(sat_mask))),
            95.0,
            99.95,
        )

    zero_ec_mask = np.isfinite(ec) & (ec >= 0.0) & (ec <= 0.5)
    pos_ec_mask = np.isfinite(ec) & (ec > 0.5)
    ec_pert = ec * (1.0 + rng.uniform(-0.10, 0.10, size=n))
    if np.any(pos_ec_mask):
        ec_pert[pos_ec_mask] = np.maximum(0.0, ec_pert[pos_ec_mask])
    if np.any(zero_ec_mask):
        ec_pert[zero_ec_mask] = rng.uniform(0.05, 3.0, size=int(np.sum(zero_ec_mask)))

    temp_pert = temp + rng.normal(0.0, float(temp_sigma), size=n)
    in_range_ph = np.isfinite(ph) & (ph >= 0.0) & (ph <= 14.0)
    ph_pert = ph + rng.normal(0.0, 0.15, size=n)
    if np.any(in_range_ph):
        ph_pert[in_range_ph] = np.clip(ph_pert[in_range_ph], 0.0, 14.0)

    out["moisture_med"] = moist_pert
    out["temp_med"] = temp_pert
    out["ec_med"] = ec_pert
    out["ph_med"] = ph_pert

    if "ec_log" in out.columns:
        out["ec_log"] = np.log1p(np.maximum(0.0, ec_pert))
    if "ec_per_moisture" in out.columns:
        out["ec_per_moisture"] = ec_pert / np.maximum(moist_pert, 1.0)
    if "moist_sat_margin" in out.columns:
        out["moist_sat_margin"] = 100.0 - moist_pert

    return out


def _safe_macro_roc_auc(
    y_true: np.ndarray,
    proba: np.ndarray,
    n_classes: int = NUM_SG_CLASSES,
) -> float:
    aucs: list[float] = []
    for cls_idx in range(n_classes):
        y_bin = (y_true == cls_idx).astype(np.int32)
        n_pos = int(np.sum(y_bin))
        if 0 < n_pos < len(y_bin):
            try:
                aucs.append(float(roc_auc_score(y_bin, proba[:, cls_idx])))
            except ValueError:
                continue
    return float(np.mean(aucs)) if aucs else float("nan")


def _normalize_proba(proba: np.ndarray, n_classes: int = NUM_SG_CLASSES) -> np.ndarray:
    arr = np.asarray(proba, dtype=np.float64)
    if arr.ndim == 1:
        arr = arr.reshape(-1, n_classes)
    arr = np.where(np.isfinite(arr), arr, 0.0)
    arr = np.clip(arr, 0.0, None)
    sums = arr.sum(axis=1, keepdims=True)
    uniform = np.full_like(arr, 1.0 / n_classes)
    return np.where(sums > 1e-12, arr / np.where(sums > 0.0, sums, 1.0), uniform)


def _expand_sklearn_proba(
    model: Any,
    X: np.ndarray,
    n_classes: int = NUM_SG_CLASSES,
) -> np.ndarray:
    raw = model.predict_proba(X)
    clf = model.steps[-1][1] if hasattr(model, "steps") else model
    classes = np.asarray(clf.classes_, dtype=np.int64)
    if len(classes) == n_classes and np.array_equal(classes, np.arange(n_classes)):
        return _normalize_proba(raw, n_classes)
    full = np.zeros((len(X), n_classes), dtype=np.float64)
    for col_idx, cls_val in enumerate(classes):
        if 0 <= int(cls_val) < n_classes:
            full[:, int(cls_val)] = raw[:, col_idx]
    return _normalize_proba(full, n_classes)


def _compute_clf_metrics(
    y_true: np.ndarray,
    proba: np.ndarray,
    n_classes: int = NUM_SG_CLASSES,
) -> dict[str, float]:
    p = _normalize_proba(proba, n_classes)
    y_pred = np.argmax(p, axis=1)
    present_labels = sorted(set(int(v) for v in y_true))
    macro_f1 = float(
        f1_score(
            y_true,
            y_pred,
            labels=present_labels,
            average="macro",
            zero_division=0,
        )
    )
    weighted_f1 = float(
        f1_score(
            y_true,
            y_pred,
            labels=present_labels,
            average="weighted",
            zero_division=0,
        )
    )
    acc = float(accuracy_score(y_true, y_pred))
    auc = _safe_macro_roc_auc(y_true, p, n_classes=n_classes)
    p_ll = np.clip(p, 1e-7, 1.0)
    p_ll = p_ll / p_ll.sum(axis=1, keepdims=True)
    ll = float(log_loss(y_true, p_ll, labels=list(range(n_classes))))
    return {
        "macro_f1": macro_f1,
        "weighted_f1": weighted_f1,
        "accuracy": acc,
        "macro_roc_auc": auc,
        "logloss": ll,
    }


def _estimate_sklearn_size_kb(model: Any) -> float:
    buf = io.BytesIO()
    joblib.dump(model, buf, compress=0)
    return float(len(buf.getvalue()) / 1024.0)


def _estimate_xgb_ubj_size_kb(booster: xgb.Booster) -> float:
    return float(len(booster.save_raw(raw_format="ubj")) / 1024.0)


def _benchmark_single_row_ms(
    predict_fn: Any,
    x_one: np.ndarray,
    n_warmup: int = 5,
    n_iters: int = 40,
) -> float:
    for _ in range(n_warmup):
        predict_fn(x_one)
    t0 = time.perf_counter()
    for _ in range(n_iters):
        predict_fn(x_one)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0 / float(n_iters)
    return float(elapsed_ms)


def _balanced_oversample(
    X: np.ndarray,
    y: np.ndarray,
    seed: int,
) -> tuple[np.ndarray, np.ndarray]:
    """Deterministically oversample minority classes strictly inside the training set."""
    rng = np.random.default_rng(seed)
    classes, counts = np.unique(y, return_counts=True)
    target = int(counts.max())
    idx_parts: list[np.ndarray] = []
    for cls, cnt in zip(classes, counts):
        cls_idx = np.flatnonzero(y == cls)
        if cnt < target:
            extra = rng.choice(cls_idx, size=target - int(cnt), replace=True)
            idx_parts.append(np.concatenate([cls_idx, extra]))
        else:
            idx_parts.append(cls_idx)
    all_idx = np.concatenate(idx_parts)
    rng.shuffle(all_idx)
    return X[all_idx], y[all_idx]


def _train_xgb_multiclass(
    X_train: np.ndarray,
    y_train: np.ndarray,
    w_train: np.ndarray,
    feature_names: list[str],
    seed: int,
    X_val: np.ndarray | None = None,
    y_val: np.ndarray | None = None,
    num_boost_round: int = 300,
    early_stopping_rounds: int | None = 25,
) -> xgb.Booster:
    dtrain = xgb.DMatrix(
        X_train,
        label=y_train,
        weight=w_train,
        feature_names=feature_names,
    )
    params: dict[str, Any] = {
        "objective": "multi:softprob",
        "num_class": NUM_SG_CLASSES,
        "max_depth": 5,
        "eta": 0.08,
        "subsample": 0.85,
        "colsample_bytree": 0.85,
        "min_child_weight": 2.0,
        "reg_lambda": 2.0,
        "eval_metric": "mlogloss",
        "nthread": 1,
        "seed": int(seed),
    }

    if (
        X_val is not None
        and y_val is not None
        and len(y_val) > 0
        and early_stopping_rounds is not None
    ):
        dval = xgb.DMatrix(X_val, label=y_val, feature_names=feature_names)
        booster = xgb.train(
            params=params,
            dtrain=dtrain,
            num_boost_round=num_boost_round,
            evals=[(dval, "val")],
            early_stopping_rounds=early_stopping_rounds,
            verbose_eval=False,
        )
        best_iter = getattr(booster, "best_iteration", None)
        if best_iter is not None and int(best_iter) >= 0:
            booster = booster[: int(best_iter) + 1]
    else:
        booster = xgb.train(
            params=params,
            dtrain=dtrain,
            num_boost_round=num_boost_round,
            verbose_eval=False,
        )
    booster.set_param({"nthread": 1})
    return booster


def _xgb_predict_proba(booster: xgb.Booster, X: np.ndarray) -> np.ndarray:
    raw = np.asarray(booster.inplace_predict(X), dtype=np.float64)
    return _normalize_proba(raw, NUM_SG_CLASSES)


def _train_xgb_regressor(
    X_train: np.ndarray,
    y_train: np.ndarray,
    feature_names: list[str],
    seed: int,
    X_val: np.ndarray | None = None,
    y_val: np.ndarray | None = None,
    num_boost_round: int = 400,
    early_stopping_rounds: int | None = 25,
) -> xgb.Booster:
    dtrain = xgb.DMatrix(X_train, label=y_train, feature_names=feature_names)
    params: dict[str, Any] = {
        "objective": "reg:squarederror",
        "max_depth": 5,
        "eta": 0.05,
        "subsample": 0.85,
        "colsample_bytree": 0.85,
        "min_child_weight": 5.0,
        "reg_lambda": 2.0,
        "eval_metric": "rmse",
        "nthread": 1,
        "seed": int(seed),
    }

    if (
        X_val is not None
        and y_val is not None
        and len(y_val) >= 3
        and early_stopping_rounds is not None
    ):
        dval = xgb.DMatrix(X_val, label=y_val, feature_names=feature_names)
        booster = xgb.train(
            params=params,
            dtrain=dtrain,
            num_boost_round=num_boost_round,
            evals=[(dval, "val")],
            early_stopping_rounds=early_stopping_rounds,
            verbose_eval=False,
        )
        best_iter = getattr(booster, "best_iteration", None)
        if best_iter is not None and int(best_iter) >= 0:
            booster = booster[: int(best_iter) + 1]
    else:
        rounds = min(num_boost_round, 120)
        booster = xgb.train(
            params=params,
            dtrain=dtrain,
            num_boost_round=rounds,
            verbose_eval=False,
        )
    booster.set_param({"nthread": 1})
    return booster


def _safe_reg_metrics(y_true: np.ndarray, y_pred: np.ndarray) -> dict[str, float]:
    yt = np.asarray(y_true, dtype=np.float64)
    yp = np.asarray(y_pred, dtype=np.float64)
    if yt.size == 0:
        return {
            "r2": float("nan"),
            "mae": float("nan"),
            "rmse": float("nan"),
            "spearman": float("nan"),
        }
    mae = float(mean_absolute_error(yt, yp))
    rmse = float(root_mean_squared_error(yt, yp))
    r2 = (
        float(r2_score(yt, yp))
        if (yt.size >= 2 and float(np.std(yt)) > 1e-12)
        else float("nan")
    )
    if (
        yt.size >= 2
        and float(np.std(yt)) > 1e-12
        and float(np.std(yp)) > 1e-12
    ):
        rho = float(spearmanr(yt, yp).statistic)
    else:
        rho = float("nan")
    return {"r2": r2, "mae": mae, "rmse": rmse, "spearman": rho}


def _resolve_soil_spatial_blocks(df: pd.DataFrame, block_deg: float = 2.0) -> np.ndarray:
    if "lon" in df.columns and "lat" in df.columns:
        lons = pd.to_numeric(df["lon"], errors="coerce").to_numpy(dtype=np.float64)
        lats = pd.to_numeric(df["lat"], errors="coerce").to_numpy(dtype=np.float64)
        blocks = assign_spatial_blocks(lons, lats, block_deg=block_deg)
    else:
        blocks = np.full(len(df), UNKNOWN_BLOCK_ID, dtype=object)

    unknown = np.flatnonzero(blocks == UNKNOWN_BLOCK_ID)
    if unknown.size > 0:
        if "group_id" in df.columns:
            gids = df["group_id"].to_numpy()
            for pos in unknown:
                val = gids[pos]
                blocks[pos] = f"G_{val}" if pd.notna(val) else f"ROW_{int(pos)}"
        else:
            for pos in unknown:
                blocks[pos] = f"ROW_{int(pos)}"
    return blocks


def _verify_zero_group_overlap(df: pd.DataFrame, group_arr: np.ndarray, context: str) -> None:
    split_arr = df["split"].astype(str).to_numpy()
    train_g = set(group_arr[split_arr == "train"])
    val_g = set(group_arr[split_arr == "val"])
    test_g = set(group_arr[split_arr == "test"])
    overlap = (train_g & val_g) | (train_g & test_g) | (val_g & test_g)
    if overlap:
        raise ValueError(
            f"Zero-overlap violation in {context}: {len(overlap)} shared groups across splits"
        )


def train_sensor_guard(
    data_dir: Path,
    out_dir: Path,
    seed: int = 42,
) -> dict[str, Any]:
    """Train, benchmark, 5-fold group-CV, and export the Sensor Guard production UBJ model."""
    csv_path = Path(data_dir) / "sensor_guard_batch_dataset.csv"
    if not csv_path.is_file():
        raise FileNotFoundError(f"Missing Sensor Guard dataset: {csv_path}")

    df = pd.read_csv(csv_path)
    required = set(BATCH_FEATURE_COLS) | {"label", "group_id", "split", "source"}
    missing = sorted(required - set(df.columns))
    if missing:
        raise KeyError(f"Missing columns in {csv_path}: {missing}")

    _verify_zero_group_overlap(df, df["group_id"].astype(str).to_numpy(), "sensor_guard")

    unknown_labels = sorted(set(df["label"].astype(str).unique()) - set(CLASS_TO_IDX))
    if unknown_labels:
        raise ValueError(f"Unexpected Sensor Guard labels: {unknown_labels}")

    df = df.copy()
    df["_y"] = df["label"].astype(str).map(CLASS_TO_IDX).astype(np.int64)

    train_df = df[df["split"] == "train"].reset_index(drop=True)
    val_df = df[df["split"] == "val"].reset_index(drop=True)
    test_df = df[df["split"] == "test"].reset_index(drop=True)
    if len(train_df) == 0 or len(test_df) == 0:
        raise ValueError("Sensor Guard dataset must contain non-empty train and test splits.")

    train_medians = _compute_medians(train_df, BATCH_FEATURE_COLS)

    X_train = _impute_matrix(train_df, BATCH_FEATURE_COLS, train_medians)
    y_train = train_df["_y"].to_numpy(dtype=np.int64)
    w_train = compute_sample_weight("balanced", y_train).astype(np.float32)

    X_val = _impute_matrix(val_df, BATCH_FEATURE_COLS, train_medians)
    y_val = val_df["_y"].to_numpy(dtype=np.int64)

    X_test_clean = _impute_matrix(test_df, BATCH_FEATURE_COLS, train_medians)
    y_test = test_df["_y"].to_numpy(dtype=np.int64)

    test_noisy_df = _perturb_sensor_guard_features(
        test_df[BATCH_FEATURE_COLS], seed=seed + 202, temp_sigma=0.5
    )
    X_test_noisy = _impute_matrix(test_noisy_df, BATCH_FEATURE_COLS, train_medians)
    x_one = X_test_clean[:1]

    # Build augmented train/val for noise-robust XGBoost
    train_aug_df = _perturb_sensor_guard_features(
        train_df[BATCH_FEATURE_COLS], seed=seed + 303, temp_sigma=2.0
    )
    X_train_aug = np.vstack(
        [X_train, _impute_matrix(train_aug_df, BATCH_FEATURE_COLS, train_medians)]
    )
    y_train_aug = np.concatenate([y_train, y_train])
    w_train_aug = compute_sample_weight("balanced", y_train_aug).astype(np.float32)

    if len(val_df) > 0:
        val_aug_df = _perturb_sensor_guard_features(
            val_df[BATCH_FEATURE_COLS], seed=seed + 404, temp_sigma=2.0
        )
        X_val_aug = np.vstack(
            [X_val, _impute_matrix(val_aug_df, BATCH_FEATURE_COLS, train_medians)]
        )
        y_val_aug = np.concatenate([y_val, y_val])
    else:
        X_val_aug, y_val_aug = None, None

    benchmark_rows: list[dict[str, Any]] = []

    def _record_model(
        name: str,
        proba_clean: np.ndarray,
        proba_noisy: np.ndarray,
        size_kb: float,
        infer_ms: float,
    ) -> None:
        mc = _compute_clf_metrics(y_test, proba_clean)
        mn = _compute_clf_metrics(y_test, proba_noisy)
        benchmark_rows.append(
            {
                "model": name,
                "clean_macro_f1": round(mc["macro_f1"], 6),
                "clean_weighted_f1": round(mc["weighted_f1"], 6),
                "clean_accuracy": round(mc["accuracy"], 6),
                "clean_macro_roc_auc": round(mc["macro_roc_auc"], 6)
                if math.isfinite(mc["macro_roc_auc"])
                else float("nan"),
                "clean_logloss": round(mc["logloss"], 6),
                "noisy_macro_f1": round(mn["macro_f1"], 6),
                "noisy_weighted_f1": round(mn["weighted_f1"], 6),
                "noisy_accuracy": round(mn["accuracy"], 6),
                "noisy_macro_roc_auc": round(mn["macro_roc_auc"], 6)
                if math.isfinite(mn["macro_roc_auc"])
                else float("nan"),
                "noisy_logloss": round(mn["logloss"], 6),
                "noise_f1_drop": round(mc["macro_f1"] - mn["macro_f1"], 6),
                "model_size_kb": round(size_kb, 2),
                "infer_ms_per_req": round(infer_ms, 4),
            }
        )

    # 1. LogisticRegression (balanced)
    logreg = Pipeline(
        [
            ("scaler", StandardScaler()),
            (
                "clf",
                LogisticRegression(
                    max_iter=1000,
                    C=1.0,
                    class_weight="balanced",
                    random_state=seed,
                ),
            ),
        ]
    )
    logreg.fit(X_train, y_train)
    _record_model(
        "logreg_balanced",
        _expand_sklearn_proba(logreg, X_test_clean),
        _expand_sklearn_proba(logreg, X_test_noisy),
        _estimate_sklearn_size_kb(logreg),
        _benchmark_single_row_ms(logreg.predict_proba, x_one),
    )

    # 2. RandomForest (balanced_subsample)
    rf = RandomForestClassifier(
        n_estimators=200,
        max_depth=12,
        min_samples_leaf=2,
        class_weight="balanced_subsample",
        n_jobs=1,
        random_state=seed,
    )
    rf.fit(X_train, y_train)
    _record_model(
        "rf_balanced",
        _expand_sklearn_proba(rf, X_test_clean),
        _expand_sklearn_proba(rf, X_test_noisy),
        _estimate_sklearn_size_kb(rf),
        _benchmark_single_row_ms(rf.predict_proba, x_one),
    )

    # 3. MLP (balanced oversampling strictly inside train)
    X_train_bal, y_train_bal = _balanced_oversample(X_train, y_train, seed=seed + 11)
    _, bal_counts = np.unique(y_train_bal, return_counts=True)
    use_es = bool(len(y_train_bal) >= 40 and int(bal_counts.min()) >= 10)
    mlp = Pipeline(
        [
            ("scaler", StandardScaler()),
            (
                "clf",
                MLPClassifier(
                    hidden_layer_sizes=(64, 32),
                    max_iter=500 if not use_es else 300,
                    early_stopping=use_es,
                    n_iter_no_change=10,
                    random_state=seed,
                ),
            ),
        ]
    )
    mlp.fit(X_train_bal, y_train_bal)
    _record_model(
        "mlp_balanced",
        _expand_sklearn_proba(mlp, X_test_clean),
        _expand_sklearn_proba(mlp, X_test_noisy),
        _estimate_sklearn_size_kb(mlp),
        _benchmark_single_row_ms(mlp.predict_proba, x_one),
    )

    # 4. Compact XGBoost (clean train)
    xgb_compact = _train_xgb_multiclass(
        X_train=X_train,
        y_train=y_train,
        w_train=w_train,
        feature_names=BATCH_FEATURE_COLS,
        seed=seed,
        X_val=X_val if len(val_df) > 0 else None,
        y_val=y_val if len(val_df) > 0 else None,
        num_boost_round=300,
        early_stopping_rounds=25,
    )
    _record_model(
        "xgboost_compact",
        _xgb_predict_proba(xgb_compact, X_test_clean),
        _xgb_predict_proba(xgb_compact, X_test_noisy),
        _estimate_xgb_ubj_size_kb(xgb_compact),
        _benchmark_single_row_ms(xgb_compact.inplace_predict, x_one),
    )

    # 5. Noise-Robust Compact XGBoost (Production Candidate)
    xgb_robust = _train_xgb_multiclass(
        X_train=X_train_aug,
        y_train=y_train_aug,
        w_train=w_train_aug,
        feature_names=BATCH_FEATURE_COLS,
        seed=seed,
        X_val=X_val_aug,
        y_val=y_val_aug,
        num_boost_round=300,
        early_stopping_rounds=25,
    )
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    prod_ubj_path = out_path / SENSOR_GUARD_XGB_FILENAME
    xgb_robust.save_model(str(prod_ubj_path))
    prod_size_kb = float(prod_ubj_path.stat().st_size / 1024.0)
    prod_infer_ms = _benchmark_single_row_ms(xgb_robust.inplace_predict, x_one)

    prod_proba_clean = _xgb_predict_proba(xgb_robust, X_test_clean)
    prod_proba_noisy = _xgb_predict_proba(xgb_robust, X_test_noisy)
    _record_model(
        "xgboost_noise_robust",
        prod_proba_clean,
        prod_proba_noisy,
        prod_size_kb,
        prod_infer_ms,
    )

    benchmark_df = pd.DataFrame(benchmark_rows)
    benchmark_df.to_csv(out_path / "sensor_guard_benchmark.csv", index=False)

    # Per-class clean & noisy report for exported production model
    y_pred_clean = np.argmax(prod_proba_clean, axis=1)
    y_pred_noisy = np.argmax(prod_proba_noisy, axis=1)
    all_idx = list(range(NUM_SG_CLASSES))
    pc_p, pc_r, pc_f1, pc_sup = precision_recall_fscore_support(
        y_test, y_pred_clean, labels=all_idx, zero_division=0
    )
    pn_p, pn_r, pn_f1, pn_sup = precision_recall_fscore_support(
        y_test, y_pred_noisy, labels=all_idx, zero_division=0
    )
    per_class_rows = [
        {
            "class_name": SENSOR_GUARD_CLASSES[i],
            "clean_precision": round(float(pc_p[i]), 6),
            "clean_recall": round(float(pc_r[i]), 6),
            "clean_f1": round(float(pc_f1[i]), 6),
            "clean_support": int(pc_sup[i]),
            "noisy_precision": round(float(pn_p[i]), 6),
            "noisy_recall": round(float(pn_r[i]), 6),
            "noisy_f1": round(float(pn_f1[i]), 6),
            "noisy_support": int(pn_sup[i]),
        }
        for i in all_idx
    ]
    per_class_df = pd.DataFrame(per_class_rows)
    per_class_df.to_csv(out_path / "sensor_guard_per_class.csv", index=False)

    # 5-Fold StratifiedGroupKFold CV (strictly fold-isolated preprocessing & augmentation)
    groups_all = df["group_id"].astype(str).to_numpy()
    y_all = df["_y"].to_numpy(dtype=np.int64)
    min_groups_per_class = min(
        int(df.loc[df["_y"] == c, "group_id"].nunique())
        for c in np.unique(y_all)
    )
    n_cv_splits = max(2, min(5, min_groups_per_class))
    sgkf = StratifiedGroupKFold(n_splits=n_cv_splits)

    cv_rows: list[dict[str, Any]] = []
    oof_clean_pred = np.full(len(df), -1, dtype=np.int64)
    oof_noisy_pred = np.full(len(df), -1, dtype=np.int64)

    for fold_idx, (tr_idx, va_idx) in enumerate(sgkf.split(df, y_all, groups_all), start=1):
        tr_groups = set(groups_all[tr_idx])
        va_groups = set(groups_all[va_idx])
        zero_ov = len(tr_groups & va_groups) == 0
        if not zero_ov:
            raise RuntimeError(f"Group leakage in Sensor Guard CV fold {fold_idx}")

        fold_tr_df = df.iloc[tr_idx].reset_index(drop=True)
        fold_va_df = df.iloc[va_idx].reset_index(drop=True)

        fold_meds = _compute_medians(fold_tr_df, BATCH_FEATURE_COLS)
        X_f_tr = _impute_matrix(fold_tr_df, BATCH_FEATURE_COLS, fold_meds)
        y_f_tr = fold_tr_df["_y"].to_numpy(dtype=np.int64)

        fold_tr_aug = _perturb_sensor_guard_features(
            fold_tr_df[BATCH_FEATURE_COLS],
            seed=seed + 1000 + fold_idx,
            temp_sigma=2.0,
        )
        X_f_tr_aug = np.vstack(
            [X_f_tr, _impute_matrix(fold_tr_aug, BATCH_FEATURE_COLS, fold_meds)]
        )
        y_f_tr_aug = np.concatenate([y_f_tr, y_f_tr])
        w_f_tr_aug = compute_sample_weight("balanced", y_f_tr_aug).astype(np.float32)

        fold_booster = _train_xgb_multiclass(
            X_train=X_f_tr_aug,
            y_train=y_f_tr_aug,
            w_train=w_f_tr_aug,
            feature_names=BATCH_FEATURE_COLS,
            seed=seed + fold_idx,
            X_val=None,
            y_val=None,
            num_boost_round=150,
            early_stopping_rounds=None,
        )

        X_f_va_clean = _impute_matrix(fold_va_df, BATCH_FEATURE_COLS, fold_meds)
        fold_va_noisy_df = _perturb_sensor_guard_features(
            fold_va_df[BATCH_FEATURE_COLS],
            seed=seed + 2000 + fold_idx,
            temp_sigma=0.5,
        )
        X_f_va_noisy = _impute_matrix(fold_va_noisy_df, BATCH_FEATURE_COLS, fold_meds)
        y_f_va = fold_va_df["_y"].to_numpy(dtype=np.int64)

        p_f_clean = _xgb_predict_proba(fold_booster, X_f_va_clean)
        p_f_noisy = _xgb_predict_proba(fold_booster, X_f_va_noisy)
        oof_clean_pred[va_idx] = np.argmax(p_f_clean, axis=1)
        oof_noisy_pred[va_idx] = np.argmax(p_f_noisy, axis=1)

        mc = _compute_clf_metrics(y_f_va, p_f_clean)
        mn = _compute_clf_metrics(y_f_va, p_f_noisy)
        cv_rows.append(
            {
                "fold": str(fold_idx),
                "eval_protocol": "5-Fold StratifiedGroupKFold CV (fold-isolated)",
                "n_train": int(len(tr_idx)),
                "n_val": int(len(va_idx)),
                "n_groups_val": int(len(va_groups)),
                "zero_group_overlap": bool(zero_ov),
                "clean_macro_f1": round(mc["macro_f1"], 6),
                "clean_weighted_f1": round(mc["weighted_f1"], 6),
                "clean_accuracy": round(mc["accuracy"], 6),
                "noisy_macro_f1": round(mn["macro_f1"], 6),
                "noisy_weighted_f1": round(mn["weighted_f1"], 6),
                "noisy_accuracy": round(mn["accuracy"], 6),
                "noise_f1_drop": round(mc["macro_f1"] - mn["macro_f1"], 6),
            }
        )

    cv_folds_df = pd.DataFrame(cv_rows)
    cv_metric_cols = [
        "clean_macro_f1",
        "clean_weighted_f1",
        "clean_accuracy",
        "noisy_macro_f1",
        "noisy_weighted_f1",
        "noisy_accuracy",
        "noise_f1_drop",
    ]
    cv_summary = {
        "n_splits": int(n_cv_splits),
        "protocol": "5-Fold StratifiedGroupKFold CV (fold-isolated)",
        "mean": {c: round(float(cv_folds_df[c].mean()), 6) for c in cv_metric_cols},
        "std": {c: round(float(cv_folds_df[c].std(ddof=0)), 6) for c in cv_metric_cols},
    }
    summary_rows = [
        {
            "fold": "mean",
            "eval_protocol": cv_summary["protocol"],
            "n_train": int(round(float(cv_folds_df["n_train"].mean()))),
            "n_val": int(round(float(cv_folds_df["n_val"].mean()))),
            "n_groups_val": int(round(float(cv_folds_df["n_groups_val"].mean()))),
            "zero_group_overlap": True,
            **cv_summary["mean"],
        },
        {
            "fold": "std",
            "eval_protocol": cv_summary["protocol"],
            "n_train": 0,
            "n_val": 0,
            "n_groups_val": 0,
            "zero_group_overlap": True,
            **cv_summary["std"],
        },
    ]
    cv_out_df = pd.concat([cv_folds_df, pd.DataFrame(summary_rows)], ignore_index=True)
    cv_out_df.to_csv(out_path / "sensor_guard_5fold_cv.csv", index=False)

    # Ablation (all_20_features vs without_temp_med) & Hardware Subgroup Audit
    ablation_rows: list[dict[str, Any]] = []

    def _subset_scores(
        y_t: np.ndarray,
        y_pc: np.ndarray,
        y_pn: np.ndarray,
    ) -> dict[str, Any]:
        n_s = int(len(y_t))
        if n_s == 0:
            return {
                "n_samples": 0,
                "clean_accuracy": float("nan"),
                "clean_macro_f1": float("nan"),
                "clean_weighted_f1": float("nan"),
                "noisy_accuracy": float("nan"),
                "noisy_macro_f1": float("nan"),
                "noisy_weighted_f1": float("nan"),
                "noise_f1_drop": float("nan"),
            }
        present = sorted(set(int(v) for v in y_t))
        c_acc = float(accuracy_score(y_t, y_pc))
        c_mf1 = float(f1_score(y_t, y_pc, labels=present, average="macro", zero_division=0))
        c_wf1 = float(f1_score(y_t, y_pc, labels=present, average="weighted", zero_division=0))
        n_acc = float(accuracy_score(y_t, y_pn))
        n_mf1 = float(f1_score(y_t, y_pn, labels=present, average="macro", zero_division=0))
        n_wf1 = float(f1_score(y_t, y_pn, labels=present, average="weighted", zero_division=0))
        return {
            "n_samples": n_s,
            "clean_accuracy": round(c_acc, 6),
            "clean_macro_f1": round(c_mf1, 6),
            "clean_weighted_f1": round(c_wf1, 6),
            "noisy_accuracy": round(n_acc, 6),
            "noisy_macro_f1": round(n_mf1, 6),
            "noisy_weighted_f1": round(n_wf1, 6),
            "noise_f1_drop": round(c_mf1 - n_mf1, 6),
        }

    # Ablation 1: all 20 features
    ablation_rows.append(
        {
            "audit_type": "ablation",
            "name": "all_20_features",
            "eval_scope": "test",
            **_subset_scores(y_test, y_pred_clean, y_pred_noisy),
        }
    )

    # Ablation 2: without temp_med (19 features)
    no_temp_cols = [c for c in BATCH_FEATURE_COLS if c != "temp_med"]
    keep_idx = [BATCH_FEATURE_COLS.index(c) for c in no_temp_cols]
    xgb_no_temp = _train_xgb_multiclass(
        X_train=X_train_aug[:, keep_idx],
        y_train=y_train_aug,
        w_train=w_train_aug,
        feature_names=no_temp_cols,
        seed=seed,
        X_val=X_val_aug[:, keep_idx] if X_val_aug is not None else None,
        y_val=y_val_aug,
        num_boost_round=300,
        early_stopping_rounds=25,
    )
    nt_clean_pred = np.argmax(
        _xgb_predict_proba(xgb_no_temp, X_test_clean[:, keep_idx]), axis=1
    )
    nt_noisy_pred = np.argmax(
        _xgb_predict_proba(xgb_no_temp, X_test_noisy[:, keep_idx]), axis=1
    )
    ablation_rows.append(
        {
            "audit_type": "ablation",
            "name": "without_temp_med",
            "eval_scope": "test",
            **_subset_scores(y_test, nt_clean_pred, nt_noisy_pred),
        }
    )

    # Subgroup audit on held-out Test AND 5-Fold OOF
    subgroup_specs: list[tuple[str, str]] = [
        ("esp32_all", "esp32_"),
        ("mendeley_lsacroft_7in1", "mendeley_lsacroft_7in1"),
        ("mendeley_irrigation_iot", "mendeley_irrigation_iot"),
        ("mendeley_soil_sqi", "mendeley_soil_sqi"),
    ]
    test_sources = test_df["source"].astype(str)
    all_sources = df["source"].astype(str)
    for sg_name, prefix in subgroup_specs:
        mask_test = test_sources.str.startswith(prefix).to_numpy()
        ablation_rows.append(
            {
                "audit_type": "subgroup",
                "name": sg_name,
                "eval_scope": "test",
                **_subset_scores(
                    y_test[mask_test],
                    y_pred_clean[mask_test],
                    y_pred_noisy[mask_test],
                ),
            }
        )
    for sg_name, prefix in subgroup_specs:
        mask_all = all_sources.str.startswith(prefix).to_numpy() & (oof_clean_pred >= 0)
        ablation_rows.append(
            {
                "audit_type": "subgroup",
                "name": sg_name,
                "eval_scope": "cv5_oof",
                **_subset_scores(
                    y_all[mask_all],
                    oof_clean_pred[mask_all],
                    oof_noisy_pred[mask_all],
                ),
            }
        )

    ablation_df = pd.DataFrame(ablation_rows)
    ablation_df.to_csv(out_path / "sensor_guard_ablation_and_subgroups.csv", index=False)

    # Feature importance (gain) from production model
    raw_gain = xgb_robust.get_score(importance_type="gain")
    gain_map = {col: round(float(raw_gain.get(col, 0.0)), 4) for col in BATCH_FEATURE_COLS}
    cm_clean = confusion_matrix(y_test, y_pred_clean, labels=all_idx)
    cm_noisy = confusion_matrix(y_test, y_pred_noisy, labels=all_idx)

    return {
        "train_medians": train_medians,
        "prod_ubj_path": prod_ubj_path,
        "prod_size_kb": round(prod_size_kb, 2),
        "prod_infer_ms": round(prod_infer_ms, 4),
        "benchmark_df": benchmark_df,
        "per_class_df": per_class_df,
        "cv_folds_df": cv_folds_df,
        "cv_summary": cv_summary,
        "ablation_df": ablation_df,
        "gain_importance": gain_map,
        "cm_clean": cm_clean,
        "cm_noisy": cm_noisy,
    }


def _fit_predict_texture_median_baseline(
    train_textures: np.ndarray,
    y_train: np.ndarray,
    eval_textures: np.ndarray,
) -> np.ndarray:
    global_med = float(np.median(y_train))
    tex_meds: dict[str, float] = {}
    for tex in np.unique(train_textures):
        t_str = str(tex)
        if t_str == "unknown":
            continue
        vals = y_train[train_textures == tex]
        if vals.size > 0:
            tex_meds[t_str] = float(np.median(vals))
    return np.array(
        [tex_meds.get(str(t), global_med) for t in eval_textures],
        dtype=np.float64,
    )


def _run_regression_task(
    task_name: str,
    df: pd.DataFrame,
    feature_cols: list[str],
    target_col: str,
    spatial_blocks: np.ndarray,
    seed: int,
    include_texture_baseline: bool,
) -> tuple[list[dict[str, Any]], xgb.Booster, dict[str, float], dict[str, Any]]:
    y_all_raw = pd.to_numeric(df[target_col], errors="coerce").to_numpy(dtype=np.float64)
    finite_mask = np.isfinite(y_all_raw)
    sub = df.loc[finite_mask].reset_index(drop=True)
    sub_blocks = spatial_blocks[finite_mask]
    y_sub = y_all_raw[finite_mask]

    train_mask = (sub["split"] == "train").to_numpy()
    val_mask = (sub["split"] == "val").to_numpy()
    test_mask = (sub["split"] == "test").to_numpy()

    train_sub = sub.loc[train_mask].reset_index(drop=True)
    val_sub = sub.loc[val_mask].reset_index(drop=True)
    test_sub = sub.loc[test_mask].reset_index(drop=True)

    if len(train_sub) == 0 or len(test_sub) == 0:
        raise ValueError(f"Task '{task_name}' has empty train ({len(train_sub)}) or test ({len(test_sub)}) split.")

    train_medians = _compute_medians(train_sub, feature_cols)
    X_train = _impute_matrix(train_sub, feature_cols, train_medians)
    y_train = y_sub[train_mask]

    X_val = _impute_matrix(val_sub, feature_cols, train_medians)
    y_val = y_sub[val_mask]

    X_test = _impute_matrix(test_sub, feature_cols, train_medians)
    y_test = y_sub[test_mask]

    # 5-Fold Spatial Group CV (strictly fold-isolated medians/scalers/texture-medians)
    unique_blocks = np.unique(sub_blocks)
    n_cv_splits = min(5, len(unique_blocks))
    cv_splits: list[tuple[np.ndarray, np.ndarray]] = (
        list(GroupKFold(n_splits=n_cv_splits).split(sub, y_sub, sub_blocks))
        if n_cv_splits >= 2
        else []
    )

    model_names = ["ridge", "rf", "xgboost"]
    if include_texture_baseline:
        model_names.append("texture_median_baseline")

    cv_scores: dict[str, dict[str, list[float]]] = {
        m: {"r2": [], "mae": [], "rmse": []} for m in model_names
    }

    for fold_idx, (tr_i, va_i) in enumerate(cv_splits, start=1):
        tr_df = sub.iloc[tr_i]
        va_df = sub.iloc[va_i]
        y_f_tr = y_sub[tr_i]
        y_f_va = y_sub[va_i]

        f_meds = _compute_medians(tr_df, feature_cols)
        X_f_tr = _impute_matrix(tr_df, feature_cols, f_meds)
        X_f_va = _impute_matrix(va_df, feature_cols, f_meds)

        # Ridge
        ridge_f = Pipeline([("scaler", StandardScaler()), ("reg", Ridge(alpha=1.0))])
        ridge_f.fit(X_f_tr, y_f_tr)
        m_r = _safe_reg_metrics(y_f_va, ridge_f.predict(X_f_va))
        for k in ("r2", "mae", "rmse"):
            cv_scores["ridge"][k].append(m_r[k])

        # RF
        rf_f = RandomForestRegressor(
            n_estimators=200,
            max_depth=10,
            min_samples_leaf=3,
            n_jobs=1,
            random_state=seed + fold_idx,
        )
        rf_f.fit(X_f_tr, y_f_tr)
        m_rf = _safe_reg_metrics(y_f_va, rf_f.predict(X_f_va))
        for k in ("r2", "mae", "rmse"):
            cv_scores["rf"][k].append(m_rf[k])

        # XGBoost (fixed rounds, zero leakage into fold-val)
        xgb_f = _train_xgb_regressor(
            X_train=X_f_tr,
            y_train=y_f_tr,
            feature_names=feature_cols,
            seed=seed + fold_idx,
            X_val=None,
            y_val=None,
            num_boost_round=120,
            early_stopping_rounds=None,
        )
        p_xgb_f = np.asarray(xgb_f.inplace_predict(X_f_va), dtype=np.float64).ravel()
        m_x = _safe_reg_metrics(y_f_va, p_xgb_f)
        for k in ("r2", "mae", "rmse"):
            cv_scores["xgboost"][k].append(m_x[k])

        if include_texture_baseline:
            p_tex_f = _fit_predict_texture_median_baseline(
                tr_df["usda_texture"].astype(str).to_numpy(),
                y_f_tr,
                va_df["usda_texture"].astype(str).to_numpy(),
            )
            m_t = _safe_reg_metrics(y_f_va, p_tex_f)
            for k in ("r2", "mae", "rmse"):
                cv_scores["texture_median_baseline"][k].append(m_t[k])

    def _agg_cv(model_key: str) -> dict[str, float]:
        out_agg: dict[str, float] = {}
        for k in ("r2", "mae", "rmse"):
            vals = np.array(cv_scores[model_key][k], dtype=np.float64)
            finite = vals[np.isfinite(vals)]
            out_agg[f"cv5_{k}_mean"] = (
                round(float(np.mean(finite)), 6) if finite.size > 0 else float("nan")
            )
            out_agg[f"cv5_{k}_std"] = (
                round(float(np.std(finite, ddof=0)), 6) if finite.size > 0 else float("nan")
            )
        return out_agg

    # Fit on Train and evaluate on held-out spatial Test (+ Southeast Asia regional test subset)
    rows: list[dict[str, Any]] = []
    if "lon" in test_sub.columns and "lat" in test_sub.columns:
        t_lon = pd.to_numeric(test_sub["lon"], errors="coerce").to_numpy(dtype=np.float64)
        t_lat = pd.to_numeric(test_sub["lat"], errors="coerce").to_numpy(dtype=np.float64)
        sea_mask = (
            np.isfinite(t_lon)
            & np.isfinite(t_lat)
            & (t_lon >= 92.0)
            & (t_lon <= 126.0)
            & (t_lat >= -10.0)
            & (t_lat <= 26.0)
        )
    else:
        sea_mask = np.zeros(len(test_sub), dtype=bool)
    n_sea_test = int(np.sum(sea_mask))

    def _sea_metrics(y_pred_all: np.ndarray) -> dict[str, Any]:
        if n_sea_test < 3:
            return {"sea_test_n": n_sea_test, "sea_test_r2": float("nan"), "sea_test_mae": float("nan")}
        ms = _safe_reg_metrics(y_test[sea_mask], y_pred_all[sea_mask])
        return {
            "sea_test_n": n_sea_test,
            "sea_test_r2": round(ms["r2"], 6) if math.isfinite(ms["r2"]) else float("nan"),
            "sea_test_mae": round(ms["mae"], 6),
        }

    ridge = Pipeline([("scaler", StandardScaler()), ("reg", Ridge(alpha=1.0))])
    ridge.fit(X_train, y_train)
    ridge_test_pred = ridge.predict(X_test)
    m_ridge = _safe_reg_metrics(y_test, ridge_test_pred)
    rows.append(
        {
            "task": task_name,
            "model": "ridge",
            "n_train": int(len(train_sub)),
            "n_test": int(len(test_sub)),
            "test_r2": round(m_ridge["r2"], 6) if math.isfinite(m_ridge["r2"]) else float("nan"),
            "test_mae": round(m_ridge["mae"], 6),
            "test_rmse": round(m_ridge["rmse"], 6),
            "test_spearman": round(m_ridge["spearman"], 6)
            if math.isfinite(m_ridge["spearman"])
            else float("nan"),
            **_sea_metrics(ridge_test_pred),
            **_agg_cv("ridge"),
        }
    )

    rf = RandomForestRegressor(
        n_estimators=200,
        max_depth=12,
        min_samples_leaf=3,
        n_jobs=1,
        random_state=seed,
    )
    rf.fit(X_train, y_train)
    rf_test_pred = rf.predict(X_test)
    m_rf = _safe_reg_metrics(y_test, rf_test_pred)
    rows.append(
        {
            "task": task_name,
            "model": "rf",
            "n_train": int(len(train_sub)),
            "n_test": int(len(test_sub)),
            "test_r2": round(m_rf["r2"], 6) if math.isfinite(m_rf["r2"]) else float("nan"),
            "test_mae": round(m_rf["mae"], 6),
            "test_rmse": round(m_rf["rmse"], 6),
            "test_spearman": round(m_rf["spearman"], 6)
            if math.isfinite(m_rf["spearman"])
            else float("nan"),
            **_sea_metrics(rf_test_pred),
            **_agg_cv("rf"),
        }
    )

    xgb_booster = _train_xgb_regressor(
        X_train=X_train,
        y_train=y_train,
        feature_names=feature_cols,
        seed=seed,
        X_val=X_val if len(val_sub) >= 3 else None,
        y_val=y_val if len(val_sub) >= 3 else None,
        num_boost_round=400,
        early_stopping_rounds=25,
    )
    xgb_test_pred = np.asarray(xgb_booster.inplace_predict(X_test), dtype=np.float64).ravel()
    m_xgb = _safe_reg_metrics(y_test, xgb_test_pred)
    xgb_cv = _agg_cv("xgboost")
    rows.append(
        {
            "task": task_name,
            "model": "xgboost",
            "n_train": int(len(train_sub)),
            "n_test": int(len(test_sub)),
            "test_r2": round(m_xgb["r2"], 6) if math.isfinite(m_xgb["r2"]) else float("nan"),
            "test_mae": round(m_xgb["mae"], 6),
            "test_rmse": round(m_xgb["rmse"], 6),
            "test_spearman": round(m_xgb["spearman"], 6)
            if math.isfinite(m_xgb["spearman"])
            else float("nan"),
            **_sea_metrics(xgb_test_pred),
            **xgb_cv,
        }
    )

    if include_texture_baseline:
        tex_pred = _fit_predict_texture_median_baseline(
            train_sub["usda_texture"].astype(str).to_numpy(),
            y_train,
            test_sub["usda_texture"].astype(str).to_numpy(),
        )
        m_tex = _safe_reg_metrics(y_test, tex_pred)
        rows.append(
            {
                "task": task_name,
                "model": "texture_median_baseline",
                "n_train": int(len(train_sub)),
                "n_test": int(len(test_sub)),
                "test_r2": round(m_tex["r2"], 6) if math.isfinite(m_tex["r2"]) else float("nan"),
                "test_mae": round(m_tex["mae"], 6),
                "test_rmse": round(m_tex["rmse"], 6),
                "test_spearman": round(m_tex["spearman"], 6)
                if math.isfinite(m_tex["spearman"])
                else float("nan"),
                **_sea_metrics(tex_pred),
                **_agg_cv("texture_median_baseline"),
            }
        )

    parity_payload = {
        "y_test": y_test,
        "y_pred_xgb": xgb_test_pred,
        "test_r2": m_xgb["r2"],
        "test_mae": m_xgb["mae"],
        "test_rmse": m_xgb["rmse"],
        "cv5_r2_mean": xgb_cv["cv5_r2_mean"],
        "cv5_r2_std": xgb_cv["cv5_r2_std"],
        "x_one": X_test[:1],
    }
    return rows, xgb_booster, train_medians, parity_payload


def train_soil_quality(
    data_dir: Path,
    out_dir: Path,
    seed: int = 42,
) -> dict[str, Any]:
    """Train, benchmark, 5-fold spatial-group CV, and export Soil Quality & Pedotransfer UBJ models."""
    data_path = Path(data_dir)
    csv_path = data_path / "soil_quality_real_dataset.csv"
    sqi_params_path = data_path / "sqi_pca_params.json"
    if not csv_path.is_file():
        raise FileNotFoundError(f"Missing Soil Quality dataset: {csv_path}")
    if not sqi_params_path.is_file():
        raise FileNotFoundError(f"Missing SQI PCA params file: {sqi_params_path}")

    df = pd.read_csv(csv_path)
    sqi_params_payload = json.loads(sqi_params_path.read_text(encoding="utf-8"))
    sqi_model = sqi_params_payload["sqi_model"]
    pedotransfer_by_texture = sqi_params_payload.get("pedotransfer_by_texture", {})

    spatial_blocks = _resolve_soil_spatial_blocks(df, block_deg=2.0)
    _verify_zero_group_overlap(df, spatial_blocks, "soil_quality")

    train_sqi = pd.to_numeric(
        df.loc[df["split"] == "train", "sqi_score"], errors="coerce"
    ).to_numpy(dtype=np.float64)
    train_sqi = train_sqi[np.isfinite(train_sqi)]
    if train_sqi.size >= 3:
        q33, q67 = np.quantile(train_sqi, [1.0 / 3.0, 2.0 / 3.0])
        sqi_tier_cutoffs = [round(float(q33), 4), round(float(q67), 4)]
    else:
        sqi_tier_cutoffs = [33.33, 66.67]

    all_rows: list[dict[str, Any]] = []

    sqi_rows, sqi_booster, sqi_field_medians, sqi_parity = _run_regression_task(
        task_name="sqi_from_field",
        df=df,
        feature_cols=FIELD_SOIL_FEATURES,
        target_col="sqi_score",
        spatial_blocks=spatial_blocks,
        seed=seed,
        include_texture_baseline=False,
    )
    all_rows.extend(sqi_rows)

    fc_rows, fc_booster, fc_medians, fc_parity = _run_regression_task(
        task_name="pedotransfer_fc",
        df=df,
        feature_cols=PEDOTRANSFER_FEATURES,
        target_col="fc_vol_pct",
        spatial_blocks=spatial_blocks,
        seed=seed,
        include_texture_baseline=True,
    )
    all_rows.extend(fc_rows)

    wp_rows, wp_booster, wp_medians, wp_parity = _run_regression_task(
        task_name="pedotransfer_wp",
        df=df,
        feature_cols=PEDOTRANSFER_FEATURES,
        target_col="wp_vol_pct",
        spatial_blocks=spatial_blocks,
        seed=seed,
        include_texture_baseline=True,
    )
    all_rows.extend(wp_rows)

    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    sqi_ubj_path = out_path / SQI_FIELD_XGB_FILENAME
    fc_ubj_path = out_path / PEDOTRANSFER_FC_XGB_FILENAME
    wp_ubj_path = out_path / PEDOTRANSFER_WP_XGB_FILENAME

    sqi_booster.save_model(str(sqi_ubj_path))
    fc_booster.save_model(str(fc_ubj_path))
    wp_booster.save_model(str(wp_ubj_path))

    benchmark_df = pd.DataFrame(all_rows)
    benchmark_df.to_csv(out_path / "soil_quality_benchmark.csv", index=False)

    infer_ms = {
        "sqi_field_xgb": round(
            _benchmark_single_row_ms(sqi_booster.inplace_predict, sqi_parity["x_one"]), 4
        ),
        "pedotransfer_fc_xgb": round(
            _benchmark_single_row_ms(fc_booster.inplace_predict, fc_parity["x_one"]), 4
        ),
        "pedotransfer_wp_xgb": round(
            _benchmark_single_row_ms(wp_booster.inplace_predict, wp_parity["x_one"]), 4
        ),
    }

    return {
        "df": df,
        "sqi_model": sqi_model,
        "pedotransfer_by_texture": pedotransfer_by_texture,
        "sqi_tier_cutoffs": sqi_tier_cutoffs,
        "sqi_field_train_medians": sqi_field_medians,
        "pedotransfer_fc_train_medians": fc_medians,
        "pedotransfer_wp_train_medians": wp_medians,
        "artifact_sizes_kb": {
            SQI_FIELD_XGB_FILENAME: round(float(sqi_ubj_path.stat().st_size / 1024.0), 2),
            PEDOTRANSFER_FC_XGB_FILENAME: round(float(fc_ubj_path.stat().st_size / 1024.0), 2),
            PEDOTRANSFER_WP_XGB_FILENAME: round(float(wp_ubj_path.stat().st_size / 1024.0), 2),
        },
        "infer_ms_per_req": infer_ms,
        "benchmark_df": benchmark_df,
        "parity": {
            "sqi_from_field": sqi_parity,
            "pedotransfer_fc": fc_parity,
            "pedotransfer_wp": wp_parity,
        },
    }


def _generate_charts(
    out_dir: Path,
    sg_res: dict[str, Any],
    sq_res: dict[str, Any],
) -> list[Path]:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    charts_dir = Path(out_dir) / "charts"
    charts_dir.mkdir(parents=True, exist_ok=True)
    generated: list[Path] = []

    plt.rcParams.update(
        {
            "font.size": 9.5,
            "axes.titlesize": 11,
            "axes.labelsize": 9.5,
            "axes.grid": True,
            "grid.alpha": 0.25,
            "axes.spines.top": False,
            "axes.spines.right": False,
        }
    )

    # Chart 1: Sensor Guard Model Benchmark (Clean vs Noisy Macro F1 & Weighted F1)
    bdf = sg_res["benchmark_df"]
    fig, ax = plt.subplots(figsize=(10.5, 5.2), dpi=150)
    x = np.arange(len(bdf))
    width = 0.20
    bars_spec = [
        ("clean_macro_f1", "Clean Macro F1", "#1f77b4", -1.5 * width),
        ("noisy_macro_f1", "Noisy Macro F1", "#ff7f0e", -0.5 * width),
        ("clean_weighted_f1", "Clean Weighted F1", "#2ca02c", 0.5 * width),
        ("noisy_weighted_f1", "Noisy Weighted F1", "#9467bd", 1.5 * width),
    ]
    for col, label, color, offset in bars_spec:
        vals = bdf[col].to_numpy(dtype=np.float64)
        rects = ax.bar(x + offset, vals, width=width, label=label, color=color, alpha=0.92)
        for r, v in zip(rects, vals):
            if math.isfinite(v):
                ax.text(
                    r.get_x() + r.get_width() / 2.0,
                    min(1.03, v + 0.012),
                    f"{v:.2f}",
                    ha="center",
                    va="bottom",
                    fontsize=7.5,
                    rotation=90,
                )
    ax.set_xticks(x)
    ax.set_xticklabels(bdf["model"].tolist(), rotation=15, ha="right")
    ax.set_ylim(0.0, 1.12)
    ax.set_ylabel("F1 Score")
    ax.set_title("Sensor Guard Benchmark: Clean vs Noisy Held-Out Test Performance")
    ax.legend(loc="lower right", ncol=2, frameon=True)
    fig.tight_layout()
    p1 = charts_dir / "01_sensor_guard_model_benchmark.png"
    fig.savefig(p1, dpi=150)
    plt.close(fig)
    generated.append(p1)

    # Chart 2: Confusion Matrices (Clean vs Noisy) + Per-Class F1
    fig, axes = plt.subplots(1, 3, figsize=(15.5, 4.8), dpi=150)
    short_labels = ["VALID", "IN_AIR", "WATER", "DRIFT"]
    for ax_i, (cm, title) in enumerate(
        [
            (sg_res["cm_clean"], "Clean Test Confusion (Row-Norm)"),
            (sg_res["cm_noisy"], "Noisy Test Confusion (Row-Norm)"),
        ]
    ):
        ax = axes[ax_i]
        row_sums = cm.sum(axis=1, keepdims=True)
        cm_norm = np.divide(
            cm.astype(np.float64),
            np.where(row_sums > 0, row_sums, 1.0),
        )
        im = ax.imshow(cm_norm, cmap="Blues", vmin=0.0, vmax=1.0)
        ax.grid(False)
        ax.set_xticks(range(NUM_SG_CLASSES))
        ax.set_yticks(range(NUM_SG_CLASSES))
        ax.set_xticklabels(short_labels, rotation=20, ha="right")
        ax.set_yticklabels(short_labels)
        ax.set_xlabel("Predicted")
        ax.set_ylabel("True")
        ax.set_title(title)
        for r_idx in range(NUM_SG_CLASSES):
            for c_idx in range(NUM_SG_CLASSES):
                val = cm_norm[r_idx, c_idx]
                cnt = int(cm[r_idx, c_idx])
                color = "white" if val > 0.55 else "black"
                ax.text(
                    c_idx,
                    r_idx,
                    f"{val:.2f}\n({cnt})",
                    ha="center",
                    va="center",
                    color=color,
                    fontsize=8,
                )
        fig.colorbar(im, ax=ax, fraction=0.046, pad=0.04)

    ax_pc = axes[2]
    pcdf = sg_res["per_class_df"]
    y_pos = np.arange(len(pcdf))
    h = 0.35
    ax_pc.barh(
        y_pos - h / 2.0,
        pcdf["clean_f1"].to_numpy(dtype=np.float64),
        height=h,
        label="Clean F1",
        color="#1f77b4",
    )
    ax_pc.barh(
        y_pos + h / 2.0,
        pcdf["noisy_f1"].to_numpy(dtype=np.float64),
        height=h,
        label="Noisy F1",
        color="#ff7f0e",
    )
    ax_pc.set_yticks(y_pos)
    ax_pc.set_yticklabels(
        [f"{s} (n={int(n)})" for s, n in zip(short_labels, pcdf["clean_support"])]
    )
    ax_pc.set_xlim(0.0, 1.12)
    ax_pc.set_xlabel("F1 Score")
    ax_pc.set_title("Per-Class F1 (xgboost_noise_robust)")
    ax_pc.legend(loc="lower right")
    fig.tight_layout()
    p2 = charts_dir / "02_sensor_guard_confusion_and_per_class.png"
    fig.savefig(p2, dpi=150)
    plt.close(fig)
    generated.append(p2)

    # Chart 3: Top-12 XGBoost Gain Importances + Ablation & 5-Fold Group CV Summary
    fig, (ax_l, ax_r) = plt.subplots(1, 2, figsize=(13.5, 5.2), dpi=150)
    gain_items = sorted(
        sg_res["gain_importance"].items(), key=lambda kv: kv[1], reverse=True
    )[:12]
    gain_items.reverse()
    feat_names = [k for k, _ in gain_items]
    gain_vals = [v for _, v in gain_items]
    ax_l.barh(feat_names, gain_vals, color="#2a9d8f", alpha=0.92)
    ax_l.set_xlabel("XGBoost Split Gain Importance")
    ax_l.set_title("Top-12 Sensor Guard Features (xgboost_noise_robust)")

    ab_df = sg_res["ablation_df"]
    ab_only = ab_df[ab_df["audit_type"] == "ablation"].set_index("name")
    cv_mean = sg_res["cv_summary"]["mean"]
    cv_std = sg_res["cv_summary"]["std"]

    labels_r = ["All 20 Feats\n(Test)", "No temp_med\n(Test)", "5-Fold Group CV\n(Mean ± SD)"]
    clean_vals = [
        float(ab_only.loc["all_20_features", "clean_macro_f1"]),
        float(ab_only.loc["without_temp_med", "clean_macro_f1"]),
        float(cv_mean["clean_macro_f1"]),
    ]
    noisy_vals = [
        float(ab_only.loc["all_20_features", "noisy_macro_f1"]),
        float(ab_only.loc["without_temp_med", "noisy_macro_f1"]),
        float(cv_mean["noisy_macro_f1"]),
    ]
    clean_errs = [0.0, 0.0, float(cv_std["clean_macro_f1"])]
    noisy_errs = [0.0, 0.0, float(cv_std["noisy_macro_f1"])]

    xr = np.arange(len(labels_r))
    wr = 0.34
    ax_r.bar(
        xr - wr / 2.0,
        clean_vals,
        width=wr,
        yerr=clean_errs,
        capsize=4,
        label="Clean Macro F1",
        color="#1f77b4",
    )
    ax_r.bar(
        xr + wr / 2.0,
        noisy_vals,
        width=wr,
        yerr=noisy_errs,
        capsize=4,
        label="Noisy Macro F1",
        color="#ff7f0e",
    )
    for idx_b, (cv_v, nv_v) in enumerate(zip(clean_vals, noisy_vals)):
        ax_r.text(idx_b - wr / 2.0, min(1.06, cv_v + 0.02), f"{cv_v:.3f}", ha="center", fontsize=8)
        ax_r.text(idx_b + wr / 2.0, min(1.06, nv_v + 0.02), f"{nv_v:.3f}", ha="center", fontsize=8)
    ax_r.set_xticks(xr)
    ax_r.set_xticklabels(labels_r)
    ax_r.set_ylim(0.0, 1.15)
    ax_r.set_ylabel("Macro F1 Score")
    ax_r.set_title("Ambient Temp Ablation & 5-Fold StratifiedGroupKFold CV")
    ax_r.legend(loc="lower right")
    fig.tight_layout()
    p3 = charts_dir / "03_sensor_guard_feature_importance_and_ablation.png"
    fig.savefig(p3, dpi=150)
    plt.close(fig)
    generated.append(p3)

    # Chart 4: Empirical WoSIS FC/WP/AWC by USDA Texture + SQI Distribution across Splits
    fig, (ax_t, ax_s) = plt.subplots(1, 2, figsize=(14.0, 5.2), dpi=150)
    pt_tex = sq_res["pedotransfer_by_texture"]
    tex_items = []
    for tex, stats in pt_tex.items():
        fc_m = (stats.get("fc_vol_pct") or {}).get("median")
        wp_m = (stats.get("wp_vol_pct") or {}).get("median")
        awc_m = (stats.get("awc_vol_pct") or {}).get("median")
        n_fc = (stats.get("fc_vol_pct") or {}).get("n", 0)
        if fc_m is not None or wp_m is not None:
            tex_items.append(
                (
                    tex,
                    float(fc_m) if fc_m is not None else 0.0,
                    float(wp_m) if wp_m is not None else 0.0,
                    float(awc_m) if awc_m is not None else 0.0,
                    int(n_fc),
                )
            )
    tex_items.sort(key=lambda t: t[1])
    if tex_items:
        yt = np.arange(len(tex_items))
        ht = 0.26
        ax_t.barh(yt + ht, [t[1] for t in tex_items], height=ht, label="FC (33 kPa)", color="#264653")
        ax_t.barh(yt, [t[2] for t in tex_items], height=ht, label="WP (1500 kPa)", color="#e76f51")
        ax_t.barh(yt - ht, [t[3] for t in tex_items], height=ht, label="AWC (FC-WP)", color="#2a9d8f")
        ax_t.set_yticks(yt)
        ax_t.set_yticklabels([f"{t[0]} (n={t[4]})" for t in tex_items])
        ax_t.set_xlabel("Volumetric Water Content (%)")
        ax_t.set_title("Empirical WoSIS Pedotransfer Medians by USDA Texture")
        ax_t.legend(loc="lower right")
    else:
        ax_t.text(0.5, 0.5, "No WoSIS texture benchmarks available", ha="center", va="center")
        ax_t.set_title("Empirical WoSIS Pedotransfer Medians by USDA Texture")

    sq_df = sq_res["df"]
    split_colors = {"train": "#1f77b4", "val": "#ff7f0e", "test": "#2ca02c"}
    for sp in ("train", "val", "test"):
        vals = pd.to_numeric(
            sq_df.loc[sq_df["split"] == sp, "sqi_score"], errors="coerce"
        ).dropna().to_numpy(dtype=np.float64)
        if vals.size > 0:
            ax_s.hist(
                vals,
                bins=20,
                range=(0.0, 100.0),
                density=True,
                alpha=0.45,
                label=f"{sp} (n={vals.size}, med={np.median(vals):.1f})",
                color=split_colors[sp],
                edgecolor=split_colors[sp],
            )
    for cut in sq_res["sqi_tier_cutoffs"]:
        ax_s.axvline(cut, color="black", linestyle="--", linewidth=1.0, alpha=0.7)
    ax_s.set_xlabel("PCA Data-Driven SQI Score (0–100)")
    ax_s.set_ylabel("Density")
    ax_s.set_title("SQI Distribution Across Spatial Block Splits")
    ax_s.legend(loc="upper right")
    fig.tight_layout()
    p4 = charts_dir / "04_soil_quality_sqi_and_texture_pedotransfer.png"
    fig.savefig(p4, dpi=150)
    plt.close(fig)
    generated.append(p4)

    # Chart 5: Parity Plots on Held-Out Spatial Test (Lab SQI, FC, WP)
    fig, axes = plt.subplots(1, 3, figsize=(15.0, 4.7), dpi=150)
    parity_specs = [
        ("sqi_from_field", "Lab SQI from Field Features", "SQI Score (0–100)", "#1f77b4"),
        ("pedotransfer_fc", "Pedotransfer FC (wv0033)", "FC (vol %)", "#2a9d8f"),
        ("pedotransfer_wp", "Pedotransfer WP (wv1500)", "WP (vol %)", "#e76f51"),
    ]
    for ax, (task_key, title, unit_lbl, color) in zip(axes, parity_specs):
        info = sq_res["parity"][task_key]
        yt = np.asarray(info["y_test"], dtype=np.float64)
        yp = np.asarray(info["y_pred_xgb"], dtype=np.float64)
        ax.scatter(yt, yp, alpha=0.72, s=26, color=color, edgecolors="white", linewidths=0.4)
        lo = float(min(np.min(yt), np.min(yp)))
        hi = float(max(np.max(yt), np.max(yp)))
        pad = max(1.0, (hi - lo) * 0.06)
        ax.plot([lo - pad, hi + pad], [lo - pad, hi + pad], "k--", linewidth=1.1, alpha=0.7)
        ax.set_xlim(lo - pad, hi + pad)
        ax.set_ylim(lo - pad, hi + pad)
        ax.set_xlabel(f"Observed {unit_lbl}")
        ax.set_ylabel(f"Predicted {unit_lbl}")
        ax.set_title(title)
        r2_s = f"{info['test_r2']:.3f}" if math.isfinite(info["test_r2"]) else "N/A"
        cv_s = f"{info['cv5_r2_mean']:.3f}" if math.isfinite(info["cv5_r2_mean"]) else "N/A"
        ax.text(
            0.05,
            0.94,
            f"n_test = {len(yt)}\nTest R² = {r2_s}\nTest MAE = {info['test_mae']:.2f}\n5-Fold CV R² = {cv_s}",
            transform=ax.transAxes,
            va="top",
            ha="left",
            fontsize=8.2,
            bbox={"boxstyle": "round,pad=0.35", "facecolor": "white", "alpha": 0.85, "edgecolor": "#cccccc"},
        )
    fig.tight_layout()
    p5 = charts_dir / "05_soil_quality_pedotransfer_parity_and_cv.png"
    fig.savefig(p5, dpi=150)
    plt.close(fig)
    generated.append(p5)

    return generated


def train_all_soil_models(
    data_dir: Path,
    out_dir: Path,
    seed: int = 42,
    skip_charts: bool = False,
) -> dict[str, Any]:
    """Run full Model 2 training, evaluation, zero-pickle export, and optional chart generation."""
    t0 = time.perf_counter()
    data_path = Path(data_dir)
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    sg_res = train_sensor_guard(data_dir=data_path, out_dir=out_path, seed=seed)
    sq_res = train_soil_quality(data_dir=data_path, out_dir=out_path, seed=seed)

    sg_prod_row = (
        sg_res["benchmark_df"]
        .loc[sg_res["benchmark_df"]["model"] == "xgboost_noise_robust"]
        .iloc[0]
        .to_dict()
    )
    sq_xgb_rows = (
        sq_res["benchmark_df"]
        .loc[sq_res["benchmark_df"]["model"] == "xgboost"]
        .set_index("task")
        .to_dict(orient="index")
    )

    metadata: dict[str, Any] = {
        "model_version": MODEL_VERSION,
        "seed": int(seed),
        "zero_pickle": True,
        "artifacts": {
            "sensor_guard_xgb": SENSOR_GUARD_XGB_FILENAME,
            "pedotransfer_fc_xgb": PEDOTRANSFER_FC_XGB_FILENAME,
            "pedotransfer_wp_xgb": PEDOTRANSFER_WP_XGB_FILENAME,
            "sqi_field_xgb": SQI_FIELD_XGB_FILENAME,
            "sizes_kb": {
                SENSOR_GUARD_XGB_FILENAME: sg_res["prod_size_kb"],
                **sq_res["artifact_sizes_kb"],
            },
        },
        "sensor_guard": {
            "classes": list(SENSOR_GUARD_CLASSES),
            "feature_cols": list(BATCH_FEATURE_COLS),
            "train_medians": sg_res["train_medians"],
            "production_model": "xgboost_noise_robust",
            "infer_ms_per_req": sg_res["prod_infer_ms"],
            "test_benchmark": sg_prod_row,
            "cv5_summary": sg_res["cv_summary"],
            "feature_importance_gain": sg_res["gain_importance"],
        },
        "soil_quality": {
            "sqi_field_feature_cols": list(FIELD_SOIL_FEATURES),
            "sqi_field_train_medians": sq_res["sqi_field_train_medians"],
            "pedotransfer_feature_cols": list(PEDOTRANSFER_FEATURES),
            "pedotransfer_fc_train_medians": sq_res["pedotransfer_fc_train_medians"],
            "pedotransfer_wp_train_medians": sq_res["pedotransfer_wp_train_medians"],
            "sqi_tier_cutoffs": sq_res["sqi_tier_cutoffs"],
            "sqi_model": sq_res["sqi_model"],
            "pedotransfer_by_texture": sq_res["pedotransfer_by_texture"],
            "infer_ms_per_req": sq_res["infer_ms_per_req"],
            "xgb_benchmark_by_task": sq_xgb_rows,
        },
    }

    meta_path = out_path / METADATA_FILENAME
    meta_path.write_text(
        json.dumps(_sanitize_json(metadata), indent=2, ensure_ascii=False, allow_nan=False),
        encoding="utf-8",
    )

    # Smoke-verify zero-pickle reload immediately after writing artifacts
    _ = SoilModel.from_dir(out_path)

    charts: list[str] = []
    if not skip_charts:
        charts = [str(p) for p in _generate_charts(out_path, sg_res, sq_res)]

    elapsed_s = round(time.perf_counter() - t0, 2)
    return _sanitize_json(
        {
            "model_version": MODEL_VERSION,
            "out_dir": str(out_path),
            "elapsed_s": elapsed_s,
            "metadata_path": str(meta_path),
            "artifacts": metadata["artifacts"],
            "sensor_guard_test": sg_prod_row,
            "sensor_guard_cv5": sg_res["cv_summary"]["mean"],
            "soil_quality_xgb": sq_xgb_rows,
            "charts": charts,
        }
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Train, evaluate, benchmark, and export zero-pickle Model 2 (Sensor Guard + Soil Quality)."
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=_AI_PIPELINE_ROOT / "data" / "processed" / "soil_data",
        help="Directory containing processed Model 2 datasets (default: ai-pipeline/data/processed/soil_data).",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=_AI_PIPELINE_ROOT / "artifacts" / "soil_data",
        help="Directory to write zero-pickle .ubj models, metadata JSON, CSV reports, and charts.",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Deterministic random seed (default: 42).",
    )
    parser.add_argument(
        "--skip-charts",
        action="store_true",
        help="Skip matplotlib PNG chart generation.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    summary = train_all_soil_models(
        data_dir=args.data_dir,
        out_dir=args.out_dir,
        seed=args.seed,
        skip_charts=bool(args.skip_charts),
    )
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
