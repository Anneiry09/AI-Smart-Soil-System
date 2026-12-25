from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

import pandas as pd

_AI_PIPELINE_ROOT = Path(__file__).resolve().parents[2]
_REPO_ROOT = _AI_PIPELINE_ROOT.parent
if str(_AI_PIPELINE_ROOT) not in sys.path:
    sys.path.insert(0, str(_AI_PIPELINE_ROOT))

from src.soil_data.build_soil_quality_dataset import (
    DEFAULT_SPLIT_RATIOS,
    build_soil_quality_dataset,
)
from src.soil_data.fetch_mendeley import fetch_mendeley_datasets
from src.soil_data.fetch_wosis import (
    WOSIS_LAYERS,
    aggregate_wosis_topsoil,
    fetch_wosis_layer,
)

SMOKE_MENDELEY_DATASETS: tuple[str, ...] = ("soil_sensor_sqi", "grevena_lab", "lsacroft_7in1")
FULL_MENDELEY_DATASETS: tuple[str, ...] = (
    "irrigation_iot",
    "soil_sensor_sqi",
    "grevena_lab",
    "lsacroft_7in1",
)


def _load_regions(root: Path) -> dict[str, Any]:
    regions_path = root / "config" / "regions.json"
    return json.loads(regions_path.read_text(encoding="utf-8"))


def _detect_local_esp32_paths(repo_root: Path) -> tuple[Path | None, Path | None, tuple[Path, ...]]:
    dataset_dir = repo_root / "AI_SOIL" / "Model Đất" / "01_Dataset"
    esp32_excel = dataset_dir / "04_Kiem_Chuan_Cam_Bien_ESP32.xlsx"
    esp32_real_csv = dataset_dir / "03_Tap_Thi_That_Real_706.csv"
    extra_candidates = (
        dataset_dir / "01_Tap_Hoc_Train_4377.csv",
        dataset_dir / "02_Tap_Thi_Thu_Val_1115.csv",
        esp32_real_csv,
    )
    extra_csvs = tuple(p for p in extra_candidates if p.is_file())
    return (
        esp32_excel if esp32_excel.is_file() else None,
        esp32_real_csv if esp32_real_csv.is_file() else None,
        extra_csvs,
    )


def _load_or_fetch_wosis(
    wosis_dir: Path,
    bbox: tuple[float, float, float, float],
    page_size: int,
    max_records: int,
    skip_download: bool,
    server_topsoil_filter: bool = False,
) -> pd.DataFrame:
    layer_dfs: dict[str, pd.DataFrame] = {}

    if skip_download:
        missing = [
            wosis_dir / f"{layer_key}.csv"
            for layer_key in WOSIS_LAYERS
            if not (wosis_dir / f"{layer_key}.csv").is_file()
        ]
        if len(missing) == len(WOSIS_LAYERS):
            listing = "\n  - ".join(str(p) for p in missing)
            raise FileNotFoundError(
                f"--skip-download specified, but no cached WoSIS layer CSVs found in {wosis_dir}:\n  - {listing}"
            )
        for layer_key in WOSIS_LAYERS:
            csv_path = wosis_dir / f"{layer_key}.csv"
            if csv_path.is_file():
                layer_dfs[layer_key] = fetch_wosis_layer(
                    layer_name=layer_key,
                    bbox=bbox,
                    out_csv=csv_path,
                    page_size=page_size,
                    max_records=max_records,
                    overwrite=False,
                    server_topsoil_filter=server_topsoil_filter,
                )
        return aggregate_wosis_topsoil(layer_dfs)

    for layer_key in WOSIS_LAYERS:
        csv_path = wosis_dir / f"{layer_key}.csv"
        layer_dfs[layer_key] = fetch_wosis_layer(
            layer_name=layer_key,
            bbox=bbox,
            out_csv=csv_path,
            page_size=page_size,
            max_records=max_records,
            overwrite=False,
            server_topsoil_filter=server_topsoil_filter,
        )
    return aggregate_wosis_topsoil(layer_dfs)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run the real-data Soil Quality & Sensor Guard dataset pipeline."
    )
    parser.add_argument(
        "--mode",
        choices=("smoke", "full"),
        default="smoke",
        help="Pipeline mode: 'smoke' (fast SEA subset) or 'full' (complete SEA + all Mendeley datasets).",
    )
    parser.add_argument(
        "--include-large",
        action="store_true",
        help="Include large Mendeley raw files (and irrigation_iot in smoke mode).",
    )
    parser.add_argument(
        "--skip-download",
        action="store_true",
        help="Reuse cached raw inputs only without performing network downloads.",
    )
    parser.add_argument(
        "--wosis-region",
        choices=("SEA_TRAIN", "VN_CORE", "TROPICAL_BELT"),
        default=None,
        help="WoSIS bounding box from config/regions.json (default: SEA_TRAIN for smoke, TROPICAL_BELT for full).",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=None,
        help=(
            "Optional output directory override "
            "(default: data/processed/smoke/soil_data for smoke, data/processed/soil_data for full)."
        ),
    )
    return parser.parse_args(argv)


