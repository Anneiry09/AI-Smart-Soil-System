"""
MapSPAM 2020 V2r2 loader & cleaner for Crop SDM v2.0 (Phase 2A).

Reads local global CSVs (Physical Area `A_TA`, Harvested Area `H_TA`, Yield `Y_TA`):
- Extracts clean Tropical Belt Robusta (`rcof`) & Arabica (`coff`) labels strictly OUTSIDE Vietnam
  (excluding `ADM0_NAME == "Viet Nam"` and the VN_CORE bbox to eliminate the known MapSPAM VN coffee artifact).
- Extracts SEA cropping intensity (`CI = H_TA / A_TA`, clipped [0.5, 2.5]) and p99-clipped yield percentile rank
  for 1-1 staple crops (`rice`, `maiz`, `cass`) to enrich CROPGRIDS sample weights.
"""

from __future__ import annotations

from pathlib import Path
from typing import Dict, Tuple

import numpy as np
import pandas as pd
from scipy.spatial import cKDTree

MAPSPAM_STAPLE_MAP: Dict[str, str] = {
    "rice": "rice",
    "maize": "maiz",
    "cassava": "cass",
}


def load_mapspam_coffee_non_vn(
    raw_root: Path,
    tropical_bbox: Tuple[float, float, float, float] = (-115.0, -25.0, 155.0, 30.0),
    vn_bbox: Tuple[float, float, float, float] = (102.0, 8.0, 110.0, 24.0),
    min_phys_area_ha: float = 50.0,
    max_neg_rows: int = 30000,
    seed: int = 42,
) -> pd.DataFrame:
    """Return clean Global Tropical MapSPAM coffee presence/absence cells strictly outside Vietnam.

    Columns returned:
      lon, lat, ADM0_NAME, rcof_area_ha, coff_area_ha, rcof_yield, coff_yield,
      coffee_robusta (1/0/-1), coffee_arabica (1/0/-1), weight_robusta, weight_arabica
    """
    raw_root = Path(raw_root)
    a_path = raw_root / "spam2020V2r2_global_physical_area" / "spam2020V2r2_global_A_TA.csv"
    y_path = raw_root / "spam2020V2r2_global_yield" / "spam2020V2r2_global_Y_TA.csv"
    if not a_path.is_file() or not y_path.is_file():
        raise FileNotFoundError(f"Missing MapSPAM CSVs under {raw_root}")

    df_a = pd.read_csv(a_path, usecols=["grid_code", "x", "y", "ADM0_NAME", "rcof", "coff"])
    df_y = pd.read_csv(y_path, usecols=["grid_code", "rcof", "coff"])
    m = df_a.merge(df_y, on="grid_code", suffixes=("_A", "_Y"))

    min_lo, min_la, max_lo, max_la = tropical_bbox
    vn_min_lo, vn_min_la, vn_max_lo, vn_max_la = vn_bbox

    in_trop = (m["x"] >= min_lo) & (m["x"] <= max_lo) & (m["y"] >= min_la) & (m["y"] <= max_la)
    in_vn = (m["ADM0_NAME"].astype(str) == "Viet Nam") | (
        (m["x"] >= vn_min_lo) & (m["x"] <= vn_max_lo) & (m["y"] >= vn_min_la) & (m["y"] <= vn_max_la)
    )
    mt = m.loc[in_trop & (~in_vn)].copy()

    rcof_a = pd.to_numeric(mt["rcof_A"], errors="coerce").fillna(0.0).to_numpy(dtype=np.float64)
    coff_a = pd.to_numeric(mt["coff_A"], errors="coerce").fillna(0.0).to_numpy(dtype=np.float64)
    rcof_y = pd.to_numeric(mt["rcof_Y"], errors="coerce").fillna(0.0).to_numpy(dtype=np.float64)
    coff_y = pd.to_numeric(mt["coff_Y"], errors="coerce").fillna(0.0).to_numpy(dtype=np.float64)

    is_rob_pos = (rcof_a >= min_phys_area_ha) & (rcof_y > 0.0) & (rcof_a > coff_a)
    is_ara_pos = (coff_a >= min_phys_area_ha) & (coff_y > 0.0) & (coff_a > rcof_a)
    is_pure_neg = (rcof_a < 5.0) & (coff_a < 5.0)

    # Compute area + p99-clipped yield quality weight on positives
    def _pos_weights(area: np.ndarray, yld: np.ndarray, mask: np.ndarray) -> np.ndarray:
        w = np.ones(len(area), dtype=np.float32)
        if np.any(mask):
            a_p = area[mask]
            y_p = yld[mask]
            y_p99 = float(np.percentile(y_p, 99)) if y_p.size > 5 else float(np.max(y_p))
            y_clip = np.clip(y_p, 0.0, max(y_p99, 1.0))
            y_rank = pd.Series(y_clip).rank(pct=True).to_numpy(dtype=np.float64)
            w_p = (1.0 + np.log1p(a_p / 50.0)) * (0.65 + 0.70 * y_rank)
            w[mask] = w_p.astype(np.float32)
        return w

    w_rob = _pos_weights(rcof_a, rcof_y, is_rob_pos)
    w_ara = _pos_weights(coff_a, coff_y, is_ara_pos)

    # Keep all pure Robusta & Arabica positives + spatially stratified negatives
    pos_idx = np.flatnonzero(is_rob_pos | is_ara_pos)
    neg_idx = np.flatnonzero(is_pure_neg)

    rng = np.random.default_rng(seed)
    if len(neg_idx) > max_neg_rows:
        # Stratified sample by 5-deg grid cell for uniform global climatic coverage
        neg_x = mt["x"].to_numpy(dtype=np.float64)[neg_idx]
        neg_y = mt["y"].to_numpy(dtype=np.float64)[neg_idx]
        cell_keys = (np.floor(neg_x / 5.0).astype(np.int64) * 1000 + np.floor(neg_y / 5.0).astype(np.int64))
        uniq_cells, inv = np.unique(cell_keys, return_inverse=True)
        # Proportional + floor per 5-deg block
        counts = np.bincount(inv)
        quotas = np.maximum(1, np.floor(counts * (max_neg_rows / float(len(neg_idx)))).astype(np.int64))
        chosen_neg = []
        for ci in range(len(uniq_cells)):
            members = neg_idx[inv == ci]
            q = min(len(members), int(quotas[ci]))
            chosen_neg.append(rng.choice(members, size=q, replace=False))
        neg_kept = np.concatenate(chosen_neg)
        if len(neg_kept) > max_neg_rows:
            neg_kept = rng.choice(neg_kept, size=max_neg_rows, replace=False)
    else:
        neg_kept = neg_idx

    keep_idx = np.sort(np.concatenate([pos_idx, neg_kept]))
    out = pd.DataFrame(
        {
            "lon": np.round(mt["x"].to_numpy(dtype=np.float64)[keep_idx], 4),
            "lat": np.round(mt["y"].to_numpy(dtype=np.float64)[keep_idx], 4),
            "adm0_name": mt["ADM0_NAME"].astype(str).to_numpy()[keep_idx],
            "rcof_area_ha": rcof_a[keep_idx].astype(np.float32),
            "coff_area_ha": coff_a[keep_idx].astype(np.float32),
            "rcof_yield": rcof_y[keep_idx].astype(np.float32),
            "coff_yield": coff_y[keep_idx].astype(np.float32),
            "coffee_robusta": np.where(
                is_rob_pos[keep_idx], 1, np.where(is_ara_pos[keep_idx] | is_pure_neg[keep_idx], 0, -1)
            ).astype(np.int8),
            "coffee_arabica": np.where(
                is_ara_pos[keep_idx], 1, np.where(is_rob_pos[keep_idx] | is_pure_neg[keep_idx], 0, -1)
            ).astype(np.int8),
            "weight_robusta": w_rob[keep_idx],
            "weight_arabica": w_ara[keep_idx],
        }
    )
    return out.reset_index(drop=True)


