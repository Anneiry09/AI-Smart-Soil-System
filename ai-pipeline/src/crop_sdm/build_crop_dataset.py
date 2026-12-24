from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from src.common.spatial_split import assign_spatial_blocks, split_by_spatial_blocks
from src.crop_sdm.fetch_soilgrids import ENV_FEATURE_COLS, sample_environment_features

PIPELINE_VERSION = "real-data-crop-sdm-v1.0"
GRID_DEG = 0.05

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
        # Never dilute Vietnam coverage even if Vietnam rows alone exceed max_rows.
        return vn_df.reset_index(drop=True)
    if len(sea_df) <= remaining_quota:
        return cg_df.reset_index(drop=True)

    # Spatially stratified seeded sampling over non-VN SEA cells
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

    if total_cells <= max(n_background * 4, 50_000):
        avail = [
            (float(lo), float(la))
            for lo in lon_centers
            for la in lat_centers
            if (float(lo), float(la)) not in existing_cells
        ]
        if len(avail) <= n_background:
            return avail
        idx = rng.choice(len(avail), size=n_background, replace=False)
        return [avail[int(i)] for i in idx]

    chosen: list[tuple[float, float]] = []
    chosen_set: set[tuple[float, float]] = set()
    batch_size = max(n_background * 2, 1024)
    for _ in range(25):
        if len(chosen) >= n_background:
            break
        lo_idx = rng.integers(0, n_lon, size=batch_size)
        la_idx = rng.integers(0, n_lat, size=batch_size)
        for i_lo, i_la in zip(lo_idx, la_idx):
            pair = (float(lon_centers[int(i_lo)]), float(lat_centers[int(i_la)]))
            if pair not in existing_cells and pair not in chosen_set:
                chosen_set.add(pair)
                chosen.append(pair)
                if len(chosen) >= n_background:
                    break

    return chosen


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
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Assemble the unified real-data multi-label Crop SDM dataset and audit report."""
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
        gb = gbif_df.loc[gbif_df["crop_id"].isin(crop_id_set), ["cell_lon", "cell_lat", "crop_id"]].copy()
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

    # 1c. Sample uniform 0.05-deg background cells excluding all known CROPGRIDS & GBIF cells
    occupied_cells = cg_full_cells | gbif_cells
    bg_cells = _sample_background_cells(
        bbox=bbox,
        n_background=n_background,
        existing_cells=occupied_cells,
        rng=rng,
        grid_deg=GRID_DEG,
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

    if union_coords:
        cell_lons = np.array([p[0] for p in union_coords], dtype=np.float64)
        cell_lats = np.array([p[1] for p in union_coords], dtype=np.float64)
    else:
        cell_lons = np.empty(0, dtype=np.float64)
        cell_lats = np.empty(0, dtype=np.float64)

    # 2. Sample all 17 environmental features & strictly drop ocean/NoData pixels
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

    # 3. Tri-state multi-label target encoding (1, 0, -1)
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
            target_data[crop_id] = cg_pos.astype(np.int8)
        elif strategy == "gbif":
            arr = np.where(is_pure_cg, -1, 0).astype(np.int8)
            arr[gb_pos] = 1
            target_data[crop_id] = arr
        elif strategy == "both":
            target_data[crop_id] = (cg_pos | gb_pos).astype(np.int8)
        else:
            raise ValueError(f"Unsupported label_strategy {strategy!r} for crop {crop_id!r}")

    # 4. Assemble DataFrame, add metadata & Spatial Block CV split
    meta_df = pd.DataFrame(
        {
            "lon": valid_lons,
            "lat": valid_lats,
            "in_vietnam": _in_bbox_mask(valid_lons, valid_lats, vn_bbox),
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
        seed=seed,
    )
    df_final.insert(5, "split", splits)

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

    audit: dict[str, Any] = {
        "pipeline_version": PIPELINE_VERSION,
        "synthetic_fao_rows": 0,
        "total_rows": int(len(df_final)),
        "vietnam_rows": int(df_final["in_vietnam"].sum()),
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
