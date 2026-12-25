from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from sklearn.decomposition import PCA

from src.common.spatial_split import split_by_spatial_blocks

DEFAULT_SPLIT_RATIOS: tuple[float, float, float] = (0.70, 0.10, 0.20)
SPLIT_NAMES: tuple[str, str, str] = ("train", "val", "test")

CANONICAL_SQI_FEATURES: tuple[str, ...] = (
    "ph_h2o",
    "ec_dsm",
    "clay_pct",
    "sand_pct",
    "silt_pct",
    "soc_gkg",
    "cec_cmolkg",
    "bdod_gcm3",
    "fc_vol_pct",
    "wp_vol_pct",
)

POSITIVE_FERTILITY_ANCHORS: tuple[str, ...] = (
    "soc_gkg",
    "cec_cmolkg",
    "fc_vol_pct",
)

VAN_BEMMELEN_FACTOR: float = 1.724

CANONICAL_OUTPUT_COLS: tuple[str, ...] = (
    "sample_id",
    "source",
    "group_id",
    "lon",
    "lat",
    "country_name",
    "dataset_id",
    "ph_h2o",
    "ec_ece_dsm",
    "ec_1to25_dsm",
    "ec_sensor_dsm",
    "ec_dsm",
    "clay_pct",
    "sand_pct",
    "silt_pct",
    "usda_texture",
    "soc_gkg",
    "cec_cmolkg",
    "bdod_gcm3",
    "fc_vol_pct",
    "wp_vol_pct",
    "awc_vol_pct",
    "moisture_pct",
    "temp_c",
    "n_mg_kg",
    "p_mg_kg",
    "k_mg_kg",
    "mendeley_sqi_ref",
    "split",
    "sqi_score",
)


def _to_finite_float(val: Any) -> float | None:
    if val is None:
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _clean_id_str(val: Any, fallback: str) -> str:
    if val is None or (isinstance(val, float) and not math.isfinite(val)):
        return fallback
    if pd.isna(val):
        return fallback
    if isinstance(val, (int, np.integer)):
        return str(int(val))
    if isinstance(val, (float, np.floating)):
        fval = float(val)
        return str(int(fval)) if fval.is_integer() else str(fval)
    text = str(val).strip()
    if not text:
        return fallback
    try:
        fval = float(text)
    except ValueError:
        return text
    if math.isfinite(fval) and fval.is_integer():
        return str(int(fval))
    return text


def classify_usda_texture(
    clay_pct: float,
    sand_pct: float,
    silt_pct: float,
    tolerance: float = 5.0,
) -> str:
    """Classify soil texture into the 12 standard USDA classes (lowercase snake_case).

    Returns ``"unknown"`` when any input is non-finite/negative or when
    ``abs((clay_pct + sand_pct + silt_pct) - 100.0) > tolerance``.
    Valid inputs within tolerance are proportionally normalized to sum to 100.0
    before applying the USDA-NRCS soil texture triangle boundaries.
    """
    clay = _to_finite_float(clay_pct)
    sand = _to_finite_float(sand_pct)
    silt = _to_finite_float(silt_pct)
    if clay is None or sand is None or silt is None:
        return "unknown"
    if clay < 0.0 or sand < 0.0 or silt < 0.0:
        return "unknown"

    total = clay + sand + silt
    if total <= 0.0 or abs(total - 100.0) > float(tolerance):
        return "unknown"

    scale = 100.0 / total
    c = clay * scale
    sa = sand * scale
    si = silt * scale

    if c >= 40.0:
        if si >= 40.0:
            return "silty_clay"
        if sa > 45.0:
            return "sandy_clay"
        return "clay"

    if c >= 35.0:
        if sa > 45.0:
            return "sandy_clay"
        if sa > 20.0:
            return "clay_loam"
        return "silty_clay_loam"

    if c >= 27.0:
        if sa > 45.0:
            return "sandy_clay_loam"
        if sa > 20.0:
            return "clay_loam"
        return "silty_clay_loam"

    if c >= 20.0:
        if si >= 50.0:
            return "silt_loam"
        if si >= 28.0:
            return "loam"
        return "sandy_clay_loam"

    if c >= 12.0:
        if si >= 50.0:
            return "silt_loam"
        if si + 2.0 * c < 30.0:
            return "loamy_sand"
        if sa > 52.0:
            return "sandy_loam"
        return "loam"

    if c >= 7.0:
        if si >= 80.0:
            return "silt"
        if si >= 50.0:
            return "silt_loam"
        if si + 1.5 * c < 15.0:
            return "sand"
        if si + 2.0 * c < 30.0:
            return "loamy_sand"
        if sa > 52.0:
            return "sandy_loam"
        return "loam"

    # 0 <= c < 7
    if si >= 80.0:
        return "silt"
    if si >= 50.0:
        return "silt_loam"
    if si + 1.5 * c < 15.0:
        return "sand"
    if si + 2.0 * c < 30.0:
        return "loamy_sand"
    return "sandy_loam"


