from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
from PIL import Image, TiffImagePlugin, TiffTags

from src.common.geotiff_sampler import (
    FLOAT32_SENTINEL_THRESHOLD,
    TAG_GDAL_NODATA,
    TAG_MODEL_PIXEL_SCALE,
    TAG_MODEL_TIEPOINT,
    GeoTiffRaster,
)
from src.common.http_client import download_file

SOILGRIDS_WCS_URL = "https://maps.isric.org/mapserv"

SOILGRIDS_PROPERTIES: dict[str, float] = {
    "phh2o": 10.0,
    "clay": 10.0,
    "sand": 10.0,
    "silt": 10.0,
    "soc": 10.0,
    "cec": 10.0,
    "bdod": 100.0,
}

SOILGRIDS_COL_MAP: dict[str, str] = {
    "phh2o": "soil_ph",
    "clay": "soil_clay_pct",
    "sand": "soil_sand_pct",
    "silt": "soil_silt_pct",
    "soc": "soil_soc_gkg",
    "cec": "soil_cec_cmolkg",
    "bdod": "soil_bdod_gcm3",
}

ZERO_AS_NODATA_PROPS: set[str] = {"phh2o", "bdod", "cec"}

ENV_FEATURE_COLS: list[str] = [
    "bio1",
    "bio4",
    "bio5",
    "bio6",
    "bio12",
    "bio14",
    "bio15",
    "bio18",
    "bio19",
    "elev_m",
    "soil_ph",
    "soil_clay_pct",
    "soil_sand_pct",
    "soil_silt_pct",
    "soil_soc_gkg",
    "soil_cec_cmolkg",
    "soil_bdod_gcm3",
]

_TIFF_MAGIC = (b"II*\x00", b"MM\x00*")
_OUTPUT_NODATA = -9999.0
_WORLDCLIM_KEYS = ENV_FEATURE_COLS[:10]
_OCEAN_MASK_DEPENDENT_COLS = (
    "soil_clay_pct",
    "soil_sand_pct",
    "soil_silt_pct",
    "soil_soc_gkg",
)


def _to_clean_float64(raster: GeoTiffRaster, zero_is_nodata: bool) -> np.ndarray:
    arr = raster.data.astype(np.float64, copy=True)
    invalid = (~np.isfinite(arr)) | (arr <= FLOAT32_SENTINEL_THRESHOLD) | (arr < 0.0)
    if raster.nodata is not None:
        if raster.nodata <= FLOAT32_SENTINEL_THRESHOLD:
            invalid |= arr <= FLOAT32_SENTINEL_THRESHOLD
        else:
            invalid |= np.isclose(arr, raster.nodata, rtol=1e-5, atol=1e-6)
    if zero_is_nodata:
        invalid |= arr == 0.0
    arr[invalid] = np.nan
    return arr


def combine_topsoil_depths(
    tif_0_5: Path,
    tif_5_15: Path,
    dst_path: Path,
    divisor: float,
    zero_is_nodata: bool = False,
) -> Path:
    if divisor <= 0.0:
        raise ValueError(f"divisor must be positive, got {divisor}")

    r0 = GeoTiffRaster.from_file(tif_0_5)
    r1 = GeoTiffRaster.from_file(tif_5_15)
    if r0.shape != r1.shape:
        raise ValueError(
            f"Topsoil rasters must have identical shape; got {r0.shape} and {r1.shape}"
        )

    a0 = _to_clean_float64(r0, zero_is_nodata=zero_is_nodata)
    a1 = _to_clean_float64(r1, zero_is_nodata=zero_is_nodata)

    valid0 = np.isfinite(a0)
    valid1 = np.isfinite(a1)
    both = valid0 & valid1
    only0 = valid0 & ~valid1
    only1 = ~valid0 & valid1

    combined = np.full(a0.shape, np.nan, dtype=np.float64)
    combined[both] = (1.0 / 3.0) * a0[both] + (2.0 / 3.0) * a1[both]
    combined[only0] = a0[only0]
    combined[only1] = a1[only1]
    combined /= float(divisor)

    out = np.where(np.isfinite(combined), combined, _OUTPUT_NODATA).astype(np.float32)

    ifd = TiffImagePlugin.ImageFileDirectory_v2()
    ifd[TAG_MODEL_PIXEL_SCALE] = (r0.scale_x, r0.scale_y, 0.0)
    ifd.tagtype[TAG_MODEL_PIXEL_SCALE] = TiffTags.DOUBLE
    ifd[TAG_MODEL_TIEPOINT] = (0.0, 0.0, 0.0, r0.lon0, r0.lat0, 0.0)
    ifd.tagtype[TAG_MODEL_TIEPOINT] = TiffTags.DOUBLE
    ifd[TAG_GDAL_NODATA] = str(_OUTPUT_NODATA)
    ifd.tagtype[TAG_GDAL_NODATA] = TiffTags.ASCII

    dst_path = Path(dst_path)
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(np.ascontiguousarray(out), mode="F").save(
        dst_path, format="TIFF", tiffinfo=ifd
    )
    return dst_path