def load_mapspam_sea_staple_multipliers(
    raw_root: Path,
    target_lons: np.ndarray,
    target_lats: np.ndarray,
    sea_bbox: Tuple[float, float, float, float] = (92.0, -10.0, 126.0, 26.0),
    max_match_deg: float = 0.09,
) -> Dict[str, np.ndarray]:
    """Match MapSPAM SEA cropping intensity * yield rank onto target (lon, lat) cells (< 10 km).

    Returns dict mapping crop_id ('rice', 'maize', 'cassava') -> float32 multiplier array (default 1.0).
    """
    raw_root = Path(raw_root)
    a_path = raw_root / "spam2020V2r2_global_physical_area" / "spam2020V2r2_global_A_TA.csv"
    h_path = raw_root / "spam2020V2r2_global_harvested_area" / "spam2020V2r2_global_H_TA.csv"
    y_path = raw_root / "spam2020V2r2_global_yield" / "spam2020V2r2_global_Y_TA.csv"
    codes = list(MAPSPAM_STAPLE_MAP.values())

    df_a = pd.read_csv(a_path, usecols=["grid_code", "x", "y", *codes])
    df_h = pd.read_csv(h_path, usecols=["grid_code", *codes])
    df_y = pd.read_csv(y_path, usecols=["grid_code", *codes])

    min_lo, min_la, max_lo, max_la = sea_bbox
    sea_mask = (df_a["x"] >= min_lo - 0.2) & (df_a["x"] <= max_lo + 0.2) & (df_a["y"] >= min_la - 0.2) & (df_a["y"] <= max_la + 0.2)
    m = df_a.loc[sea_mask].merge(df_h, on="grid_code", suffixes=("_A", "_H")).merge(df_y, on="grid_code")

    tree = cKDTree(np.column_stack([m["x"].to_numpy(dtype=np.float64), m["y"].to_numpy(dtype=np.float64)]))
    dists, idxs = tree.query(np.column_stack([target_lons, target_lats]), k=1)
    matched = dists <= max_match_deg

    out: Dict[str, np.ndarray] = {}
    for cid, code in MAPSPAM_STAPLE_MAP.items():
        mult = np.ones(len(target_lons), dtype=np.float32)
        a_arr = pd.to_numeric(m[f"{code}_A"], errors="coerce").fillna(0.0).to_numpy(dtype=np.float64)
        h_arr = pd.to_numeric(m[f"{code}_H"], errors="coerce").fillna(0.0).to_numpy(dtype=np.float64)
        y_arr = pd.to_numeric(m[code], errors="coerce").fillna(0.0).to_numpy(dtype=np.float64)

        valid_sp = (a_arr >= 20.0) & (y_arr > 0.0)
        y_p99 = float(np.percentile(y_arr[valid_sp], 99)) if np.any(valid_sp) else 1.0
        y_clip = np.clip(y_arr, 0.0, max(y_p99, 1.0))
        y_rank = np.zeros_like(y_clip)
        if np.any(valid_sp):
            y_rank[valid_sp] = pd.Series(y_clip[valid_sp]).rank(pct=True).to_numpy(dtype=np.float64)
        ci = np.where(valid_sp, np.clip(h_arr / np.maximum(a_arr, 1.0), 0.75, 2.5), 1.0)
        cell_mult = np.where(valid_sp, np.sqrt(ci) * (0.65 + 0.70 * y_rank), 1.0)

        m_ok = matched & valid_sp[idxs]
        mult[m_ok] = cell_mult[idxs[m_ok]].astype(np.float32)
        out[cid] = mult

    return out
