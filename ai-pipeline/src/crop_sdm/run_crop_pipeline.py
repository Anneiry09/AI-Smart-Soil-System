from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

_AI_PIPELINE_ROOT = Path(__file__).resolve().parents[2]
if str(_AI_PIPELINE_ROOT) not in sys.path:
    sys.path.insert(0, str(_AI_PIPELINE_ROOT))

from src.crop_sdm.build_crop_dataset import (
    DEFAULT_SPLIT_RATIOS,
    build_crop_sdm_dataset,
)
from src.crop_sdm.fetch_cropgrids import fetch_cropgrids_sea
from src.crop_sdm.fetch_gbif import fetch_gbif_occurrences
from src.crop_sdm.fetch_soilgrids import (
    SOILGRIDS_PROPERTIES,
    fetch_soilgrids_sea,
    fetch_soilgrids_tiles,
)
from src.crop_sdm.fetch_worldclim import WORLDCLIM_BIO_IDS, fetch_worldclim_sea

SMOKE_CROP_IDS = (
    "rice",
    "coffee_arabica",
    "coffee_robusta",
    "pepper",
    "durian",
    "dragon_fruit",
)


def _load_configs(root: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    crops_path = root / "config" / "crops_vn_core.json"
    regions_path = root / "config" / "regions.json"
    crops_cfg = json.loads(crops_path.read_text(encoding="utf-8"))
    regions_cfg = json.loads(regions_path.read_text(encoding="utf-8"))
    return crops_cfg, regions_cfg


def _verify_cached_inputs(
    crops_cfg: list[dict[str, Any]],
    resolution: str,
    wc_raw_dir: Path,
    wc_clipped_dir: Path,
    sg_dir: Path,
    cg_raw_dir: Path,
    gbif_csv: Path,
    tropical_tiles: dict[str, tuple[float, float, float, float]] | None = None,
) -> None:
    missing: list[Path] = []

    wc_clipped = [
        wc_clipped_dir / f"bio{bio_id}_{resolution}_sea.tif"
        for bio_id in WORLDCLIM_BIO_IDS
    ] + [wc_clipped_dir / f"elev_m_{resolution}_sea.tif"]
    if not all(p.is_file() for p in wc_clipped):
        wc_zips = [
            wc_raw_dir / f"wc2.1_{resolution}_bio.zip",
            wc_raw_dir / f"wc2.1_{resolution}_elev.zip",
        ]
        for z in wc_zips:
            if not z.is_file():
                missing.append(z)

    for prop in SOILGRIDS_PROPERTIES:
        p = sg_dir / f"{prop}_0-15cm_mean_sea.tif"
        if not p.is_file():
            missing.append(p)

    if tropical_tiles:
        for tile_name in tropical_tiles:
            for prop in SOILGRIDS_PROPERTIES:
                p = sg_dir / "tropical_tiles" / tile_name / f"{prop}_0-15cm_mean_{tile_name}.tif"
                if not p.is_file():
                    missing.append(p)

    for entry in crops_cfg:
        cg_name = entry.get("cropgrids_name")
        if cg_name:
            p = cg_raw_dir / f"CROPGRIDSv1.08_{cg_name}.nc"
            if not p.is_file():
                missing.append(p)

    if not gbif_csv.is_file():
        missing.append(gbif_csv)

    if missing:
        listing = "\n  - ".join(str(p) for p in missing)
        raise FileNotFoundError(
            f"--skip-download specified, but required cached files are missing:\n  - {listing}"
        )


def _print_summary(
    mode: str,
    resolution: str,
    bbox: tuple[float, float, float, float],
    out_dir: Path,
    audit: dict[str, Any],
    elapsed_s: float,
) -> None:
    splits = audit["split_counts"]
    sources = audit["label_source_counts"]
    per_label = audit["spatial_split_audit"].get("per_label_counts", {})

    print("\n" + "=" * 72)
    print(f"Real-Data Crop SDM Pipeline v1.1 Summary (mode={mode}, res={resolution})")
    print("=" * 72)
    print(f"  SEA BBox           : {bbox}")
    print(f"  Min Harv Area (ha) : {audit.get('min_harv_area_ha')}")
    print(f"  Split Ratios       : {audit.get('split_ratios')}")
    print(f"  Total land rows    : {audit['total_rows']:,}")
    print(
        f"  In-SEA / Tropical  : {audit.get('in_sea_rows', 0):,} in SEA | "
        f"{audit.get('out_of_sea_rows', 0):,} out-of-SEA"
    )
    print(f"  Vietnam rows       : {audit['vietnam_rows']:,}")
    print(f"  Crops / Features   : {audit['n_crops']} crops / {audit['n_env_features']} env features")
    print(
        f"  Split breakdown    : train={splits.get('train', 0):,} | "
        f"val={splits.get('val', 0):,} | test={splits.get('test', 0):,}"
    )
    print(f"  Label sources      : {sources}")
    print(f"  Zero block overlap : {audit['zero_block_overlap']}")
    print(f"  Synthetic FAO rows : {audit['synthetic_fao_rows']}")
    print(f"  Elapsed            : {elapsed_s:.1f}s")
    print("-" * 72)
    print(f"  {'Crop':<18} {'Total+':>8} {'Train+':>8} {'Val+':>8} {'Test+':>8}")
    print(f"  {'-' * 18} {'-' * 8} {'-' * 8} {'-' * 8} {'-' * 8}")
    for crop_id, counts in per_label.items():
        print(
            f"  {crop_id:<18} {counts['total']:>8,} {counts['train']:>8,} "
            f"{counts['val']:>8,} {counts['test']:>8,}"
        )
    print("-" * 72)
    print(f"  Dataset CSV : {out_dir / 'crop_sdm_dataset.csv'}")
    print(f"  Audit JSON  : {out_dir / 'crop_sdm_audit.json'}")
    print("=" * 72 + "\n")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build the real-data Crop SDM v1.1 multi-label training dataset."
    )
    parser.add_argument(
        "--mode",
        choices=("smoke", "full"),
        default="smoke",
        help="Pipeline mode: 'smoke' (6 crops, VN_CORE, fast) or 'full' (29 crops, SEA + Tropical Belt).",
    )
    parser.add_argument(
        "--resolution",
        choices=("5m", "10m"),
        default=None,
        help="WorldClim resolution (defaults to '10m' in smoke mode, '5m' in full mode).",
    )
    parser.add_argument(
        "--min-harv-area-ha",
        type=float,
        default=None,
        help="Minimum CROPGRIDS harvested area (ha) for positive label (default: 50.0 in full, 5.0 in smoke).",
    )
    parser.add_argument(
        "--skip-download",
        action="store_true",
        help="Reuse cached raw/clipped inputs only and fail if any cache file is missing.",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=None,
        help="Optional output directory override (default: data/processed/smoke or data/processed).",
    )
    return parser.parse_args(argv)


