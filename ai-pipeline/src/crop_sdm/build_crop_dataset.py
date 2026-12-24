from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from src.common.spatial_split import assign_spatial_blocks, split_by_spatial_blocks
from src.crop_sdm.fetch_soilgrids import (
    ENV_FEATURE_COLS,
    sample_environment_features,
    sample_environment_features_multi_tile,
)

PIPELINE_VERSION = "real-data-crop-sdm-v1.1"
GRID_DEG = 0.05
DEFAULT_SPLIT_RATIOS: tuple[float, float, float] = (0.70, 0.10, 0.20)

DATA_SOURCES_METADATA: dict[str, dict[str, str]] = {
    "cropgrids": {
        "name": "CROPGRIDS v1.08",
        "citation": "Tang, F.H.M. et al. (2024). CROPGRIDS: a global geo-referenced dataset of 173 crops. Scientific Data, 11, 413.",
        "doi": "10.6084/m9.figshare.22491997",
        "url": "https://figshare.com/articles/dataset/CROPGRIDS/22491997",
    },
    "gbif": {
        "name": "GBIF Occurrence API v1",
        "citation": "GBIF.org Global Biodiversity Information Facility Occurrence Download via REST API v1.",
        "url": "https://api.gbif.org/v1",
    },
    "soilgrids": {
        "name": "ISRIC SoilGrids v2.0 (0-15cm depth-weighted)",
        "citation": "Poggio, L. et al. (2021). SoilGrids 2.0: producing soil information for the globe with quantified spatial uncertainty. SOIL, 7, 217-240.",
        "url": "https://maps.isric.org/mapserv",
    },
    "worldclim": {
        "name": "WorldClim v2.1 (Bioclimatic + Elevation)",
        "citation": "Fick, S.E. & Hijmans, R.J. (2017). WorldClim 2: new 1-km spatial resolution climate surfaces for global land areas. International Journal of Climatology, 37(12), 4302-4315.",
        "url": "https://geodata.ucdavis.edu/climate/worldclim/2_1/base",
    },
}


def _in_bbox_mask(
    lons: np.ndarray,
    lats: np.ndarray,
    bbox: tuple[float, float, float, float],
) -> np.ndarray:
    min_lon, min_lat, max_lon, max_lat = bbox
    return (
        (lons >= min_lon)
        & (lons <= max_lon)
        & (lats >= min_lat)
        & (lats <= max_lat)
    )


def _subsample_cropgrids(
    cg_df: pd.DataFrame,
    max_rows: int,
    vn_bbox: tuple[float, float, float, float],
    block_deg: float,
    rng: np.random.Generator,
) -> pd.DataFrame:
    if len(cg_df) <= max_rows:
        return cg_df

    in_vn = _in_bbox_mask(
        cg_df["cell_lon"].to_numpy(dtype=np.float64),
        cg_df["cell_lat"].to_numpy(dtype=np.float64),
        vn_bbox,
    )
    vn_df = cg_df.loc[in_vn]
    sea_df = cg_df.loc[~in_vn]

    remaining_quota = max_rows - len(vn_df)
    if remaining_quota <= 0:
        return vn_df.reset_index(drop=True)
    if len(sea_df) <= remaining_quota:
        return cg_df.reset_index(drop=True)

    blocks = assign_spatial_blocks(
        sea_df["cell_lon"].to_numpy(dtype=np.float64),
        sea_df["cell_lat"].to_numpy(dtype=np.float64),
        block_deg=block_deg,
    )
    block_to_positions: dict[str, list[int]] = {}
    for pos, blk in enumerate(blocks):
        block_to_positions.setdefault(str(blk), []).append(pos)

    sorted_blocks = sorted(block_to_positions.keys())
    total_sea = len(sea_df)
    exact_quotas = {
        blk: (len(block_to_positions[blk]) * remaining_quota) / total_sea
        for blk in sorted_blocks
    }
    quotas = {blk: int(math.floor(exact_quotas[blk])) for blk in sorted_blocks}
    remainder = remaining_quota - sum(quotas.values())

    if remainder > 0:
        ranked = sorted(
            sorted_blocks,
            key=lambda b: (exact_quotas[b] - quotas[b], len(block_to_positions[b]), b),
            reverse=True,
        )
        for blk in ranked:
            if remainder <= 0:
                break
            if quotas[blk] < len(block_to_positions[blk]):
                quotas[blk] += 1
                remainder -= 1

    chosen_positions: list[int] = []
    for blk in sorted_blocks:
        q = quotas[blk]
        if q <= 0:
            continue
        positions = np.asarray(block_to_positions[blk], dtype=np.int64)
        if q >= len(positions):
            chosen_positions.extend(positions.tolist())
        else:
            picked = rng.choice(positions, size=q, replace=False)
            chosen_positions.extend(picked.tolist())

    chosen_positions.sort()
    sea_sampled = sea_df.iloc[chosen_positions]
    return pd.concat([vn_df, sea_sampled], ignore_index=True)