def run_pipeline(args: argparse.Namespace) -> dict[str, Any]:
    from src.soil_data.build_sensor_guard_dataset import build_sensor_guard_dataset

    t0 = time.perf_counter()
    regions = _load_regions(_AI_PIPELINE_ROOT)
    wosis_region = getattr(args, "wosis_region", None)
    if wosis_region is None:
        wosis_region = "SEA_TRAIN" if args.mode == "smoke" else "TROPICAL_BELT"
    wosis_bbox = tuple(float(v) for v in regions[wosis_region])

    raw_root = _AI_PIPELINE_ROOT / "data" / "raw"
    mendeley_dir = raw_root / "mendeley"

    if args.mode == "smoke":
        mendeley_datasets = (
            FULL_MENDELEY_DATASETS if args.include_large else SMOKE_MENDELEY_DATASETS
        )
        wosis_dir = raw_root / "wosis" / "smoke"
        wosis_page_size = 500
        wosis_max_records = 500
        server_topsoil_filter = False
        default_out = _AI_PIPELINE_ROOT / "data" / "processed" / "smoke" / "soil_data"
    else:
        mendeley_datasets = FULL_MENDELEY_DATASETS
        wosis_dir = raw_root / "wosis" / (
            "full" if wosis_region == "SEA_TRAIN" else f"full_{wosis_region.lower()}"
        )
        wosis_page_size = 5000 if wosis_region == "TROPICAL_BELT" else 2000
        wosis_max_records = 100000 if wosis_region == "TROPICAL_BELT" else 20000
        server_topsoil_filter = wosis_region == "TROPICAL_BELT"
        default_out = _AI_PIPELINE_ROOT / "data" / "processed" / "soil_data"

    out_dir = Path(args.out_dir) if args.out_dir is not None else default_out
    esp32_paths = _detect_local_esp32_paths(_REPO_ROOT)
    if len(esp32_paths) == 3:
        esp32_excel, esp32_real_csv, esp32_extra_csvs = esp32_paths
    else:
        esp32_excel, esp32_real_csv = esp32_paths  # backwards compatibility for mocked 2-tuples
        esp32_extra_csvs = ()

    if not args.skip_download:
        print(
            f"[1/4] Fetching Mendeley datasets {list(mendeley_datasets)} "
            f"(include_large={args.include_large}) -> {mendeley_dir}...",
            file=sys.stderr,
            flush=True,
        )
        fetch_mendeley_datasets(
            out_dir=mendeley_dir,
            include_large=bool(args.include_large),
            datasets=mendeley_datasets,
            overwrite=False,
        )
    else:
        print(
            f"[1/4] Reusing cached Mendeley datasets from {mendeley_dir} (--skip-download)...",
            file=sys.stderr,
            flush=True,
        )

    print(
        f"[2/4] Loading/fetching ISRIC WoSIS topsoil layers (region={wosis_region}, bbox={wosis_bbox}, "
        f"max_records={wosis_max_records}) -> {wosis_dir}...",
        file=sys.stderr,
        flush=True,
    )
    wosis_kwargs: dict[str, Any] = {
        "wosis_dir": wosis_dir,
        "bbox": wosis_bbox,
        "page_size": wosis_page_size,
        "max_records": wosis_max_records,
        "skip_download": bool(args.skip_download),
    }
    if server_topsoil_filter:
        wosis_kwargs["server_topsoil_filter"] = True
    wosis_df = _load_or_fetch_wosis(**wosis_kwargs)

    print(
        f"[3/4] Building Sensor Guard batch dataset -> {out_dir}...",
        file=sys.stderr,
        flush=True,
    )
    _sg_df, sensor_guard_audit = build_sensor_guard_dataset(
        mendeley_dir=mendeley_dir,
        esp32_excel=esp32_excel,
        esp32_real_csv=esp32_real_csv,
        out_dir=out_dir,
        include_irrigation_iot=("irrigation_iot" in mendeley_datasets),
        esp32_extra_csvs=esp32_extra_csvs or None,
    )

    print(
        f"[4/4] Building Soil Quality real lab dataset (WoSIS + Grevena Lab, split={DEFAULT_SPLIT_RATIOS}) -> {out_dir}...",
        file=sys.stderr,
        flush=True,
    )
    _sq_df, soil_quality_audit = build_soil_quality_dataset(
        wosis_df=wosis_df,
        mendeley_dir=mendeley_dir,
        out_dir=out_dir,
        block_deg=2.0,
        ratios=DEFAULT_SPLIT_RATIOS,
        seed=42,
        include_mendeley_sqi=False,
    )

    elapsed_s = time.perf_counter() - t0
    summary: dict[str, Any] = {
        "mode": args.mode,
        "out_dir": str(out_dir),
        "elapsed_s": round(elapsed_s, 2),
        "esp32_excel": str(esp32_excel) if esp32_excel is not None else None,
        "esp32_real_csv": str(esp32_real_csv) if esp32_real_csv is not None else None,
        "sensor_guard_audit": sensor_guard_audit,
        "soil_quality_audit": soil_quality_audit,
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return summary


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    run_pipeline(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
