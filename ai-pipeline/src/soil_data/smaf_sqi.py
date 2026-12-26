"""
Nonlinear Soil Management Assessment Framework (SMAF) Soil Quality Index (SQI).

Implements agronomically grounded nonlinear scoring curves (Andrews et al., 2004;
Karlen et al., 2008) over the 8 core field + SoilGrids features used by Model 2B:
  - ph_h2o      (Optimum-is-Better bell curve: optimal 5.5-7.0, symmetric acid/alkaline decay)
  - ec_dsm      (Less-is-Better after safe threshold: plateau <= 1.0, sharp penalty > 1.5 dS/m)
  - soc_gkg     (More-is-Better logistic saturation tuned for VN/tropical topsoils: 5 -> 35 g/kg)
  - cec_cmolkg  (More-is-Better logistic saturation tuned for VN/tropical topsoils: 5 -> 25 cmol/kg)
  - bdod_gcm3   (Less-is-Better bulk density: optimal 1.0-1.35, compaction penalty > 1.45 g/cm3)
  - clay_pct, sand_pct, silt_pct (Loam-optimum texture balance)

Combined with a smooth Liebig chemical viability gate so severe acidity or salinity
cannot be masked by high organic matter or CEC.
"""

from __future__ import annotations

from typing import Dict, Mapping, Union

import numpy as np

SMAF_FEATURE_COLS = [
    "ph_h2o",
    "ec_dsm",
    "clay_pct",
    "sand_pct",
    "silt_pct",
    "soc_gkg",
    "cec_cmolkg",
    "bdod_gcm3",
]

SMAF_WEIGHTS: Dict[str, float] = {
    "ph_h2o": 0.24,
    "ec_dsm": 0.22,
    "soc_gkg": 0.20,
    "cec_cmolkg": 0.14,
    "bdod_gcm3": 0.10,
    "texture": 0.10,
}


def score_ph_smaf(ph: np.ndarray) -> np.ndarray:
    """Optimum-is-Better bell curve for soil pH (water 1:1).

    Anchors:
      - [5.5, 7.0] -> 1.00
      - 4.5        -> ~0.41 (target 0.35-0.45)
      - 3.7        -> ~0.11 (target 0.10-0.20)
      - 8.2        -> ~0.34 (target 0.30-0.40)
      - 9.0        -> ~0.11 (target ~0.10)
    """
    arr = np.asarray(ph, dtype=np.float64)
    out = np.ones_like(arr, dtype=np.float64)

    acid = arr < 5.5
    if np.any(acid):
        d = np.maximum(0.0, 5.5 - arr[acid])
        out[acid] = 0.05 + 0.95 * np.exp(-0.98 * np.power(d, 1.8))

    alk = arr > 7.0
    if np.any(alk):
        d = np.maximum(0.0, arr[alk] - 7.0)
        out[alk] = 0.05 + 0.95 * np.exp(-0.88 * np.power(d, 1.65))

    return np.clip(out, 0.05, 1.0)


def score_ec_smaf(ec_dsm: np.ndarray) -> np.ndarray:
    """Less-is-Better curve for soil EC (dS/m).

    Anchors:
      - <= 1.00 dS/m -> 1.00 (safe plateau, no bonus above 1.0)
      - 1.50 dS/m    -> 0.80
      - 1.65 dS/m    -> ~0.66 (T07 negative TreeSHAP)
      - 1.85 dS/m    -> ~0.50 (T06 negative TreeSHAP)
      - 2.00 dS/m    -> 0.40
      - 3.20 dS/m    -> ~0.14 (T10B deep negative TreeSHAP)
    """
    arr = np.maximum(0.0, np.asarray(ec_dsm, dtype=np.float64))
    out = np.ones_like(arr, dtype=np.float64)

    mid1 = (arr > 1.0) & (arr <= 1.5)
    if np.any(mid1):
        out[mid1] = 1.0 - 0.20 * ((arr[mid1] - 1.0) / 0.5)

    mid2 = (arr > 1.5) & (arr <= 2.0)
    if np.any(mid2):
        frac = (arr[mid2] - 1.5) / 0.5
        out[mid2] = 0.80 - 0.40 * np.power(frac, 0.85)

    high = arr > 2.0
    if np.any(high):
        out[high] = 0.05 + 0.35 * np.exp(-1.15 * (arr[high] - 2.0))

    return np.clip(out, 0.05, 1.0)


def score_soc_smaf(soc_gkg: np.ndarray) -> np.ndarray:
    """More-is-Better logistic curve for Soil Organic Carbon (g/kg, tropical 5-35 g/kg)."""
    arr = np.clip(np.asarray(soc_gkg, dtype=np.float64), 0.0, 200.0)
    return 1.0 / (1.0 + np.exp(-0.14 * (arr - 18.0)))