def _extract_numeric_matrix(df: pd.DataFrame, cols: list[str]) -> np.ndarray:
    mat = np.full((len(df), len(cols)), np.nan, dtype=np.float64)
    for j, col in enumerate(cols):
        if col in df.columns:
            vals = pd.to_numeric(df[col], errors="coerce").to_numpy(
                dtype=np.float64, copy=True
            )
            vals[~np.isfinite(vals)] = np.nan
            mat[:, j] = vals
    return mat


def _pearson_corr_safe(x: np.ndarray, y: np.ndarray) -> float | None:
    valid = np.isfinite(x) & np.isfinite(y)
    if int(np.sum(valid)) < 2:
        return None
    xv = x[valid]
    yv = y[valid]
    x_std = float(np.std(xv))
    y_std = float(np.std(yv))
    if x_std <= 1e-12 or y_std <= 1e-12:
        return None
    return float(np.corrcoef(xv, yv)[0, 1])


def _mean_anchor_correlation(
    scores: np.ndarray,
    anchor_vectors: dict[str, np.ndarray],
) -> float | None:
    corrs: list[float] = []
    for vec in anchor_vectors.values():
        c = _pearson_corr_safe(scores, vec)
        if c is not None and math.isfinite(c):
            corrs.append(c)
    if not corrs:
        return None
    return float(np.mean(corrs))