def run_pipeline(args: argparse.Namespace) -> dict[str, Any]:
    t0 = time.perf_counter()
    all_crops, regions = _load_configs(_AI_PIPELINE_ROOT)
    vn_bbox = tuple(float(v) for v in regions["VN_CORE"])
    tropical_bbox_cfg = tuple(float(v) for v in regions["TROPICAL_BELT"])
    tropical_tiles_cfg: dict[str, tuple[float, float, float, float]] = {
        str(k): tuple(float(v) for v in vals)
        for k, vals in regions["TROPICAL_SOIL_TILES"].items()
    }

    if args.mode == "smoke":
        smoke_set = set(SMOKE_CROP_IDS)
        crops_cfg = [c for c in all_crops if c["crop_id"] in smoke_set]
        bbox = vn_bbox
        resolution = args.resolution or "10m"
        min_harv_area_ha = (
            float(args.min_harv_area_ha) if args.min_harv_area_ha is not None else 5.0
        )
        sg_width, sg_height = 160, 320
        n_background = 500
        n_tropical_background = 0
        max_cropgrids_rows = None
        max_per_crop = 300
        tropical_bbox = None
        tropical_tiles = None
        tropical_max_per_crop = 300
        default_out = _AI_PIPELINE_ROOT / "data" / "processed" / "smoke"
    else:
        crops_cfg = all_crops
        bbox = tuple(float(v) for v in regions["SEA_TRAIN"])
        resolution = args.resolution or "5m"
        min_harv_area_ha = (
            float(args.min_harv_area_ha) if args.min_harv_area_ha is not None else 50.0
        )
        sg_width, sg_height = 680, 720
        n_background = 8000
        n_tropical_background = 3000
        max_cropgrids_rows = 45000
        max_per_crop = 1500
        tropical_bbox = tropical_bbox_cfg
        tropical_tiles = tropical_tiles_cfg
        tropical_max_per_crop = 3000
        default_out = _AI_PIPELINE_ROOT / "data" / "processed"

    out_dir = Path(args.out_dir) if args.out_dir is not None else default_out
    raw_root = _AI_PIPELINE_ROOT / "data" / "raw"
    wc_raw_dir = raw_root / "worldclim"
    wc_clipped_dir = raw_root / "worldclim_clipped" / args.mode
    sg_dir = raw_root / "soilgrids" / args.mode
    cg_raw_dir = raw_root / "cropgrids"
    gbif_csv = raw_root / "gbif" / f"gbif_occurrences_{args.mode}_v11.csv"

    if args.skip_download:
        _verify_cached_inputs(
            crops_cfg=crops_cfg,
            resolution=resolution,
            wc_raw_dir=wc_raw_dir,
            wc_clipped_dir=wc_clipped_dir,
            sg_dir=sg_dir,
            cg_raw_dir=cg_raw_dir,
            gbif_csv=gbif_csv,
            tropical_tiles=tropical_tiles,
        )

    print(
        f"[1/5] Fetching WorldClim v2.1 ({resolution}) for {args.mode} SEA bbox={bbox}...",
        flush=True,
    )
    worldclim_tifs = fetch_worldclim_sea(
        raw_dir=wc_raw_dir,
        clipped_dir=wc_clipped_dir,
        bbox=bbox,
        resolution=resolution,
        overwrite=False,
        region_tag="sea",
    )

    tropical_wc_tifs: dict[str, Path] | None = None
    if tropical_bbox is not None:
        print(
            f"[1b/5] Clipping WorldClim v2.1 ({resolution}) to TROPICAL_BELT={tropical_bbox} (reusing cached zip)...",
            flush=True,
        )
        tropical_wc_tifs = fetch_worldclim_sea(
            raw_dir=wc_raw_dir,
            clipped_dir=wc_clipped_dir,
            bbox=tropical_bbox,
            resolution=resolution,
            overwrite=False,
            region_tag="tropical",
        )

    print(
        f"[2/5] Fetching ISRIC SoilGrids v2.0 SEA ({sg_width}x{sg_height}) for {args.mode}...",
        flush=True,
    )
    soilgrids_tifs = fetch_soilgrids_sea(
        out_dir=sg_dir,
        bbox=bbox,
        width=sg_width,
        height=sg_height,
        overwrite=False,
        region_tag="sea",
    )

    tropical_sg_tiles: dict[str, dict[str, Path]] | None = None
    if tropical_tiles is not None:
        print(
            f"[2b/5] Fetching ISRIC SoilGrids v2.0 tropical tiles ({list(tropical_tiles.keys())}, 400x300)...",
            flush=True,
        )
        tropical_sg_tiles = fetch_soilgrids_tiles(
            out_dir=sg_dir / "tropical_tiles",
            tiles=tropical_tiles,
            width=400,
            height=300,
            overwrite=False,
        )

    print(
        f"[3/5] Fetching CROPGRIDS v1.08 active cropland grid "
        f"({len([c for c in crops_cfg if c.get('cropgrids_name')])} crops, min_harv_area_ha={min_harv_area_ha})...",
        flush=True,
    )
    cropgrids_df = fetch_cropgrids_sea(
        crops_cfg=crops_cfg,
        bbox=bbox,
        raw_dir=cg_raw_dir,
        min_harv_area_ha=min_harv_area_ha,
        overwrite=False,
    )

    print(
        f"[4/5] Fetching GBIF occurrences ({len([c for c in crops_cfg if c.get('label_strategy') in {'gbif', 'both'}])} crops, "
        f"tropical_max={tropical_max_per_crop})...",
        flush=True,
    )
    gbif_df = fetch_gbif_occurrences(
        crops_cfg=crops_cfg,
        bbox=bbox,
        out_csv=gbif_csv,
        max_per_crop=max_per_crop,
        tropical_bbox=tropical_bbox,
        tropical_max_per_crop=tropical_max_per_crop,
        overwrite=False,
    )

    print(
        f"[5/5] Building unified Crop SDM v1.1 dataset (split={DEFAULT_SPLIT_RATIOS}, "
        f"n_tropical_bg={n_tropical_background}) -> {out_dir}...",
        flush=True,
    )
    _df, audit = build_crop_sdm_dataset(
        cropgrids_df=cropgrids_df,
        gbif_df=gbif_df,
        worldclim_tifs=worldclim_tifs,
        soilgrids_tifs=soilgrids_tifs,
        crops_cfg=crops_cfg,
        bbox=bbox,
        out_dir=out_dir,
        vn_bbox=vn_bbox,
        n_background=n_background,
        max_cropgrids_rows=max_cropgrids_rows,
        block_deg=2.0,
        seed=42,
        split_ratios=DEFAULT_SPLIT_RATIOS,
        min_harv_area_ha=min_harv_area_ha,
        tropical_bbox=tropical_bbox,
        tropical_worldclim_tifs=tropical_wc_tifs,
        tropical_soilgrids_tiles=tropical_sg_tiles,
        tropical_soil_tile_bboxes=tropical_tiles,
        n_tropical_background=n_tropical_background,
    )

    elapsed_s = time.perf_counter() - t0
    _print_summary(args.mode, resolution, bbox, out_dir, audit, elapsed_s)
    return audit


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    run_pipeline(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
