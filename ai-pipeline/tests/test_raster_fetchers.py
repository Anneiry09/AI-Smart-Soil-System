from __future__ import annotations

import shutil
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
from PIL import Image, TiffImagePlugin, TiffTags

from src.common.geotiff_sampler import GeoTiffRaster
from src.crop_sdm.fetch_soilgrids import (
    ENV_FEATURE_COLS,
    SOILGRIDS_COL_MAP,
    combine_topsoil_depths,
    fetch_soilgrids_sea,
    fetch_soilgrids_tiles,
    sample_environment_features,
    sample_environment_features_multi_tile,
)
from src.crop_sdm.fetch_worldclim import (
    WORLDCLIM_BIO_IDS,
    fetch_worldclim_sea,
)


def _write_geotiff(
    path: Path,
    arr: np.ndarray,
    lon0: float,
    lat0: float,
    scale_x: float,
    scale_y: float,
    nodata: str | None = None,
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
    Image.fromarray(arr, mode=mode).save(path, format="TIFF", tiffinfo=ifd)
    return path


def test_soilgrids_rejects_xml_error_payload(tmp_path: Path) -> None:
    xml_payload = b"<?xml version='1.0'?><ExceptionReport>bad</ExceptionReport>"

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.iter_content.return_value = [xml_payload]
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.__exit__.return_value = False

    out_dir = tmp_path / "soilgrids"

    with patch("src.common.http_client.requests.get", return_value=mock_resp):
        with pytest.raises(ValueError, match="magic"):
            fetch_soilgrids_sea(
                out_dir=out_dir,
                bbox=(102.0, 8.0, 110.0, 24.0),
                width=16,
                height=16,
            )

    assert list(out_dir.rglob("*.tif")) == []
    assert list(out_dir.rglob("*.part")) == []


def test_soilgrids_topsoil_depth_weighting_and_unit_scaling(tmp_path: Path) -> None:
    # Pixels:
    # (0, 0): land 0-5cm=60, 5-15cm=66 -> (1/3*60 + 2/3*66) / 10 = 6.4
    # (0, 1): ocean 0, 0 -> NaN
    # (1, 0): single-layer fallback 0-5cm=55, 5-15cm=0 -> 55 / 10 = 5.5
    # (1, 1): negative nodata -32768, 70 -> fallback to 70 / 10 = 7.0
    arr_0_5 = np.array([[60, 0], [55, -32768]], dtype=np.int32)
    arr_5_15 = np.array([[66, 0], [0, 70]], dtype=np.int32)

    tif_0_5 = _write_geotiff(
        tmp_path / "phh2o_0-5cm.tif",
        arr_0_5,
        lon0=104.0,
        lat0=12.0,
        scale_x=1.0,
        scale_y=1.0,
        nodata="-32768",
        mode="I",
    )
    tif_5_15 = _write_geotiff(
        tmp_path / "phh2o_5-15cm.tif",
        arr_5_15,
        lon0=104.0,
        lat0=12.0,
        scale_x=1.0,
        scale_y=1.0,
        nodata="-32768",
        mode="I",
    )

    dst = tmp_path / "combined" / "phh2o_0-15cm_mean_sea.tif"
    out = combine_topsoil_depths(
        tif_0_5=tif_0_5,
        tif_5_15=tif_5_15,
        dst_path=dst,
        divisor=10.0,
        zero_is_nodata=True,
    )

    assert out == dst
    assert dst.exists()

    raster = GeoTiffRaster.from_file(dst)
    assert raster.shape == (2, 2)
    assert raster.lon0 == pytest.approx(104.0)
    assert raster.lat0 == pytest.approx(12.0)
    assert raster.scale_x == pytest.approx(1.0)
    assert raster.scale_y == pytest.approx(1.0)
    assert raster.nodata == pytest.approx(-9999.0)

    lons = np.array([104.5, 105.5, 104.5, 105.5])
    lats = np.array([11.5, 11.5, 10.5, 10.5])
    sampled = raster.sample(lons, lats)

    assert sampled[0] == pytest.approx(6.4, abs=1e-5)
    assert np.isnan(sampled[1])
    assert sampled[2] == pytest.approx(5.5, abs=1e-5)
    assert sampled[3] == pytest.approx(7.0, abs=1e-5)


def test_worldclim_extracts_exact_bio_ids_and_clips(tmp_path: Path) -> None:
    fixtures_dir = tmp_path / "fixtures"
    bio_zip_src = fixtures_dir / "wc2.1_10m_bio.zip"
    elev_zip_src = fixtures_dir / "wc2.1_10m_elev.zip"
    fixtures_dir.mkdir(parents=True, exist_ok=True)

    # Global-like grid: 6 rows x 8 cols, lon [100, 108], lat [14, 20], 1 deg pixels
    with zipfile.ZipFile(bio_zip_src, "w") as zf:
        for k in range(1, 20):
            tif_tmp = fixtures_dir / f"wc2.1_10m_bio_{k}.tif"
            # Distinct value per bio_k plus spatial offset so clipping & ID matching are both verified
            base = np.arange(48, dtype=np.float32).reshape(6, 8)
            arr = base + float(k * 100)
            _write_geotiff(
                tif_tmp,
                arr,
                lon0=100.0,
                lat0=20.0,
                scale_x=1.0,
                scale_y=1.0,
                nodata="-9999",
                mode="F",
            )
            zf.write(tif_tmp, arcname=f"wc2.1_10m_bio_{k}.tif")
            tif_tmp.unlink()

    with zipfile.ZipFile(elev_zip_src, "w") as zf:
        elev_tmp = fixtures_dir / "wc2.1_10m_elev.tif"
        arr_elev = np.arange(48, dtype=np.float32).reshape(6, 8) + 500.0
        _write_geotiff(
            elev_tmp,
            arr_elev,
            lon0=100.0,
            lat0=20.0,
            scale_x=1.0,
            scale_y=1.0,
            nodata="-9999",
            mode="F",
        )
        zf.write(elev_tmp, arcname="wc2.1_10m_elev.tif")
        elev_tmp.unlink()

    def fake_download(url: str, dest: Path, expected_magic=None, overwrite: bool = False, **kwargs) -> Path:
        assert expected_magic == b"PK\x03\x04"
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if url.endswith("wc2.1_10m_bio.zip"):
            shutil.copy2(bio_zip_src, dest)
        elif url.endswith("wc2.1_10m_elev.zip"):
            shutil.copy2(elev_zip_src, dest)
        else:
            raise AssertionError(f"Unexpected URL: {url}")
        return dest

    raw_dir = tmp_path / "raw"
    clipped_dir = tmp_path / "clipped"
    bbox = (102.0, 15.0, 106.0, 18.0)

    with patch("src.crop_sdm.fetch_worldclim.download_file", side_effect=fake_download) as mock_dl:
        result = fetch_worldclim_sea(
            raw_dir=raw_dir,
            clipped_dir=clipped_dir,
            bbox=bbox,
            resolution="10m",
        )
        assert mock_dl.call_count == 2

    expected_keys = {f"bio{k}" for k in WORLDCLIM_BIO_IDS} | {"elev_m"}
    assert set(result.keys()) == expected_keys
    assert len(result) == 10

    # No extracted global .tif files should linger in raw_dir; zips stay cached
    assert list(raw_dir.rglob("*.tif")) == []
    assert (raw_dir / "wc2.1_10m_bio.zip").exists()
    assert (raw_dir / "wc2.1_10m_elev.zip").exists()

    # Verify clipped sampling inside and outside bbox; pixel (lon=102.5, lat=17.5) is original (row=2, col=2) -> index 18
    test_lon = np.array([102.5, 100.5])
    test_lat = np.array([17.5, 19.5])

    for k in WORLDCLIM_BIO_IDS:
        key = f"bio{k}"
        tif_path = result[key]
        assert tif_path == clipped_dir / f"{key}_10m_sea.tif"
        assert tif_path.exists()
        r = GeoTiffRaster.from_file(tif_path)
        assert r.shape == (3, 4)
        vals = r.sample(test_lon, test_lat)
        assert vals[0] == pytest.approx(float(k * 100 + 18))
        assert np.isnan(vals[1])

    elev_raster = GeoTiffRaster.from_file(result["elev_m"])
    assert elev_raster.shape == (3, 4)
    elev_vals = elev_raster.sample(test_lon, test_lat)
    assert elev_vals[0] == pytest.approx(518.0)
    assert np.isnan(elev_vals[1])

    # Cached call with overwrite=False must return immediately without downloading
    with patch("src.crop_sdm.fetch_worldclim.download_file") as mock_dl_cached:
        result_cached = fetch_worldclim_sea(
            raw_dir=raw_dir,
            clipped_dir=clipped_dir,
            bbox=bbox,
            resolution="10m",
            overwrite=False,
        )
        mock_dl_cached.assert_not_called()
    assert result_cached == result


def test_sample_environment_features_returns_exact_17_columns_and_masks_ocean(tmp_path: Path) -> None:
    # 1 row x 2 cols: col 0 = land (105.5, 10.5), col 1 = ocean (106.5, 10.5)
    wc_dir = tmp_path / "wc"
    sg_dir = tmp_path / "sg"

    wc_values = {
        "bio1": 27.0,
        "bio4": 150.0,
        "bio5": 34.0,
        "bio6": 21.0,
        "bio12": 1800.0,
        "bio14": 25.0,
        "bio15": 65.0,
        "bio18": 700.0,
        "bio19": 120.0,
        "elev_m": 45.0,
    }
    worldclim_tifs: dict[str, Path] = {}
    for key, val in wc_values.items():
        arr = np.array([[val, val + 1.0]], dtype=np.float32)
        worldclim_tifs[key] = _write_geotiff(
            wc_dir / f"{key}_5m_sea.tif",
            arr,
            lon0=105.0,
            lat0=11.0,
            scale_x=1.0,
            scale_y=1.0,
            nodata="-9999",
            mode="F",
        )

    sg_land = {
        "phh2o": 6.2,
        "clay": 35.0,
        "sand": 40.0,
        "silt": 25.0,
        "soc": 18.5,
        "cec": 14.2,
        "bdod": 1.35,
    }
    # Ocean pixel has soil_ph=-9999 (NaN), bdod/cec=-9999 (NaN),
    # while clay/sand/silt/soc carry raw ocean zeros (0.0) that MUST be masked to NaN!
    sg_ocean = {
        "phh2o": -9999.0,
        "clay": 0.0,
        "sand": 0.0,
        "silt": 0.0,
        "soc": 0.0,
        "cec": -9999.0,
        "bdod": -9999.0,
    }
    soilgrids_tifs: dict[str, Path] = {}
    for prop, land_val in sg_land.items():
        arr = np.array([[land_val, sg_ocean[prop]]], dtype=np.float32)
        soilgrids_tifs[prop] = _write_geotiff(
            sg_dir / f"{prop}_0-15cm_mean_sea.tif",
            arr,
            lon0=105.0,
            lat0=11.0,
            scale_x=1.0,
            scale_y=1.0,
            nodata="-9999",
            mode="F",
        )

    lons = np.array([105.5, 106.5])
    lats = np.array([10.5, 10.5])

    df = sample_environment_features(
        lons=lons,
        lats=lats,
        worldclim_tifs=worldclim_tifs,
        soilgrids_tifs=soilgrids_tifs,
    )

    assert list(df.columns) == ENV_FEATURE_COLS
    assert len(df.columns) == 17
    assert len(df) == 2
    for col in ENV_FEATURE_COLS:
        assert df[col].dtype == np.float32

    # Land row (index 0)
    for key, val in wc_values.items():
        assert df.loc[0, key] == pytest.approx(val, abs=1e-5)
    for prop, col_name in SOILGRIDS_COL_MAP.items():
        assert df.loc[0, col_name] == pytest.approx(sg_land[prop], abs=1e-5)

    # Ocean row (index 1): WorldClim still sampled, SoilGrids masked to NaN (no zero leakage)
    assert df.loc[1, "bio1"] == pytest.approx(28.0, abs=1e-5)
    for soil_col in [
        "soil_ph",
        "soil_clay_pct",
        "soil_sand_pct",
        "soil_silt_pct",
        "soil_soc_gkg",
        "soil_cec_cmolkg",
        "soil_bdod_gcm3",
    ]:
        assert np.isnan(df.loc[1, soil_col]), f"Expected NaN for ocean pixel in {soil_col}"


def test_worldclim_clips_tropical_belt_reusing_cached_zip(tmp_path: Path) -> None:
    raw_dir = tmp_path / "raw"
    clipped_dir = tmp_path / "clipped_tropical"
    raw_dir.mkdir(parents=True, exist_ok=True)

    # Create cached global-like zips spanning [-120, 160] x [-30, 35] at 5-deg pixels (13 rows x 56 cols)
    with zipfile.ZipFile(raw_dir / "wc2.1_5m_bio.zip", "w") as zf:
        for k in range(1, 20):
            tif_tmp = tmp_path / f"wc2.1_5m_bio_{k}.tif"
            arr = np.full((13, 56), float(k * 10), dtype=np.float32)
            _write_geotiff(
                tif_tmp,
                arr,
                lon0=-120.0,
                lat0=35.0,
                scale_x=5.0,
                scale_y=5.0,
                nodata="-9999",
                mode="F",
            )
            zf.write(tif_tmp, arcname=f"wc2.1_5m_bio_{k}.tif")
            tif_tmp.unlink()

    with zipfile.ZipFile(raw_dir / "wc2.1_5m_elev.zip", "w") as zf:
        elev_tmp = tmp_path / "wc2.1_5m_elev.tif"
        arr_e = np.full((13, 56), 1234.0, dtype=np.float32)
        _write_geotiff(
            elev_tmp,
            arr_e,
            lon0=-120.0,
            lat0=35.0,
            scale_x=5.0,
            scale_y=5.0,
            nodata="-9999",
            mode="F",
        )
        zf.write(elev_tmp, arcname="wc2.1_5m_elev.tif")
        elev_tmp.unlink()

    tropical_bbox = (-115.0, -25.0, 155.0, 30.0)
    with patch("src.crop_sdm.fetch_worldclim.download_file") as mock_dl:
        mock_dl.side_effect = lambda url, dest, **kw: Path(dest)
        out = fetch_worldclim_sea(
            raw_dir=raw_dir,
            clipped_dir=clipped_dir,
            bbox=tropical_bbox,
            resolution="5m",
            region_tag="tropical",
        )
        assert mock_dl.call_count == 2

    assert out["bio1"] == clipped_dir / "bio1_5m_tropical.tif"
    assert out["elev_m"] == clipped_dir / "elev_m_5m_tropical.tif"
    r_bio1 = GeoTiffRaster.from_file(out["bio1"])
    # Points in Americas (-75, 5), Africa (36, -1), SEA (108, 12) all sampled cleanly
    vals = r_bio1.sample(np.array([-75.0, 36.0, 108.0]), np.array([5.0, -1.0, 12.0]))
    np.testing.assert_allclose(vals, np.array([10.0, 10.0, 10.0]))


def test_fetch_soilgrids_tiles_and_sample_multi_tile(tmp_path: Path) -> None:
    # Build synthetic WorldClim covering global tropical belt [-115, 155] x [-25, 30]
    wc_dir = tmp_path / "wc"
    wc_tifs: dict[str, Path] = {}
    for key in [f"bio{k}" for k in WORLDCLIM_BIO_IDS] + ["elev_m"]:
        arr = np.full((6, 27), 22.0, dtype=np.float32)
        wc_tifs[key] = _write_geotiff(
            wc_dir / f"{key}.tif",
            arr,
            lon0=-115.0,
            lat0=35.0,
            scale_x=10.0,
            scale_y=10.0,
            nodata="-9999",
            mode="F",
        )

    def _make_sg_tile(
        tile_dir: Path,
        lon0: float,
        lat0: float,
        sx: float,
        sy: float,
        ph_grid: np.ndarray,
    ) -> dict[str, Path]:
        tifs: dict[str, Path] = {}
        for prop in SOILGRIDS_COL_MAP:
            arr = ph_grid.copy() if prop == "phh2o" else np.full_like(ph_grid, 25.0)
            tifs[prop] = _write_geotiff(
                tile_dir / f"{prop}.tif",
                arr,
                lon0=lon0,
                lat0=lat0,
                scale_x=sx,
                scale_y=sy,
                nodata="-9999",
                mode="F",
            )
        return tifs

    # SEA tile [92, 126] x [-10, 26]: left half land (pH=5.5), right half ocean (-9999)
    sea_tifs = _make_sg_tile(
        tmp_path / "sg_sea",
        lon0=92.0,
        lat0=26.0,
        sx=17.0,
        sy=36.0,
        ph_grid=np.array([[5.5, -9999.0]], dtype=np.float32),
    )
    # Americas tile [-115, -35] x [-25, 30]: pH=6.4
    americas_tifs = _make_sg_tile(
        tmp_path / "sg_am",
        lon0=-115.0,
        lat0=30.0,
        sx=80.0,
        sy=55.0,
        ph_grid=np.array([[6.4]], dtype=np.float32),
    )
    # Asia-Pacific tile [65, 155] x [-20, 30]: pH=7.1 everywhere (must NOT overwrite SEA ocean!)
    apac_tifs = _make_sg_tile(
        tmp_path / "sg_apac",
        lon0=65.0,
        lat0=30.0,
        sx=90.0,
        sy=50.0,
        ph_grid=np.array([[7.1]], dtype=np.float32),
    )

    lons = np.array([100.0, 120.0, -75.0, 77.0])  # SEA land, SEA ocean, Colombia, India (APAC outside SEA)
    lats = np.array([12.0, 12.0, 5.0, 15.0])

    df = sample_environment_features_multi_tile(
        lons=lons,
        lats=lats,
        worldclim_tifs=wc_tifs,
        sea_soilgrids_tifs=sea_tifs,
        tropical_soilgrids_tiles={"americas": americas_tifs, "asia_pacific": apac_tifs},
        sea_bbox=(92.0, -10.0, 126.0, 26.0),
    )

    assert list(df.columns) == ENV_FEATURE_COLS
    assert df.loc[0, "soil_ph"] == pytest.approx(5.5, abs=1e-5)  # SEA high-res land
    assert np.isnan(df.loc[1, "soil_ph"])  # SEA ocean stays NaN (not leaked from APAC!)
    assert np.isnan(df.loc[1, "soil_clay_pct"])
    assert df.loc[2, "soil_ph"] == pytest.approx(6.4, abs=1e-5)  # Americas tile
    assert df.loc[3, "soil_ph"] == pytest.approx(7.1, abs=1e-5)  # APAC outside SEA

    # Verify fetch_soilgrids_tiles delegates cleanly per tile
    with patch("src.crop_sdm.fetch_soilgrids.fetch_soilgrids_sea") as mock_fetch:
        mock_fetch.side_effect = lambda out_dir, bbox, width, height, **kw: {
            "phh2o": Path(out_dir) / "phh2o.tif"
        }
        tiles_out = fetch_soilgrids_tiles(
            out_dir=tmp_path / "tiles_out",
            tiles={
                "americas": (-115.0, -25.0, -35.0, 30.0),
                "africa": (-20.0, -25.0, 55.0, 25.0),
            },
            width=400,
            height=300,
        )
        assert mock_fetch.call_count == 2
        assert set(tiles_out.keys()) == {"americas", "africa"}