def fit_data_driven_sqi(
    train_df: pd.DataFrame,
    feature_cols: list[str],
) -> dict[str, Any]:
    """Fit a zero-leakage PCA-based Soil Quality Index (SQI) strictly on ``train_df``.

    Steps (all computed exclusively on ``train_df``):
    1. Per-feature train medians for missing-value imputation.
    2. Train-only z-score standardization (``std = 1.0`` fallback when zero variance).
    3. PCA retaining components with eigenvalue ``>= 1.0`` (Kaiser criterion; at least 1 PC).
    4. Variance-explained PC weights and normalized weighted ``|loadings|`` feature weights.
    5. Train-only positive-fertility sign alignment using available anchors
       (``soc_gkg``, ``cec_cmolkg``, ``fc_vol_pct``) with a deterministic fallback.
    6. Empirical 101-knot train quantile grid (``0%..100%``) for bounded ``[0, 100]`` scoring.

    Returns a strictly JSON-serializable parameter dictionary.
    """
    if train_df is None or len(train_df) == 0:
        raise ValueError("train_df must be non-empty to fit data-driven SQI.")
    if not feature_cols:
        raise ValueError("feature_cols must be non-empty.")

    missing_cols = [c for c in feature_cols if c not in train_df.columns]
    if missing_cols:
        raise KeyError(f"feature_cols missing from train_df: {missing_cols}")

    raw_all = _extract_numeric_matrix(train_df, list(feature_cols))
    active_indices = [
        j for j in range(len(feature_cols)) if np.any(np.isfinite(raw_all[:, j]))
    ]
    if not active_indices:
        raise ValueError("No finite numeric values found in any requested feature_cols.")

    active_cols = [str(feature_cols[j]) for j in active_indices]
    X_raw = raw_all[:, active_indices]
    n_samples, n_features = X_raw.shape

    medians = np.nanmedian(X_raw, axis=0)
    X_imp = np.where(np.isfinite(X_raw), X_raw, medians[np.newaxis, :])

    means = np.mean(X_imp, axis=0)
    stds_raw = np.std(X_imp, axis=0, ddof=0)
    stds = np.where(np.isfinite(stds_raw) & (stds_raw > 1e-12), stds_raw, 1.0)
    Z = (X_imp - means[np.newaxis, :]) / stds[np.newaxis, :]

    # Prepare train-only positive-fertility anchor vectors for deterministic sign alignment
    anchor_vectors: dict[str, np.ndarray] = {}
    for anchor in POSITIVE_FERTILITY_ANCHORS:
        if anchor in active_cols:
            col_idx = active_cols.index(anchor)
            vec = X_imp[:, col_idx]
            if float(np.std(vec)) > 1e-12:
                anchor_vectors[anchor] = vec
        elif anchor in train_df.columns:
            vec = pd.to_numeric(train_df[anchor], errors="coerce").to_numpy(
                dtype=np.float64, copy=True
            )
            vec[~np.isfinite(vec)] = np.nan
            if np.any(np.isfinite(vec)) and float(np.nanstd(vec)) > 1e-12:
                anchor_vectors[anchor] = vec

    has_variance = bool(n_samples >= 2 and np.any(np.var(Z, axis=0) > 1e-12))
    if has_variance:
        pca = PCA()
        pca.fit(Z)
        eigenvalues = np.asarray(pca.explained_variance_, dtype=np.float64)
        evr = np.asarray(pca.explained_variance_ratio_, dtype=np.float64)
        retained_mask = eigenvalues >= 1.0
        n_retained = int(np.sum(retained_mask))
        if n_retained < 1:
            n_retained = 1

        retained_eigs = eigenvalues[:n_retained]
        retained_evr = evr[:n_retained]
        evr_sum = float(np.sum(retained_evr))
        if evr_sum > 1e-12:
            pc_weights = retained_evr / evr_sum
        else:
            pc_weights = np.full(n_retained, 1.0 / n_retained, dtype=np.float64)

        components = np.asarray(pca.components_[:n_retained, :], dtype=np.float64)

        # Standard MDS/PCA-SQI feature weights from |loadings| weighted by retained PC variance
        abs_weighted = pc_weights @ np.abs(components)
        abs_sum = float(np.sum(abs_weighted))
        if abs_sum > 1e-12:
            feature_weights_arr = abs_weighted / abs_sum
        else:
            feature_weights_arr = np.full(n_features, 1.0 / n_features, dtype=np.float64)

        # Sign-align each retained PC using train-only positive-fertility anchors
        signed_components = np.empty_like(components)
        for k_idx in range(n_retained):
            comp = components[k_idx]
            pc_scores = Z @ comp
            corr = _mean_anchor_correlation(pc_scores, anchor_vectors)
            if corr is not None:
                sign = -1.0 if corr < 0.0 else 1.0
            else:
                max_idx = int(np.argmax(np.abs(comp)))
                sign = -1.0 if comp[max_idx] < 0.0 else 1.0
            signed_components[k_idx] = sign * comp

        composite_weights = pc_weights @ signed_components
        if float(np.linalg.norm(composite_weights)) <= 1e-12:
            composite_weights = feature_weights_arr.copy()

        raw_scores = Z @ composite_weights
        overall_corr = _mean_anchor_correlation(raw_scores, anchor_vectors)
        if overall_corr is not None and overall_corr < 0.0:
            composite_weights = -composite_weights
            raw_scores = -raw_scores
    else:
        n_retained = 1
        retained_eigs = np.array([0.0], dtype=np.float64)
        retained_evr = np.array([1.0], dtype=np.float64)
        pc_weights = np.array([1.0], dtype=np.float64)
        feature_weights_arr = np.full(n_features, 1.0 / n_features, dtype=np.float64)
        composite_weights = feature_weights_arr.copy()
        raw_scores = np.zeros(n_samples, dtype=np.float64)

    quantile_probs = np.linspace(0.0, 1.0, 101)
    quantile_values = np.quantile(raw_scores, quantile_probs)

    return {
        "method": "pca_kaiser_empirical_quantile",
        "feature_cols": active_cols,
        "n_train_samples": int(n_samples),
        "n_components_retained": int(n_retained),
        "eigenvalues": [float(v) for v in retained_eigs],
        "explained_variance_ratio": [float(v) for v in retained_evr],
        "pc_weights": [float(v) for v in pc_weights],
        "feature_weights": {
            col: float(w) for col, w in zip(active_cols, feature_weights_arr)
        },
        "composite_weights": [float(v) for v in composite_weights],
        "sign_alignment_anchors": sorted(anchor_vectors.keys()),
        "train_medians": {col: float(m) for col, m in zip(active_cols, medians)},
        "train_means": {col: float(m) for col, m in zip(active_cols, means)},
        "train_stds": {col: float(s) for col, s in zip(active_cols, stds)},
        "quantile_probs": [float(p) for p in quantile_probs],
        "quantile_values": [float(v) for v in quantile_values],
        "train_raw_min": float(np.min(raw_scores)),
        "train_raw_max": float(np.max(raw_scores)),
    }