def _sample_background_cells(
    bbox: tuple[float, float, float, float],
    n_background: int,
    existing_cells: set[tuple[float, float]],
    rng: np.random.Generator,
    grid_deg: float = GRID_DEG,
    exclude_bbox: tuple[float, float, float, float] | None = None,
) -> list[tuple[float, float]]:
    if n_background <= 0:
        return []

    min_lon, min_lat, max_lon, max_lat = bbox
    half = grid_deg / 2.0
    ix_min = math.ceil((min_lon - half) / grid_deg - 1e-9)
    ix_max = math.floor((max_lon - half) / grid_deg + 1e-9)
    iy_min = math.ceil((min_lat - half) / grid_deg - 1e-9)
    iy_max = math.floor((max_lat - half) / grid_deg + 1e-9)

    lon_centers = np.round(
        np.arange(ix_min, ix_max + 1, dtype=np.float64) * grid_deg + half, 4
    )
    lat_centers = np.round(
        np.arange(iy_min, iy_max + 1, dtype=np.float64) * grid_deg + half, 4
    )
    lon_centers = lon_centers[(lon_centers >= min_lon) & (lon_centers <= max_lon)]
    lat_centers = lat_centers[(lat_centers >= min_lat) & (lat_centers <= max_lat)]

    n_lon = len(lon_centers)
    n_lat = len(lat_centers)
    total_cells = n_lon * n_lat
    if total_cells == 0:
        return []

    def _is_excluded(lo: float, la: float) -> bool:
        if exclude_bbox is None:
            return False
        e_min_lo, e_min_la, e_max_lo, e_max_la = exclude_bbox
        return e_min_lo <= lo <= e_max_lo and e_min_la <= la <= e_max_la

    if total_cells <= max(n_background * 4, 50_000):
        avail = [
            (float(lo), float(la))
            for lo in lon_centers
            for la in lat_centers
            if (float(lo), float(la)) not in existing_cells
            and not _is_excluded(float(lo), float(la))
        ]
        if len(avail) <= n_background:
            return avail
        idx = rng.choice(len(avail), size=n_background, replace=False)
        return [avail[int(i)] for i in idx]

    chosen: list[tuple[float, float]] = []
    chosen_set: set[tuple[float, float]] = set()
    batch_size = max(n_background * 2, 1024)
    for _ in range(30):
        if len(chosen) >= n_background:
            break
        lo_idx = rng.integers(0, n_lon, size=batch_size)
        la_idx = rng.integers(0, n_lat, size=batch_size)
        for i_lo, i_la in zip(lo_idx, la_idx):
            lo_v = float(lon_centers[int(i_lo)])
            la_v = float(lat_centers[int(i_la)])
            pair = (lo_v, la_v)
            if (
                pair not in existing_cells
                and pair not in chosen_set
                and not _is_excluded(lo_v, la_v)
            ):
                chosen_set.add(pair)
                chosen.append(pair)
                if len(chosen) >= n_background:
                    break

    return chosen