def score_cec_smaf(cec_cmolkg: np.ndarray) -> np.ndarray:
    """More-is-Better logistic curve for Cation Exchange Capacity (cmol/kg, 5-25 cmol/kg)."""
    arr = np.clip(np.asarray(cec_cmolkg, dtype=np.float64), 0.0, 150.0)
    return 1.0 / (1.0 + np.exp(-0.20 * (arr - 15.0)))


def score_bdod_smaf(bdod_gcm3: np.ndarray) -> np.ndarray:
    """Optimal 1.0-1.35 g/cm3, compaction penalty above 1.45 g/cm3."""
    arr = np.clip(np.asarray(bdod_gcm3, dtype=np.float64), 0.2, 2.5)
    out = np.ones_like(arr, dtype=np.float64)

    low = arr < 1.0
    if np.any(low):
        out[low] = np.maximum(0.65, 1.0 - 0.50 * (1.0 - arr[low]))

    mild = (arr > 1.35) & (arr <= 1.45)
    if np.any(mild):
        out[mild] = 1.0 - 0.15 * ((arr[mild] - 1.35) / 0.10)

    compact = arr > 1.45
    if np.any(compact):
        out[compact] = np.maximum(0.15, 0.85 * np.exp(-2.5 * (arr[compact] - 1.45)))

    return np.clip(out, 0.15, 1.0)


def score_texture_smaf(
    clay_pct: np.ndarray,
    sand_pct: np.ndarray,
    silt_pct: np.ndarray,
) -> np.ndarray:
    """Loam-optimum texture score; gently penalizes pure sand or heavy clay."""
    clay = np.clip(np.asarray(clay_pct, dtype=np.float64), 0.0, 100.0)
    sand = np.clip(np.asarray(sand_pct, dtype=np.float64), 0.0, 100.0)
    silt = np.clip(np.asarray(silt_pct, dtype=np.float64), 0.0, 100.0)

    total = clay + sand + silt
    scale = np.where(total > 1e-6, 100.0 / np.where(total > 1e-6, total, 1.0), 1.0)
    c = clay * scale
    sa = sand * scale
    si = silt * scale

    sand_pen = np.power(np.maximum(0.0, (sa - 55.0) / 45.0), 1.6) * 0.45
    clay_pen = np.power(np.maximum(0.0, (c - 42.0) / 58.0), 1.5) * 0.38
    silt_pen = np.power(np.maximum(0.0, (si - 70.0) / 30.0), 1.5) * 0.18
    return np.clip(1.0 - sand_pen - clay_pen - silt_pen, 0.45, 1.0)


def compute_smaf_sqi_arrays(
    ph_h2o: np.ndarray,
    ec_dsm: np.ndarray,
    clay_pct: np.ndarray,
    sand_pct: np.ndarray,
    silt_pct: np.ndarray,
    soc_gkg: np.ndarray,
    cec_cmolkg: np.ndarray,
    bdod_gcm3: np.ndarray,
) -> np.ndarray:
    """Compute nonlinear Liebig-SMAF Soil Quality Index on [0, 100]."""
    s_ph = score_ph_smaf(ph_h2o)
    s_ec = score_ec_smaf(ec_dsm)
    s_soc = score_soc_smaf(soc_gkg)
    s_cec = score_cec_smaf(cec_cmolkg)
    s_bd = score_bdod_smaf(bdod_gcm3)
    s_tex = score_texture_smaf(clay_pct, sand_pct, silt_pct)

    w = SMAF_WEIGHTS
    base = (
        w["ph_h2o"] * s_ph
        + w["ec_dsm"] * s_ec
        + w["soc_gkg"] * s_soc
        + w["cec_cmolkg"] * s_cec
        + w["bdod_gcm3"] * s_bd
        + w["texture"] * s_tex
    )
    chem_gate = (0.55 + 0.45 * s_ph) * (0.55 + 0.45 * s_ec)
    return np.clip(100.0 * base * chem_gate, 0.0, 100.0)


def compute_smaf_sqi_from_matrix(X: np.ndarray) -> np.ndarray:
    """Compute SMAF SQI from an (N, 8) feature matrix ordered as SMAF_FEATURE_COLS."""
    arr = np.asarray(X, dtype=np.float64)
    if arr.ndim != 2 or arr.shape[1] != 8:
        raise ValueError(f"Expected (N, 8) matrix, got shape {arr.shape}")
    return compute_smaf_sqi_arrays(
        ph_h2o=arr[:, 0],
        ec_dsm=arr[:, 1],
        clay_pct=arr[:, 2],
        sand_pct=arr[:, 3],
        silt_pct=arr[:, 4],
        soc_gkg=arr[:, 5],
        cec_cmolkg=arr[:, 6],
        bdod_gcm3=arr[:, 7],
    )


def compute_smaf_sqi_row(row: Mapping[str, Union[int, float]]) -> float:
    """Compute scalar SMAF SQI for a single feature dictionary."""
    X = np.array([[float(row[c]) for c in SMAF_FEATURE_COLS]], dtype=np.float64)
    return float(compute_smaf_sqi_from_matrix(X)[0])