def transform_data_driven_sqi(
    df: pd.DataFrame,
    sqi_model: dict[str, Any],
) -> np.ndarray:
    """Transform any DataFrame into bounded ``[0.0, 100.0]`` SQI scores using train-only params."""
    if len(df) == 0:
        return np.empty(0, dtype=np.float64)

    feature_cols: list[str] = list(sqi_model["feature_cols"])
    medians = np.array(
        [float(sqi_model["train_medians"][c]) for c in feature_cols], dtype=np.float64
    )
    means = np.array(
        [float(sqi_model["train_means"][c]) for c in feature_cols], dtype=np.float64
    )
    stds = np.array(
        [float(sqi_model["train_stds"][c]) for c in feature_cols], dtype=np.float64
    )
    stds = np.where(np.isfinite(stds) & (stds > 1e-12), stds, 1.0)
    composite_weights = np.asarray(sqi_model["composite_weights"], dtype=np.float64)

    X_raw = _extract_numeric_matrix(df, feature_cols)
    X_imp = np.where(np.isfinite(X_raw), X_raw, medians[np.newaxis, :])
    Z = (X_imp - means[np.newaxis, :]) / stds[np.newaxis, :]
    raw_scores = Z @ composite_weights

    q_probs = np.asarray(sqi_model["quantile_probs"], dtype=np.float64)
    q_vals = np.asarray(sqi_model["quantile_values"], dtype=np.float64)
    if q_vals.size == 0 or float(q_vals[-1] - q_vals[0]) <= 1e-12:
        return np.full(len(df), 50.0, dtype=np.float64)

    p_right = np.interp(raw_scores, q_vals, q_probs)
    p_left = np.interp(-raw_scores, -q_vals[::-1], q_probs[::-1])
    scores = 0.5 * (p_left + p_right) * 100.0
    scores = np.where(np.isfinite(scores), scores, 50.0)
    return np.clip(scores, 0.0, 100.0)


def _read_excel_sheet(path: Path, preferred_sheet: str) -> pd.DataFrame:
    with pd.ExcelFile(path, engine="openpyxl") as xls:
        sheet_names = list(xls.sheet_names)
        chosen: str | int = 0
        for name in sheet_names:
            if name == preferred_sheet or name.strip().lower() == preferred_sheet.strip().lower():
                chosen = name
                break
        df = pd.read_excel(xls, sheet_name=chosen)
    df.columns = [str(c).strip() for c in df.columns]
    return df


def _empty_canonical_frame(n_rows: int) -> pd.DataFrame:
    data: dict[str, Any] = {}
    string_cols = {"sample_id", "source", "group_id", "country_name", "dataset_id", "usda_texture", "split"}
    for col in CANONICAL_OUTPUT_COLS:
        if col in string_cols:
            data[col] = pd.Series([None] * n_rows, dtype=object)
        else:
            data[col] = np.full(n_rows, np.nan, dtype=np.float64)
    return pd.DataFrame(data)


def _series_num(df: pd.DataFrame, col: str) -> np.ndarray:
    if col not in df.columns:
        return np.full(len(df), np.nan, dtype=np.float64)
    vals = pd.to_numeric(df[col], errors="coerce").to_numpy(
        dtype=np.float64, copy=True
    )
    vals[~np.isfinite(vals)] = np.nan
    return vals