def _sample_valid_tropical_background(
    n_target: int,
    sea_bbox: tuple[float, float, float, float],
    tropical_bbox: tuple[float, float, float, float],
    tile_bboxes: dict[str, tuple[float, float, float, float]] | None,
    existing_cells: set[tuple[float, float]],
    worldclim_tifs: dict[str, Path],
    sea_soilgrids_tifs: dict[str, Path],
    tropical_soilgrids_tiles: dict[str, dict[str, Path]] | None,
    tropical_worldclim_tifs: dict[str, Path] | None,
    rng: np.random.Generator,
) -> list[tuple[float, float]]:
    if n_target <= 0:
        return []

    sample_bboxes = (
        [tuple(float(v) for v in b) for b in tile_bboxes.values()]
        if tile_bboxes
        else [tropical_bbox]
    )
    areas = np.array(
        [max(1e-6, (b[2] - b[0]) * (b[3] - b[1])) for b in sample_bboxes],
        dtype=np.float64,
    )
    weights = areas / areas.sum()

    valid_chosen: list[tuple[float, float]] = []
    tried_cells: set[tuple[float, float]] = set(existing_cells)

    for attempt in range(5):
        remaining = n_target - len(valid_chosen)
        if remaining <= 0:
            break
        oversample = max(int(remaining * (3.5 if attempt == 0 else 5.0)), 256)
        candidates: list[tuple[float, float]] = []
        for tb, w in zip(sample_bboxes, weights):
            quota = max(1, int(math.ceil(oversample * float(w))))
            cand = _sample_background_cells(
                bbox=tb,
                n_background=quota,
                existing_cells=tried_cells,
                rng=rng,
                grid_deg=GRID_DEG,
                exclude_bbox=sea_bbox,
            )
            tried_cells.update(cand)
            candidates.extend(cand)

        if not candidates:
            break

        c_lons = np.array([p[0] for p in candidates], dtype=np.float64)
        c_lats = np.array([p[1] for p in candidates], dtype=np.float64)
        env = sample_environment_features_multi_tile(
            lons=c_lons,
            lats=c_lats,
            worldclim_tifs=worldclim_tifs,
            sea_soilgrids_tifs=sea_soilgrids_tifs,
            tropical_soilgrids_tiles=tropical_soilgrids_tiles,
            sea_bbox=sea_bbox,
            tropical_worldclim_tifs=tropical_worldclim_tifs,
        )
        ok = (
            env["soil_ph"].notna() & env["bio1"].notna() & env["bio12"].notna()
        ).to_numpy(dtype=bool)
        ok_idx = np.flatnonzero(ok)
        if ok_idx.size > 0:
            if ok_idx.size > remaining:
                ok_idx = rng.choice(ok_idx, size=remaining, replace=False)
            for idx in ok_idx:
                valid_chosen.append(candidates[int(idx)])

    return valid_chosen[:n_target]