def fetch_soilgrids_sea(
    out_dir: Path,
    bbox: tuple[float, float, float, float],
    width: int = 680,
    height: int = 720,
    depths: tuple[str, ...] = ("0-5cm", "5-15cm"),
    overwrite: bool = False,
    region_tag: str = "sea",
) -> dict[str, Path]:
    min_lon, min_lat, max_lon, max_lat = bbox
    if min_lon >= max_lon or min_lat >= max_lat:
        raise ValueError(f"Invalid bounding box {bbox}")
    if len(depths) != 2:
        raise ValueError(f"Expected exactly 2 topsoil depths, got {depths!r}")

    out_dir = Path(out_dir)
    raw_depth_dir = out_dir / "raw_depths"
    results: dict[str, Path] = {}

    for prop, divisor in SOILGRIDS_PROPERTIES.items():
        combined_path = out_dir / f"{prop}_0-15cm_mean_{region_tag}.tif"
        if combined_path.exists() and not overwrite:
            results[prop] = combined_path
            continue

        depth_paths: list[Path] = []
        for depth in depths:
            params = [
                ("map", f"/map/{prop}.map"),
                ("SERVICE", "WCS"),
                ("VERSION", "2.0.1"),
                ("REQUEST", "GetCoverage"),
                ("COVERAGEID", f"{prop}_{depth}_mean"),
                ("FORMAT", "image/tiff"),
                ("SUBSETTINGCRS", "http://www.opengis.net/def/crs/EPSG/0/4326"),
                ("OUTPUTCRS", "http://www.opengis.net/def/crs/EPSG/0/4326"),
                ("SUBSET", f"Long({min_lon},{max_lon})"),
                ("SUBSET", f"Lat({min_lat},{max_lat})"),
                ("SCALESIZE", f"Long({width}),Lat({height})"),
            ]
            depth_path = raw_depth_dir / f"{prop}_{depth}_mean_{region_tag}.tif"
            download_file(
                SOILGRIDS_WCS_URL,
                depth_path,
                params=params,
                expected_magic=_TIFF_MAGIC,
                overwrite=overwrite,
            )
            depth_paths.append(depth_path)

        combine_topsoil_depths(
            tif_0_5=depth_paths[0],
            tif_5_15=depth_paths[1],
            dst_path=combined_path,
            divisor=divisor,
            zero_is_nodata=(prop in ZERO_AS_NODATA_PROPS),
        )
        results[prop] = combined_path

    return results


def fetch_soilgrids_tiles(
    out_dir: Path,
    tiles: dict[str, tuple[float, float, float, float]],
    width: int = 400,
    height: int = 300,
    depths: tuple[str, ...] = ("0-5cm", "5-15cm"),
    overwrite: bool = False,
) -> dict[str, dict[str, Path]]:
    """Fetch depth-weighted SoilGrids GeoTIFFs for multiple named tropical tiles."""
    out_dir = Path(out_dir)
    tile_paths: dict[str, dict[str, Path]] = {}
    for tile_name, tile_bbox in tiles.items():
        tile_paths[tile_name] = fetch_soilgrids_sea(
            out_dir=out_dir / tile_name,
            bbox=tuple(float(v) for v in tile_bbox),
            width=width,
            height=height,
            depths=depths,
            overwrite=overwrite,
            region_tag=tile_name,
        )
    return tile_paths


def _sample_soilgrids_dict(
    lons_arr: np.ndarray,
    lats_arr: np.ndarray,
    soilgrids_tifs: dict[str, Path],
) -> dict[str, np.ndarray]:
    sampled: dict[str, np.ndarray] = {}
    for prop, col_name in SOILGRIDS_COL_MAP.items():
        raster = GeoTiffRaster.from_file(soilgrids_tifs[prop])
        nodata_vals = (0.0,) if prop in ZERO_AS_NODATA_PROPS else ()
        sampled[col_name] = raster.sample(
            lons_arr, lats_arr, nodata_values=nodata_vals
        ).astype(np.float32, copy=False)

    ocean_mask = np.isnan(sampled["soil_ph"])
    if np.any(ocean_mask):
        for col_name in _OCEAN_MASK_DEPENDENT_COLS:
            arr = sampled[col_name].copy()
            arr[ocean_mask] = np.nan
            sampled[col_name] = arr
    return sampled