def _harmonize_wosis(wosis_df: pd.DataFrame | None) -> pd.DataFrame:
    if wosis_df is None or len(wosis_df) == 0:
        return _empty_canonical_frame(0)

    src = wosis_df.reset_index(drop=True)
    n = len(src)
    out = _empty_canonical_frame(n)

    profile_ids = [
        _clean_id_str(
            src["profile_id"].iloc[i] if "profile_id" in src.columns else None,
            fallback=f"row_{i}",
        )
        for i in range(n)
    ]
    out["sample_id"] = [f"wosis_{pid}" for pid in profile_ids]
    out["source"] = "wosis"
    out["group_id"] = [f"wosis_{pid}" for pid in profile_ids]
    out["lon"] = _series_num(src, "lon")
    out["lat"] = _series_num(src, "lat")
    if "country_name" in src.columns:
        out["country_name"] = src["country_name"].astype(object)
    if "dataset_id" in src.columns:
        out["dataset_id"] = src["dataset_id"].astype(object)

    out["ph_h2o"] = _series_num(src, "ph_h2o")
    out["ec_ece_dsm"] = _series_num(src, "ec_ece_dsm")
    out["ec_1to25_dsm"] = _series_num(src, "ec_1to25_dsm")
    out["clay_pct"] = _series_num(src, "clay_pct")
    out["sand_pct"] = _series_num(src, "sand_pct")
    out["silt_pct"] = _series_num(src, "silt_pct")
    out["soc_gkg"] = _series_num(src, "soc_gkg")
    out["cec_cmolkg"] = _series_num(src, "cec_cmolkg")
    out["bdod_gcm3"] = _series_num(src, "bdod_gcm3")
    out["fc_vol_pct"] = _series_num(src, "fc_vol_pct")
    out["wp_vol_pct"] = _series_num(src, "wp_vol_pct")
    return out


def _harmonize_grevena_lab(mendeley_dir: Path | None) -> pd.DataFrame:
    if mendeley_dir is None:
        return _empty_canonical_frame(0)
    excel_path = Path(mendeley_dir) / "grevena_lab" / "SOIL DATA GR.xlsx"
    if not excel_path.is_file():
        return _empty_canonical_frame(0)

    src = _read_excel_sheet(excel_path, preferred_sheet="SOIL DATA")
    src = src.dropna(how="all").reset_index(drop=True)
    n = len(src)
    if n == 0:
        return _empty_canonical_frame(0)

    out = _empty_canonical_frame(n)
    ids = [
        _clean_id_str(
            src["ID"].iloc[i] if "ID" in src.columns else None,
            fallback=str(i + 1),
        )
        for i in range(n)
    ]
    out["sample_id"] = [f"grevena_lab_{gid}" for gid in ids]
    out["source"] = "grevena_lab"
    out["group_id"] = [f"grevena_lab_{gid}" for gid in ids]
    out["country_name"] = "Greece"
    out["dataset_id"] = "grevena_lab"

    out["ph_h2o"] = _series_num(src, "pH")
    out["ec_ece_dsm"] = _series_num(src, "EC mS/cm")  # 1 mS/cm == 1 dS/m
    out["clay_pct"] = _series_num(src, "Clay %")
    out["sand_pct"] = _series_num(src, "Sand %")
    out["silt_pct"] = _series_num(src, "Silt %")
    om_pct = _series_num(src, "O.M. %")
    out["soc_gkg"] = (om_pct / VAN_BEMMELEN_FACTOR) * 10.0
    out["n_mg_kg"] = _series_num(src, "N_NO3 ppm")
    out["p_mg_kg"] = _series_num(src, "P ppm")
    out["k_mg_kg"] = _series_num(src, "K ppm")
    return out


def _harmonize_mendeley_sqi(mendeley_dir: Path | None) -> pd.DataFrame:
    if mendeley_dir is None:
        return _empty_canonical_frame(0)
    excel_path = Path(mendeley_dir) / "soil_sensor_sqi" / "Soil_Dataset.xlsx"
    if not excel_path.is_file():
        return _empty_canonical_frame(0)

    src = _read_excel_sheet(excel_path, preferred_sheet="Soil_Dataset")
    src = src.dropna(how="all").reset_index(drop=True)
    n = len(src)
    if n == 0:
        return _empty_canonical_frame(0)

    out = _empty_canonical_frame(n)
    descs = [
        _clean_id_str(
            src["Description"].iloc[i] if "Description" in src.columns else None,
            fallback=f"row_{i}",
        )
        for i in range(n)
    ]
    out["sample_id"] = [f"mendeley_sqi_{i}" for i in range(n)]
    out["source"] = "mendeley_sqi"
    out["group_id"] = [f"mendeley_sqi_{desc}" for desc in descs]
    out["dataset_id"] = "mendeley_sqi"

    ec_dsm = _series_num(src, "conductivity(us/cm)") / 1000.0
    out["ec_sensor_dsm"] = ec_dsm
    out["ph_h2o"] = _series_num(src, "PH")
    out["moisture_pct"] = _series_num(src, "humidity(%)")
    out["temp_c"] = _series_num(src, "Temperature (℃)")
    out["n_mg_kg"] = _series_num(src, "N(mg/kg)")
    out["p_mg_kg"] = _series_num(src, "P(mg/kg)")
    out["k_mg_kg"] = _series_num(src, "K(mg/kg)")
    out["mendeley_sqi_ref"] = _series_num(src, "SQI")
    return out


