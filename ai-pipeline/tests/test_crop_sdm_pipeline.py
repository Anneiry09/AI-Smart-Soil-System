from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
from PIL import Image, TiffImagePlugin, TiffTags

from src.crop_sdm.build_crop_dataset import build_crop_sdm_dataset
from src.crop_sdm.fetch_soilgrids import ENV_FEATURE_COLS, SOILGRIDS_PROPERTIES
from src.crop_sdm.fetch_worldclim import WORLDCLIM_BIO_IDS


def _write_geotiff(
    path: Path,
    arr: np.ndarray,
    lon0: float,
    lat0: float,
    scale_x: float,
    scale_y: float,
    nodata: str | None = "-9999",
    mode: str = "F",
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    ifd = TiffImagePlugin.ImageFileDirectory_v2()
    ifd[33550] = (scale_x, scale_y, 0.0)
    ifd.tagtype[33550] = TiffTags.DOUBLE
    ifd[33922] = (0.0, 0.0, 0.0, lon0, lat0, 0.0)
    ifd.tagtype[33922] = TiffTags.DOUBLE
    if nodata is not None:
        ifd[42113] = nodata
        ifd.tagtype[42113] = TiffTags.ASCII
    Image.fromarray(np.ascontiguousarray(arr, dtype=np.float32), mode=mode).save(
        path, format="TIFF", tiffinfo=ifd
    )
    return path


def _make_synthetic_rasters(
    base_dir: Path,
    lon0: float,
    lat0: float,
    width: int,
    height: int,
    scale: float = 1.0,
    ocean_col_start: int | None = None,
) -> tuple[dict[str, Path], dict[str, Path]]:
    wc_dir = base_dir / "worldclim"
    sg_dir = base_dir / "soilgrids"

    wc_defaults = {
        "bio1": 26.5,
        "bio4": 180.0,
        "bio5": 34.0,
        "bio6": 19.0,
        "bio12": 1900.0,
        "bio14": 30.0,
        "bio15": 68.0,
        "bio18": 750.0,
        "bio19": 120.0,
        "elev_m": 150.0,
    }
    worldclim_tifs: dict[str, Path] = {}
    for key in [f"bio{k}" for k in WORLDCLIM_BIO_IDS] + ["elev_m"]:
        arr = np.full((height, width), wc_defaults[key], dtype=np.float32)
        worldclim_tifs[key] = _write_geotiff(
            wc_dir / f"{key}.tif",
            arr,
            lon0=lon0,
            lat0=lat0,
            scale_x=scale,
            scale_y=scale,
        )

    sg_defaults = {
        "phh2o": 5.8,
        "clay": 32.0,
        "sand": 42.0,
        "silt": 26.0,
        "soc": 16.0,
        "cec": 12.5,
        "bdod": 1.32,
    }
    soilgrids_tifs: dict[str, Path] = {}
    for prop in SOILGRIDS_PROPERTIES:
        arr = np.full((height, width), sg_defaults[prop], dtype=np.float32)
        if ocean_col_start is not None:
            # Ocean pixels carry raw 0.0 (phh2o=0 -> NaN -> masks dependent soil cols)
            arr[:, ocean_col_start:] = 0.0
        soilgrids_tifs[prop] = _write_geotiff(
            sg_dir / f"{prop}.tif",
            arr,
            lon0=lon0,
            lat0=lat0,
            scale_x=scale,
            scale_y=scale,
        )

    return worldclim_tifs, soilgrids_tifs


def test_build_crop_sdm_dataset_drops_ocean_and_encodes_tristate_labels(
    tmp_path: Path,
) -> None:
    # Raster covers lon [102, 108], lat [10, 16]; cols 0..3 (lon 102..106) = land,
    # cols 4..5 (lon 106..108) = ocean (soil_ph=0 -> NaN).
    worldclim_tifs, soilgrids_tifs = _make_synthetic_rasters(
        tmp_path / "rasters",
        lon0=102.0,
        lat0=16.0,
        width=6,
        height=6,
        scale=1.0,
        ocean_col_start=4,
    )

    crops_cfg = [
        {"crop_id": "rice", "cropgrids_name": "rice", "label_strategy": "cropgrids"},
        {"crop_id": "coffee", "cropgrids_name": "coffee", "label_strategy": "cropgrids"},
        {"crop_id": "durian", "cropgrids_name": None, "label_strategy": "gbif"},
    ]

    # Spread land cells across multiple 2-degree blocks + include 1 ocean cell
    cropgrids_df = pd.DataFrame(
        [
            {"cell_lon": 102.525, "cell_lat": 10.525, "total_cropland_ha": 50.0, "rice": 1, "coffee": 0},
            {"cell_lon": 102.575, "cell_lat": 12.525, "total_cropland_ha": 40.0, "rice": 1, "coffee": 1},
            {"cell_lon": 104.525, "cell_lat": 10.525, "total_cropland_ha": 35.0, "rice": 0, "coffee": 1},
            {"cell_lon": 104.525, "cell_lat": 12.525, "total_cropland_ha": 60.0, "rice": 1, "coffee": 0},
            {"cell_lon": 104.525, "cell_lat": 14.525, "total_cropland_ha": 25.0, "rice": 0, "coffee": 1},
            # Ocean cell (lon >= 106.0) -> must be dropped
            {"cell_lon": 106.525, "cell_lat": 12.525, "total_cropland_ha": 10.0, "rice": 1, "coffee": 1},
        ]
    )

    gbif_df = pd.DataFrame(
        [
            # Pure GBIF presence on land
            {"crop_id": "durian", "cell_lon": 103.025, "cell_lat": 11.025, "lon": 103.02, "lat": 11.02},
            # Co-located with a CROPGRIDS cell -> cropgrids+gbif
            {"crop_id": "durian", "cell_lon": 104.525, "cell_lat": 12.525, "lon": 104.52, "lat": 12.52},
            # Ocean GBIF cell -> must be dropped
            {"crop_id": "durian", "cell_lon": 107.025, "cell_lat": 13.025, "lon": 107.02, "lat": 13.02},
        ]
    )

    out_dir = tmp_path / "processed"
    df, audit = build_crop_sdm_dataset(
        cropgrids_df=cropgrids_df,
        gbif_df=gbif_df,
        worldclim_tifs=worldclim_tifs,
        soilgrids_tifs=soilgrids_tifs,
        crops_cfg=crops_cfg,
        bbox=(102.0, 10.0, 108.0, 16.0),
        out_dir=out_dir,
        vn_bbox=(102.0, 8.0, 110.0, 24.0),
        n_background=60,
        block_deg=2.0,
        seed=42,
    )

    # 1. Ocean cells dropped cleanly (no NaN in key env cols, no lon >= 106)
    assert len(df) > 6
    assert int(df["soil_ph"].isna().sum()) == 0
    assert int(df["bio1"].isna().sum()) == 0
    assert int(df["bio12"].isna().sum()) == 0
    assert (df["lon"] < 106.0).all()

    # All 17 env feature columns present
    for col in ENV_FEATURE_COLS:
        assert col in df.columns

    # 2. CROPGRIDS crops ('rice', 'coffee') are strictly binary 0/1 (never -1)
    for cg_crop in ("rice", "coffee"):
        vals = set(df[cg_crop].unique().tolist())
        assert vals.issubset({0, 1})
        assert -1 not in vals

    # 3. GBIF crop ('durian') tri-state encoding
    gbif_only_rows = df[df["label_source"] == "gbif_presence"]
    both_rows = df[df["label_source"] == "cropgrids+gbif"]
    bg_rows = df[df["label_source"] == "land_background"]
    pure_cg_rows = df[df["label_source"] == "cropgrids_grid"]

    assert len(gbif_only_rows) == 1
    assert len(both_rows) == 1
    assert len(bg_rows) > 0
    assert len(pure_cg_rows) == 4

    assert (gbif_only_rows["durian"] == 1).all()
    assert (both_rows["durian"] == 1).all()
    assert (both_rows["rice"] == 1).all()
    assert (bg_rows["durian"] == 0).all()
    assert (pure_cg_rows["durian"] == -1).all()

    # 4. Persisted outputs and audit invariants
    csv_path = out_dir / "crop_sdm_dataset.csv"
    audit_path = out_dir / "crop_sdm_audit.json"
    assert csv_path.is_file()
    assert audit_path.is_file()

    persisted_audit = json.loads(audit_path.read_text(encoding="utf-8"))
    assert persisted_audit == audit
    assert audit["pipeline_version"] == "real-data-crop-sdm-v1.1"
    assert audit["synthetic_fao_rows"] == 0
    assert audit["zero_block_overlap"] is True
    assert audit["split_ratios"] == [0.7, 0.1, 0.2]
    assert "in_sea" in df.columns
    assert audit["n_crops"] == 3
    assert audit["n_env_features"] == 17
    assert audit["total_rows"] == len(df)
    assert "10.6084/m9.figshare.22491997" in json.dumps(audit["sources"])


def test_build_crop_sdm_dataset_preserves_all_vietnam_cells_when_subsampling(
    tmp_path: Path,
) -> None:
    # All-land SEA raster covering lon [94, 114], lat [0, 24]
    worldclim_tifs, soilgrids_tifs = _make_synthetic_rasters(
        tmp_path / "rasters",
        lon0=94.0,
        lat0=24.0,
        width=20,
        height=24,
        scale=1.0,
        ocean_col_start=None,
    )

    crops_cfg = [
        {"crop_id": "rice", "cropgrids_name": "rice", "label_strategy": "cropgrids"},
    ]

    vn_bbox = (102.0, 8.0, 110.0, 24.0)

    # 20 Vietnam cells inside vn_bbox
    vn_rows = [
        {
            "cell_lon": round(103.025 + (i % 5) * 1.2, 4),
            "cell_lat": round(10.025 + (i // 5) * 3.0, 4),
            "total_cropland_ha": 40.0,
            "rice": 1,
        }
        for i in range(20)
    ]

    # 50 non-Vietnam SEA cells outside vn_bbox (lon in [95..101], lat in [1..22])
    sea_rows = [
        {
            "cell_lon": round(95.025 + (i % 10) * 0.6, 4),
            "cell_lat": round(1.025 + (i // 10) * 4.0, 4),
            "total_cropland_ha": 30.0,
            "rice": 1,
        }
        for i in range(50)
    ]

    cropgrids_df = pd.DataFrame(vn_rows + sea_rows)
    gbif_df = pd.DataFrame(columns=["crop_id", "cell_lon", "cell_lat", "lon", "lat"])

    out_dir = tmp_path / "processed_subsampled"
    df, audit = build_crop_sdm_dataset(
        cropgrids_df=cropgrids_df,
        gbif_df=gbif_df,
        worldclim_tifs=worldclim_tifs,
        soilgrids_tifs=soilgrids_tifs,
        crops_cfg=crops_cfg,
        bbox=(94.0, 0.0, 114.0, 24.0),
        out_dir=out_dir,
        vn_bbox=vn_bbox,
        n_background=0,
        max_cropgrids_rows=30,
        block_deg=2.0,
        seed=42,
    )

    assert len(df) == 30
    assert int(df["in_vietnam"].sum()) == 20
    assert audit["vietnam_rows"] == 20
    assert audit["total_rows"] == 30
    assert audit["zero_block_overlap"] is True

    expected_vn_coords = {(r["cell_lon"], r["cell_lat"]) for r in vn_rows}
    actual_vn_coords = set(
        zip(
            df.loc[df["in_vietnam"], "lon"].round(4),
            df.loc[df["in_vietnam"], "lat"].round(4),
        )
    )
    assert actual_vn_coords == expected_vn_coords


def test_build_crop_sdm_dataset_masks_out_of_sea_cropgrids_as_minus_one_and_70_10_20(
    tmp_path: Path,
) -> None:
    # WorldClim covering tropical Americas + SEA (lon [-80, 120], lat [-10, 20], 10 deg cells)
    wc_tifs, _ = _make_synthetic_rasters(
        tmp_path / "wc_trop",
        lon0=-80.0,
        lat0=20.0,
        width=20,
        height=3,
        scale=10.0,
        ocean_col_start=None,
    )
    # SEA SoilGrids [92, 120] x [-10, 20]
    _, sea_sg_tifs = _make_synthetic_rasters(
        tmp_path / "sg_sea",
        lon0=92.0,
        lat0=20.0,
        width=28,
        height=30,
        scale=1.0,
        ocean_col_start=None,
    )
    # Americas SoilGrids tile [-80, -40] x [-10, 20]
    _, am_sg_tifs = _make_synthetic_rasters(
        tmp_path / "sg_am",
        lon0=-80.0,
        lat0=20.0,
        width=40,
        height=30,
        scale=1.0,
        ocean_col_start=None,
    )

    crops_cfg = [
        {"crop_id": "rice", "cropgrids_name": "rice", "label_strategy": "cropgrids"},
        {
            "crop_id": "coffee_arabica",
            "cropgrids_name": None,
            "label_strategy": "gbif",
            "gbif_scope": "tropical_belt",
        },
        {
            "crop_id": "durian",
            "cropgrids_name": None,
            "label_strategy": "gbif",
            "gbif_scope": "tropical_belt",
        },
    ]

    sea_bbox = (92.0, -10.0, 120.0, 20.0)
    # 12 SEA CROPGRIDS cells across different 2-deg blocks
    cropgrids_df = pd.DataFrame(
        [
            {
                "cell_lon": round(94.025 + i * 2.0, 4),
                "cell_lat": round(10.025 + (i % 3) * 2.5, 4),
                "total_cropland_ha": 120.0,
                "rice": 1 if i % 2 == 0 else 0,
            }
            for i in range(12)
        ]
    )

    # Tropical GBIF cells: 6 in Colombia/Brazil (outside SEA), 4 in SEA
    gbif_rows = [
        {"crop_id": "coffee_arabica", "cell_lon": round(-76.025 + i * 4.0, 4), "cell_lat": 4.025, "lon": -76.0 + i * 4.0, "lat": 4.0}
        for i in range(6)
    ] + [
        {"crop_id": "durian", "cell_lon": round(100.025 + i * 2.0, 4), "cell_lat": 12.025, "lon": 100.0 + i * 2.0, "lat": 12.0}
        for i in range(4)
    ]
    gbif_df = pd.DataFrame(gbif_rows)

    out_dir = tmp_path / "processed_v11"
    df, audit = build_crop_sdm_dataset(
        cropgrids_df=cropgrids_df,
        gbif_df=gbif_df,
        worldclim_tifs=wc_tifs,
        soilgrids_tifs=sea_sg_tifs,
        tropical_soilgrids_tiles={"americas": am_sg_tifs},
        tropical_soil_tile_bboxes={"americas": (-80.0, -10.0, -40.0, 20.0)},
        tropical_bbox=(-80.0, -10.0, 120.0, 20.0),
        crops_cfg=crops_cfg,
        bbox=sea_bbox,
        out_dir=out_dir,
        vn_bbox=(102.0, 8.0, 110.0, 20.0),
        n_background=30,
        n_tropical_background=40,
        min_harv_area_ha=50.0,
        block_deg=2.0,
        seed=42,
    )

    # 1. CRITICAL anti-leakage check: out-of-SEA rows MUST have rice == -1 (NEVER 0!)
    out_of_sea = df.loc[~df["in_sea"]]
    in_sea = df.loc[df["in_sea"]]
    assert len(out_of_sea) >= 46  # 6 Americas GBIF + 40 tropical background
    assert len(in_sea) >= 16
    assert (out_of_sea["rice"] == -1).all(), "Out-of-SEA CROPGRIDS crops MUST be masked -1!"
    assert set(in_sea["rice"].unique().tolist()).issubset({0, 1})

    # 2. GBIF crops on out-of-SEA rows are binary 0/1 (never -1!)
    assert set(out_of_sea["coffee_arabica"].unique().tolist()) == {0, 1}
    assert set(out_of_sea["durian"].unique().tolist()) == {0}
    assert int((out_of_sea["coffee_arabica"] == 1).sum()) == 6

    # 3. Audit records v1.1 fields
    assert audit["split_ratios"] == [0.7, 0.1, 0.2]
    assert audit["min_harv_area_ha"] == 50.0
    assert audit["in_sea_rows"] == int(in_sea.shape[0])
    assert audit["out_of_sea_rows"] == int(out_of_sea.shape[0])
    assert audit["in_vietnam_rows"] == int(df["in_vietnam"].sum())
    assert audit["zero_block_overlap"] is True