def sample_environment_features(
    lons: np.ndarray,
    lats: np.ndarray,
    worldclim_tifs: dict[str, Path],
    soilgrids_tifs: dict[str, Path],
) -> pd.DataFrame:
    lons_arr = np.asarray(lons, dtype=np.float64).ravel()
    lats_arr = np.asarray(lats, dtype=np.float64).ravel()

    sampled: dict[str, np.ndarray] = {}
    for key in _WORLDCLIM_KEYS:
        raster = GeoTiffRaster.from_file(worldclim_tifs[key])
        sampled[key] = raster.sample(lons_arr, lats_arr).astype(np.float32, copy=False)

    sampled.update(_sample_soilgrids_dict(lons_arr, lats_arr, soilgrids_tifs))
    return pd.DataFrame({col: sampled[col] for col in ENV_FEATURE_COLS})


def sample_environment_features_multi_tile(
    lons: np.ndarray,
    lats: np.ndarray,
    worldclim_tifs: dict[str, Path],
    sea_soilgrids_tifs: dict[str, Path],
    tropical_soilgrids_tiles: dict[str, dict[str, Path]] | None = None,
    sea_bbox: tuple[float, float, float, float] = (92.0, -10.0, 126.0, 26.0),
    tropical_worldclim_tifs: dict[str, Path] | None = None,
) -> pd.DataFrame:
    """Sample SEA points from high-res SEA SoilGrids and out-of-SEA points from tropical tiles."""
    lons_arr = np.asarray(lons, dtype=np.float64).ravel()
    lats_arr = np.asarray(lats, dtype=np.float64).ravel()
    n_pts = len(lons_arr)

    if not tropical_soilgrids_tiles and tropical_worldclim_tifs is None:
        return sample_environment_features(
            lons=lons_arr,
            lats=lats_arr,
            worldclim_tifs=worldclim_tifs,
            soilgrids_tifs=sea_soilgrids_tifs,
        )

    sampled: dict[str, np.ndarray] = {}
    for key in _WORLDCLIM_KEYS:
        raster = GeoTiffRaster.from_file(worldclim_tifs[key])
        vals = raster.sample(lons_arr, lats_arr).astype(np.float32, copy=True)
        if tropical_worldclim_tifs is not None and key in tropical_worldclim_tifs:
            miss = np.isnan(vals)
            if np.any(miss):
                t_raster = GeoTiffRaster.from_file(tropical_worldclim_tifs[key])
                vals[miss] = t_raster.sample(lons_arr[miss], lats_arr[miss]).astype(
                    np.float32, copy=False
                )
        sampled[key] = vals

    for col_name in SOILGRIDS_COL_MAP.values():
        sampled[col_name] = np.full(n_pts, np.nan, dtype=np.float32)

    min_lon, min_lat, max_lon, max_lat = sea_bbox
    in_sea = (
        (lons_arr >= min_lon)
        & (lons_arr <= max_lon)
        & (lats_arr >= min_lat)
        & (lats_arr <= max_lat)
    )

    if np.any(in_sea):
        sea_soil = _sample_soilgrids_dict(
            lons_arr[in_sea], lats_arr[in_sea], sea_soilgrids_tifs
        )
        for col_name, vals in sea_soil.items():
            sampled[col_name][in_sea] = vals

    out_sea_idx = np.flatnonzero(~in_sea)
    if out_sea_idx.size > 0 and tropical_soilgrids_tiles:
        for tile_tifs in tropical_soilgrids_tiles.values():
            still_missing = out_sea_idx[np.isnan(sampled["soil_ph"][out_sea_idx])]
            if still_missing.size == 0:
                break
            tile_soil = _sample_soilgrids_dict(
                lons_arr[still_missing], lats_arr[still_missing], tile_tifs
            )
            valid_tile = np.isfinite(tile_soil["soil_ph"])
            if np.any(valid_tile):
                fill_idx = still_missing[valid_tile]
                for col_name, vals in tile_soil.items():
                    sampled[col_name][fill_idx] = vals[valid_tile]

    return pd.DataFrame({col: sampled[col] for col in ENV_FEATURE_COLS})