def _summarize_metric(values: np.ndarray) -> dict[str, Any]:
    finite = values[np.isfinite(values)]
    n = int(finite.size)
    if n == 0:
        return {"n": 0, "median": None, "q25": None, "q75": None, "iqr": None}
    q25, med, q75 = np.quantile(finite, [0.25, 0.50, 0.75])
    return {
        "n": n,
        "median": float(med),
        "q25": float(q25),
        "q75": float(q75),
        "iqr": float(q75 - q25),
    }


def _compute_pedotransfer_by_texture(df: pd.DataFrame) -> dict[str, dict[str, Any]]:
    """Compute empirical FC/WP/AWC benchmarks strictly from train-split WoSIS rows."""
    wosis_all = df[(df["source"] == "wosis") & (df["usda_texture"] != "unknown")]
    wosis_train = wosis_all[wosis_all["split"] == "train"]

    benchmarks: dict[str, dict[str, Any]] = {}
    for tex in sorted(wosis_train["usda_texture"].unique()):
        sub_train = wosis_train[wosis_train["usda_texture"] == tex]
        fc_stats = _summarize_metric(sub_train["fc_vol_pct"].to_numpy(dtype=np.float64))
        wp_stats = _summarize_metric(sub_train["wp_vol_pct"].to_numpy(dtype=np.float64))
        awc_stats = _summarize_metric(sub_train["awc_vol_pct"].to_numpy(dtype=np.float64))
        if fc_stats["n"] == 0 and wp_stats["n"] == 0:
            continue
        n_all = int((wosis_all["usda_texture"] == tex).sum())
        benchmarks[str(tex)] = {
            "n_train_total": int(len(sub_train)),
            "n_all_splits_total": n_all,
            "fc_vol_pct": fc_stats,
            "wp_vol_pct": wp_stats,
            "awc_vol_pct": awc_stats,
        }
    return benchmarks