def build_crop_sdm_dataset(
    cropgrids_df: pd.DataFrame,
    gbif_df: pd.DataFrame,
    worldclim_tifs: dict[str, Path],
    soilgrids_tifs: dict[str, Path],
    crops_cfg: list[dict[str, Any]],
    bbox: tuple[float, float, float, float],
    out_dir: Path,
    vn_bbox: tuple[float, float, float, float] = (102.0, 8.0, 110.0, 24.0),
    n_background: int = 8000,
    max_cropgrids_rows: int | None = None,
    block_deg: float = 2.0,
    seed: int = 42,
    split_ratios: tuple[float, float, float] = DEFAULT_SPLIT_RATIOS,
    min_harv_area_ha: float = 50.0,
    tropical_bbox: tuple[float, float, float, float] | None = None,
    tropical_worldclim_tifs: dict[str, Path] | None = None,
    tropical_soilgrids_tiles: dict[str, dict[str, Path]] | None = None,
    tropical_soil_tile_bboxes: dict[str, tuple[float, float, float, float]] | None = None,
    n_tropical_background: int = 0,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Assemble the unified real-data multi-label Crop SDM dataset (v1.1) and audit report."""
    rng = np.random.default_rng(seed)
    crop_ids = [str(entry["crop_id"]) for entry in crops_cfg]
    crop_id_set = set(crop_ids)

    # 1a. Normalize full CROPGRIDS frame on 4-decimal grid keys
    if cropgrids_df is not None and not cropgrids_df.empty:
        cg_full = cropgrids_df.copy()
        cg_full["cell_lon"] = np.round(cg_full["cell_lon"].astype(np.float64), 4)
        cg_full["cell_lat"] = np.round(cg_full["cell_lat"].astype(np.float64), 4)
        cg_full = cg_full.drop_duplicates(
            subset=["cell_lon", "cell_lat"], keep="first"
        ).reset_index(drop=True)
    else:
        cg_full = pd.DataFrame(columns=["cell_lon", "cell_lat"])

    cg_full_cells: set[tuple[float, float]] = set(
        zip(cg_full["cell_lon"].tolist(), cg_full["cell_lat"].tolist())
    )

    if max_cropgrids_rows is not None and len(cg_full) > max_cropgrids_rows:
        cg_kept = _subsample_cropgrids(
            cg_full,
            max_rows=max_cropgrids_rows,
            vn_bbox=vn_bbox,
            block_deg=block_deg,
            rng=rng,
        )
    else:
        cg_kept = cg_full

    # 1b. Pivot GBIF occurrences by (cell_lon, cell_lat, crop_id) -> 1
    if (
        gbif_df is not None
        and not gbif_df.empty
        and {"cell_lon", "cell_lat", "crop_id"}.issubset(gbif_df.columns)
    ):
        gb = gbif_df.loc[
            gbif_df["crop_id"].isin(crop_id_set), ["cell_lon", "cell_lat", "crop_id"]
        ].copy()
        if not gb.empty:
            gb["cell_lon"] = np.round(gb["cell_lon"].astype(np.float64), 4)
            gb["cell_lat"] = np.round(gb["cell_lat"].astype(np.float64), 4)
            gb["_present"] = np.int8(1)
            gbif_pivot = (
                gb.pivot_table(
                    index=["cell_lon", "cell_lat"],
                    columns="crop_id",
                    values="_present",
                    aggfunc="max",
                    fill_value=0,
                )
                .astype(np.int8)
            )
            gbif_cells: set[tuple[float, float]] = {
                (float(lo), float(la)) for lo, la in gbif_pivot.index.tolist()
            }
        else:
            gbif_pivot = pd.DataFrame(
                index=pd.MultiIndex.from_tuples([], names=["cell_lon", "cell_lat"])
            )
            gbif_cells = set()
    else:
        gbif_pivot = pd.DataFrame(
            index=pd.MultiIndex.from_tuples([], names=["cell_lon", "cell_lat"])
        )
        gbif_cells = set()

    # 1c. Sample SEA background cells + optional global tropical land background outside SEA
    occupied_cells = cg_full_cells | gbif_cells
    bg_cells = _sample_background_cells(
        bbox=bbox,
        n_background=n_background,
        existing_cells=occupied_cells,
        rng=rng,
        grid_deg=GRID_DEG,
    )

    trop_bg_cells: list[tuple[float, float]] = []
    if n_tropical_background > 0 and (
        tropical_bbox is not None or tropical_soil_tile_bboxes is not None
    ):
        trop_bg_cells = _sample_valid_tropical_background(
            n_target=n_tropical_background,
            sea_bbox=bbox,
            tropical_bbox=tropical_bbox or bbox,
            tile_bboxes=tropical_soil_tile_bboxes,
            existing_cells=occupied_cells | set(bg_cells),
            worldclim_tifs=worldclim_tifs,
            sea_soilgrids_tifs=soilgrids_tifs,
            tropical_soilgrids_tiles=tropical_soilgrids_tiles,
            tropical_worldclim_tifs=tropical_worldclim_tifs,
            rng=rng,
        )

    # 1d. Combine unique cells with explicit label_source
    union_coords: list[tuple[float, float]] = []
    label_sources: list[str] = []
    seen_coords: set[tuple[float, float]] = set()

    for lo, la in zip(cg_kept["cell_lon"].tolist(), cg_kept["cell_lat"].tolist()):
        pair = (float(lo), float(la))
        if pair in seen_coords:
            continue
        seen_coords.add(pair)
        union_coords.append(pair)
        label_sources.append("cropgrids+gbif" if pair in gbif_cells else "cropgrids_grid")

    for pair in sorted(gbif_cells):
        if pair in seen_coords:
            continue
        seen_coords.add(pair)
        union_coords.append(pair)
        label_sources.append("cropgrids+gbif" if pair in cg_full_cells else "gbif_presence")

    for pair in bg_cells:
        if pair in seen_coords:
            continue
        seen_coords.add(pair)
        union_coords.append(pair)
        label_sources.append("land_background")

    for pair in trop_bg_cells:
        if pair in seen_coords:
            continue
        seen_coords.add(pair)
        union_coords.append(pair)
        label_sources.append("tropical_background")

    if union_coords:
        cell_lons = np.array([p[0] for p in union_coords], dtype=np.float64)
        cell_lats = np.array([p[1] for p in union_coords], dtype=np.float64)
    else:
        cell_lons = np.empty(0, dtype=np.float64)
        cell_lats = np.empty(0, dtype=np.float64)

    # 2. Sample all 17 environmental features (multi-tile if tropical tiles provided) & drop ocean/NoData
    if tropical_soilgrids_tiles or tropical_worldclim_tifs is not None:
        env_df = sample_environment_features_multi_tile(
            lons=cell_lons,
            lats=cell_lats,
            worldclim_tifs=worldclim_tifs,
            sea_soilgrids_tifs=soilgrids_tifs,
            tropical_soilgrids_tiles=tropical_soilgrids_tiles,
            sea_bbox=bbox,
            tropical_worldclim_tifs=tropical_worldclim_tifs,
        )
    else:
        env_df = sample_environment_features(
            lons=cell_lons,
            lats=cell_lats,
            worldclim_tifs=worldclim_tifs,
            soilgrids_tifs=soilgrids_tifs,
        )

    valid_land_mask = (
        env_df["soil_ph"].notna()
        & env_df["bio1"].notna()
        & env_df["bio12"].notna()
    ).to_numpy(dtype=bool)

    valid_lons = cell_lons[valid_land_mask]
    valid_lats = cell_lats[valid_land_mask]
    valid_sources = np.asarray(label_sources, dtype=object)[valid_land_mask]
    env_valid = env_df.loc[valid_land_mask].reset_index(drop=True)

    # 3. Tri-state multi-label target encoding (1, 0, -1) with CRITICAL out-of-SEA CROPGRIDS masking
    in_sea_mask = _in_bbox_mask(valid_lons, valid_lats, bbox)
    in_vn_mask = _in_bbox_mask(valid_lons, valid_lats, vn_bbox)

    coord_index = pd.MultiIndex.from_arrays(
        [valid_lons, valid_lats], names=["cell_lon", "cell_lat"]
    )
    cg_indexed = (
        cg_full.set_index(["cell_lon", "cell_lat"])
        if not cg_full.empty
        else pd.DataFrame(
            index=pd.MultiIndex.from_tuples([], names=["cell_lon", "cell_lat"])
        )
    )
    is_pure_cg = valid_sources == "cropgrids_grid"

    target_data: dict[str, np.ndarray] = {}
    for entry in crops_cfg:
        crop_id = str(entry["crop_id"])
        strategy = str(entry.get("label_strategy", "cropgrids"))

        if crop_id in cg_indexed.columns and len(coord_index) > 0:
            cg_vals = (
                cg_indexed[crop_id]
                .reindex(coord_index)
                .fillna(0)
                .to_numpy(dtype=np.int8)
            )
            cg_pos = cg_vals == 1
        else:
            cg_pos = np.zeros(len(coord_index), dtype=bool)

        if crop_id in gbif_pivot.columns and len(coord_index) > 0:
            gb_vals = (
                gbif_pivot[crop_id]
                .reindex(coord_index)
                .fillna(0)
                .to_numpy(dtype=np.int8)
            )
            gb_pos = gb_vals == 1
        else:
            gb_pos = np.zeros(len(coord_index), dtype=bool)

        if strategy == "cropgrids":
            # Inside SEA_TRAIN: observed (1 or 0). Outside SEA_TRAIN: unobserved (-1, NEVER 0!).
            arr = np.where(in_sea_mask, cg_pos.astype(np.int8), np.int8(-1)).astype(np.int8)
            target_data[crop_id] = arr
        elif strategy == "gbif":
            # Pure SEA cropgrids_grid rows -> -1; all GBIF target-group & land/tropical background -> 1/0
            arr = np.where(is_pure_cg, np.int8(-1), np.int8(0)).astype(np.int8)
            arr[gb_pos] = np.int8(1)
            target_data[crop_id] = arr
        elif strategy == "both":
            arr = np.where(in_sea_mask, (cg_pos | gb_pos).astype(np.int8), np.int8(-1)).astype(np.int8)
            arr[(~in_sea_mask) & gb_pos] = np.int8(1)
            target_data[crop_id] = arr
        else:
            raise ValueError(f"Unsupported label_strategy {strategy!r} for crop {crop_id!r}")

    # 4. Assemble DataFrame, add metadata & 70/10/20 Spatial Block CV split
    meta_df = pd.DataFrame(
        {
            "lon": valid_lons,
            "lat": valid_lats,
            "in_sea": in_sea_mask,
            "in_vietnam": in_vn_mask,
            "label_source": valid_sources,
        }
    )
    meta_df["spatial_block"] = assign_spatial_blocks(
        valid_lons, valid_lats, block_deg=block_deg
    )

    targets_df = pd.DataFrame(target_data)
    df_final = pd.concat([meta_df, env_valid, targets_df], axis=1)

    splits, spatial_audit = split_by_spatial_blocks(
        df_final,
        label_cols=crop_ids,
        block_deg=block_deg,
        ratios=split_ratios,
        seed=seed,
    )
    df_final.insert(6, "split", splits)

    # 5. Persist CSV & Audit JSON
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    csv_path = out_dir / "crop_sdm_dataset.csv"
    audit_path = out_dir / "crop_sdm_audit.json"
    df_final.to_csv(csv_path, index=False, encoding="utf-8")

    split_vc = df_final["split"].value_counts().to_dict()
    split_counts = {
        name: int(split_vc.get(name, 0)) for name in ("train", "val", "test")
    }
    label_source_counts = {
        str(k): int(v) for k, v in df_final["label_source"].value_counts().items()
    }
    env_nan_rates = {
        col: round(float(df_final[col].isna().mean()), 6) if len(df_final) > 0 else 0.0
        for col in ENV_FEATURE_COLS
    }

    in_sea_count = int(df_final["in_sea"].sum())
    in_vn_count = int(df_final["in_vietnam"].sum())

    audit: dict[str, Any] = {
        "pipeline_version": PIPELINE_VERSION,
        "synthetic_fao_rows": 0,
        "total_rows": int(len(df_final)),
        "in_sea": in_sea_count,
        "in_sea_rows": in_sea_count,
        "out_of_sea_rows": int(len(df_final) - in_sea_count),
        "in_vietnam": in_vn_count,
        "in_vietnam_rows": in_vn_count,
        "vietnam_rows": in_vn_count,
        "min_harv_area_ha": float(min_harv_area_ha),
        "split_ratios": [round(float(r), 4) for r in split_ratios],
        "n_crops": len(crop_ids),
        "n_env_features": len(ENV_FEATURE_COLS),
        "split_counts": split_counts,
        "label_source_counts": label_source_counts,
        "env_feature_nan_rates": env_nan_rates,
        "zero_block_overlap": bool(spatial_audit["zero_block_overlap"]),
        "spatial_split_audit": spatial_audit,
        "sources": DATA_SOURCES_METADATA,
    }

    audit_path.write_text(
        json.dumps(audit, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return df_final, audit