def build_soil_quality_dataset(
    wosis_df: pd.DataFrame,
    mendeley_dir: Path | None,
    out_dir: Path,
    block_deg: float = 2.0,
    ratios: tuple[float, float, float] = DEFAULT_SPLIT_RATIOS,
    seed: int = 42,
    include_mendeley_sqi: bool = False,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Harmonize real lab soil datasets (WoSIS + Grevena Lab), split spatially, fit train-only PCA SQI, and emit artifacts."""
    frames = [
        _harmonize_wosis(wosis_df),
        _harmonize_grevena_lab(mendeley_dir),
    ]
    if include_mendeley_sqi:
        frames.append(_harmonize_mendeley_sqi(mendeley_dir))
    non_empty = [f for f in frames if len(f) > 0]
    if not non_empty:
        raise ValueError("No soil quality records available from WoSIS or Mendeley sources.")

    df = pd.concat(non_empty, ignore_index=True)

    # Harmonize EC (prefer saturated-paste ECe, then 1:2.5 EC, then sensor EC)
    ec_ece = df["ec_ece_dsm"].to_numpy(dtype=np.float64)
    ec_125 = df["ec_1to25_dsm"].to_numpy(dtype=np.float64)
    ec_sen = df["ec_sensor_dsm"].to_numpy(dtype=np.float64)
    df["ec_dsm"] = np.where(
        np.isfinite(ec_ece),
        ec_ece,
        np.where(np.isfinite(ec_125), ec_125, ec_sen),
    )

    # Compute physically valid AWC = FC - WP (vol %)
    fc = df["fc_vol_pct"].to_numpy(dtype=np.float64)
    wp = df["wp_vol_pct"].to_numpy(dtype=np.float64)
    valid_awc = np.isfinite(fc) & np.isfinite(wp) & (fc >= wp)
    df["awc_vol_pct"] = np.where(valid_awc, fc - wp, np.nan)

    # Classify USDA texture & collect sum validation stats
    clay_arr = df["clay_pct"].to_numpy(dtype=np.float64)
    sand_arr = df["sand_pct"].to_numpy(dtype=np.float64)
    silt_arr = df["silt_pct"].to_numpy(dtype=np.float64)

    textures = [
        classify_usda_texture(c, sa, si)
        for c, sa, si in zip(clay_arr, sand_arr, silt_arr)
    ]
    df["usda_texture"] = pd.Series(textures, index=df.index, dtype=object)

    has_all_3 = np.isfinite(clay_arr) & np.isfinite(sand_arr) & np.isfinite(silt_arr)
    is_valid_tex = (df["usda_texture"] != "unknown").to_numpy(dtype=bool)
    texture_valid_count = int(np.sum(is_valid_tex))
    texture_invalid_sum_count = int(np.sum(has_all_3 & ~is_valid_tex))
    texture_missing_count = int(np.sum(~has_all_3))

    # Spatial block split (zero block/group overlap, synced with Model 1)
    splits, spatial_audit = split_by_spatial_blocks(
        df=df,
        label_cols=None,
        block_deg=block_deg,
        ratios=ratios,
        seed=seed,
        lon_col="lon",
        lat_col="lat",
        fallback_group_col="group_id",
    )
    if not spatial_audit["zero_block_overlap"]:
        raise RuntimeError("Spatial/group block leakage detected across splits!")
    df["split"] = splits

    # Empirical pedotransfer benchmarks strictly on train WoSIS observations
    pedotransfer_by_texture = _compute_pedotransfer_by_texture(df)

    # Fit data-driven PCA SQI strictly on train split
    train_df = df[df["split"] == "train"]
    if len(train_df) == 0:
        raise RuntimeError("Spatial split produced zero train rows; cannot fit SQI.")

    available_sqi_features = [
        col
        for col in CANONICAL_SQI_FEATURES
        if col in train_df.columns
        and np.any(np.isfinite(pd.to_numeric(train_df[col], errors="coerce").to_numpy(dtype=np.float64)))
    ]
    sqi_model = fit_data_driven_sqi(train_df, available_sqi_features)
    df["sqi_score"] = transform_data_driven_sqi(df, sqi_model)

    df = df[list(CANONICAL_OUTPUT_COLS)]

    # Build audit summary
    source_counts = {str(k): int(v) for k, v in df["source"].value_counts().items()}
    split_counts = {s: int((df["split"] == s).sum()) for s in SPLIT_NAMES}
    source_by_split = {
        src_name: {
            s: int(((df["source"] == src_name) & (df["split"] == s)).sum())
            for s in SPLIT_NAMES
        }
        for src_name in sorted(source_counts.keys())
    }
    texture_distribution = {
        str(k): int(v) for k, v in df["usda_texture"].value_counts().items()
    }

    sqi_summary_by_split: dict[str, dict[str, Any]] = {}
    for s in SPLIT_NAMES:
        vals = df.loc[df["split"] == s, "sqi_score"].to_numpy(dtype=np.float64)
        vals = vals[np.isfinite(vals)]
        if vals.size == 0:
            sqi_summary_by_split[s] = {
                "n": 0,
                "min": None,
                "median": None,
                "mean": None,
                "max": None,
            }
        else:
            sqi_summary_by_split[s] = {
                "n": int(vals.size),
                "min": float(np.min(vals)),
                "median": float(np.median(vals)),
                "mean": float(np.mean(vals)),
                "max": float(np.max(vals)),
            }

    audit: dict[str, Any] = {
        "seed": int(seed),
        "block_deg": float(block_deg),
        "ratios": [float(r) for r in ratios],
        "n_rows_total": int(len(df)),
        "source_counts": source_counts,
        "split_counts": split_counts,
        "source_by_split": source_by_split,
        "zero_block_overlap": bool(spatial_audit["zero_block_overlap"]),
        "spatial_split_audit": spatial_audit,
        "texture_valid_count": texture_valid_count,
        "texture_invalid_sum_count": texture_invalid_sum_count,
        "texture_missing_count": texture_missing_count,
        "texture_distribution": texture_distribution,
        "pedotransfer_by_texture": pedotransfer_by_texture,
        "sqi_feature_cols": list(sqi_model["feature_cols"]),
        "sqi_n_components_retained": int(sqi_model["n_components_retained"]),
        "sqi_summary_by_split": sqi_summary_by_split,
    }

    sqi_params_payload = {
        "sqi_model": sqi_model,
        "pedotransfer_by_texture": pedotransfer_by_texture,
    }

    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    df.to_csv(out_path / "soil_quality_real_dataset.csv", index=False)
    (out_path / "sqi_pca_params.json").write_text(
        json.dumps(sqi_params_payload, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    (out_path / "soil_quality_audit.json").write_text(
        json.dumps(audit, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return df, audit
