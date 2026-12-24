import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
from PIL import Image, TiffImagePlugin, TiffTags

from src.common.geotiff_sampler import GeoTiffRaster, clip_geotiff
from src.common.http_client import download_file

AI_PIPELINE_ROOT = Path(__file__).resolve().parents[1]

EXPECTED_CROPGRIDS_24 = {
    "rice",
    "maize",
    "rubber",
    "cassava",
    "cashew",
    "sugarcane",
    "groundnut",
    "coconut",
    "banana",
    "sweetpotato",
    "tea",
    "pepper",
    "mango",
    "onion",
    "cinnamon",
    "orange",
    "watermelon",
    "grapefruitetc",
    "pimento",
    "pineapple",
    "cabbage",
    "potato",
    "cauliflower",
    "cucumberetc",
}

EXPECTED_GBIF_5 = {
    "coffee_arabica",
    "coffee_robusta",
    "avocado",
    "dragon_fruit",
    "durian",
}


def _write_synthetic_geotiff(
    path: Path,
    arr: np.ndarray,
    lon0: float,
    lat0: float,
    scale_x: float,
    scale_y: float,
    nodata: str | None = None,
    mode: str = "F",
    tiepoint_ij: tuple[float, float] = (0.0, 0.0),
) -> Path:
    ifd = TiffImagePlugin.ImageFileDirectory_v2()
    ifd[33550] = (scale_x, scale_y, 0.0)
    ifd.tagtype[33550] = TiffTags.DOUBLE

    ti, tj = tiepoint_ij
    x0 = lon0 + ti * scale_x
    y0 = lat0 - tj * scale_y
    ifd[33922] = (ti, tj, 0.0, x0, y0, 0.0)
    ifd.tagtype[33922] = TiffTags.DOUBLE

    if nodata is not None:
        ifd[42113] = nodata
        ifd.tagtype[42113] = TiffTags.ASCII

    Image.fromarray(arr, mode=mode).save(path, format="TIFF", tiffinfo=ifd)
    return path


def test_sample_float32_in_bounds_out_of_bounds_and_nodata(tmp_path: Path) -> None:
    arr = np.array(
        [
            [10.5, -9999.0, 22.0, -3.4e38],
            [np.nan, 5.25, 0.0, 42.75],
            [-1.5, 8.0, 15.0, 100.0],
        ],
        dtype=np.float32,
    )
    tif_path = _write_synthetic_geotiff(
        tmp_path / "sample.tif",
        arr,
        lon0=102.0,
        lat0=20.0,
        scale_x=0.5,
        scale_y=0.5,
        nodata="-9999",
        mode="F",
        tiepoint_ij=(1.0, 1.0),
    )

    raster = GeoTiffRaster.from_file(tif_path)
    assert raster.shape == (3, 4)
    assert raster.data.dtype == np.float32
    assert raster.lon0 == pytest.approx(102.0)
    assert raster.lat0 == pytest.approx(20.0)
    assert raster.scale_x == pytest.approx(0.5)
    assert raster.scale_y == pytest.approx(0.5)
    assert raster.nodata == pytest.approx(-9999.0)

    lons = np.array(
        [
            102.25,  # (row=0, col=0) -> 10.5
            102.75,  # (row=0, col=1) -> -9999 -> NaN
            103.75,  # (row=0, col=3) -> -3.4e38 -> NaN
            102.25,  # (row=1, col=0) -> NaN -> NaN
            102.75,  # (row=1, col=1) -> 5.25
            103.25,  # (row=1, col=2) -> 0.0 (valid since nodata is -9999)
            102.25,  # (row=2, col=0) -> -1.5
            101.90,  # out of bounds west
            104.10,  # out of bounds east
            102.50,  # out of bounds north
            102.50,  # out of bounds south
        ],
        dtype=np.float64,
    )
    lats = np.array(
        [
            19.75,
            19.75,
            19.75,
            19.25,
            19.25,
            19.25,
            18.75,
            19.50,
            19.50,
            20.10,
            18.40,
        ],
        dtype=np.float64,
    )

    sampled = raster.sample(lons, lats)
    assert sampled.dtype == np.float32
    assert sampled.shape == (len(lons),)

    assert sampled[0] == pytest.approx(10.5)
    assert np.isnan(sampled[1])
    assert np.isnan(sampled[2])
    assert np.isnan(sampled[3])
    assert sampled[4] == pytest.approx(5.25)
    assert sampled[5] == pytest.approx(0.0)
    assert sampled[6] == pytest.approx(-1.5)
    assert np.all(np.isnan(sampled[7:]))


def test_sample_treats_explicit_zero_nodata_as_nan(tmp_path: Path) -> None:
    arr = np.array([[0.0, 12.5], [7.25, 0.0]], dtype=np.float32)

    # Case 1: no GDAL_NODATA tag, caller passes nodata_values=(0.0,)
    tif_no_tag = _write_synthetic_geotiff(
        tmp_path / "zero_explicit.tif",
        arr,
        lon0=105.0,
        lat0=15.0,
        scale_x=1.0,
        scale_y=1.0,
        nodata=None,
        mode="F",
    )
    raster_no_tag = GeoTiffRaster.from_file(tif_no_tag)
    assert raster_no_tag.nodata is None

    lons = np.array([105.5, 106.5, 105.5, 106.5])
    lats = np.array([14.5, 14.5, 13.5, 13.5])

    vals = raster_no_tag.sample(lons, lats, nodata_values=(0.0,))
    assert np.isnan(vals[0])
    assert vals[1] == pytest.approx(12.5)
    assert vals[2] == pytest.approx(7.25)
    assert np.isnan(vals[3])

    # Case 2: GDAL_NODATA="0" tag present in TIFF
    tif_zero_tag = _write_synthetic_geotiff(
        tmp_path / "zero_tag.tif",
        arr,
        lon0=105.0,
        lat0=15.0,
        scale_x=1.0,
        scale_y=1.0,
        nodata="0",
        mode="F",
    )
    raster_zero_tag = GeoTiffRaster.from_file(tif_zero_tag)
    assert raster_zero_tag.nodata == pytest.approx(0.0)

    vals_tag = raster_zero_tag.sample(lons, lats)
    assert np.isnan(vals_tag[0])
    assert vals_tag[1] == pytest.approx(12.5)
    assert vals_tag[2] == pytest.approx(7.25)
    assert np.isnan(vals_tag[3])


def test_clip_geotiff_preserves_georeferencing(tmp_path: Path) -> None:
    # Float32 raster: 6 rows x 8 cols covering lon [100, 108], lat [14, 20]
    arr_f = np.arange(48, dtype=np.float32).reshape(6, 8) * 1.5
    src_f = _write_synthetic_geotiff(
        tmp_path / "src_f.tif",
        arr_f,
        lon0=100.0,
        lat0=20.0,
        scale_x=1.0,
        scale_y=1.0,
        nodata="-9999",
        mode="F",
    )
    dst_f = tmp_path / "clipped" / "dst_f.tif"
    bbox = (102.0, 15.0, 106.0, 18.0)

    out_path = clip_geotiff(src_f, dst_f, bbox)
    assert out_path == dst_f
    assert dst_f.exists()

    with Image.open(dst_f) as im:
        assert im.mode == "F"

    orig = GeoTiffRaster.from_file(src_f)
    clipped = GeoTiffRaster.from_file(dst_f)

    assert clipped.shape == (3, 4)
    assert clipped.lon0 == pytest.approx(102.0)
    assert clipped.lat0 == pytest.approx(18.0)
    assert clipped.scale_x == pytest.approx(1.0)
    assert clipped.scale_y == pytest.approx(1.0)
    assert clipped.nodata == pytest.approx(-9999.0)

    inside_lons = np.array([102.5, 103.5, 105.5, 104.2])
    inside_lats = np.array([17.5, 16.5, 15.5, 16.1])
    np.testing.assert_allclose(
        clipped.sample(inside_lons, inside_lats),
        orig.sample(inside_lons, inside_lats),
    )

    outside_lons = np.array([101.5, 106.5])
    outside_lats = np.array([16.5, 16.5])
    assert np.all(np.isnan(clipped.sample(outside_lons, outside_lats)))

    # Int32 raster mode preservation
    arr_i = np.arange(48, dtype=np.int32).reshape(6, 8)
    src_i = _write_synthetic_geotiff(
        tmp_path / "src_i.tif",
        arr_i,
        lon0=100.0,
        lat0=20.0,
        scale_x=1.0,
        scale_y=1.0,
        nodata="-32768",
        mode="I",
    )
    dst_i = tmp_path / "dst_i.tif"
    clip_geotiff(src_i, dst_i, bbox)
    with Image.open(dst_i) as im_i:
        assert im_i.mode == "I"
    clipped_i = GeoTiffRaster.from_file(dst_i)
    orig_i = GeoTiffRaster.from_file(src_i)
    np.testing.assert_allclose(
        clipped_i.sample(inside_lons, inside_lats),
        orig_i.sample(inside_lons, inside_lats),
    )


def test_download_file_rejects_bad_magic_and_cleans_part(tmp_path: Path) -> None:
    xml_error = b'<?xml version="1.0" encoding="UTF-8"?><ServiceExceptionReport>Bad bbox</ServiceExceptionReport>'

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.iter_content.return_value = [xml_error]
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.__exit__.return_value = False

    dest = tmp_path / "soil_ph.tif"
    part = dest.with_suffix(dest.suffix + ".part")

    with patch("src.common.http_client.requests.get", return_value=mock_resp) as mock_get:
        with pytest.raises(ValueError, match="magic"):
            download_file(
                "https://example.org/wcs/soil.tif",
                dest,
                expected_magic=b"II*",
            )
        assert mock_get.call_count == 1

    assert not dest.exists()
    assert not part.exists()


def test_configs_valid_schema() -> None:
    regions_path = AI_PIPELINE_ROOT / "config" / "regions.json"
    crops_path = AI_PIPELINE_ROOT / "config" / "crops_vn_core.json"

    regions = json.loads(regions_path.read_text(encoding="utf-8"))
    assert regions["SEA_TRAIN"] == [92.0, -10.0, 126.0, 26.0]
    assert regions["VN_CORE"] == [102.0, 8.0, 110.0, 24.0]
    assert regions["TROPICAL_BELT"] == [-115.0, -25.0, 155.0, 30.0]
    assert regions["TROPICAL_SOIL_TILES"] == {
        "americas": [-115.0, -25.0, -35.0, 30.0],
        "africa": [-20.0, -25.0, 55.0, 25.0],
        "asia_pacific": [65.0, -20.0, 155.0, 30.0],
    }
    assert regions["GRID_RES_DEG"] == 0.05

    crops = json.loads(crops_path.read_text(encoding="utf-8"))
    assert isinstance(crops, list)
    assert len(crops) == 29

    required_keys = {
        "crop_id",
        "name_vi",
        "group",
        "scientific_name",
        "gbif_synonyms",
        "cropgrids_name",
        "label_strategy",
    }

    crop_ids = [c["crop_id"] for c in crops]
    assert len(set(crop_ids)) == 29

    cropgrids_crops = []
    gbif_crops = []
    by_id = {}
    for crop in crops:
        assert required_keys.issubset(set(crop.keys()))
        assert isinstance(crop["crop_id"], str) and crop["crop_id"]
        assert isinstance(crop["name_vi"], str) and crop["name_vi"]
        assert isinstance(crop["group"], str) and crop["group"]
        assert isinstance(crop["scientific_name"], str) and crop["scientific_name"]
        assert isinstance(crop["gbif_synonyms"], list)
        assert all(isinstance(s, str) for s in crop["gbif_synonyms"])
        assert crop["label_strategy"] in {"cropgrids", "gbif", "both"}
        by_id[crop["crop_id"]] = crop

        if crop["label_strategy"] == "cropgrids":
            assert isinstance(crop["cropgrids_name"], str) and crop["cropgrids_name"]
            cropgrids_crops.append(crop)
        elif crop["label_strategy"] == "gbif":
            assert crop["cropgrids_name"] is None
            assert crop.get("gbif_scope") == "tropical_belt"
            gbif_crops.append(crop)

    assert len(cropgrids_crops) == 24
    assert len(gbif_crops) == 5
    assert {c["cropgrids_name"] for c in cropgrids_crops} == EXPECTED_CROPGRIDS_24
    assert {c["crop_id"] for c in gbif_crops} == EXPECTED_GBIF_5
    assert by_id["coffee_arabica"]["scientific_name"] == "Coffea arabica"
    assert by_id["coffee_robusta"]["scientific_name"] == "Coffea canephora"
    assert "Coffea robusta" in by_id["coffee_robusta"]["gbif_synonyms"]
    assert by_id["dragon_fruit"]["scientific_name"] == "Selenicereus undatus"
    assert "Hylocereus undatus" in by_id["dragon_fruit"]["gbif_synonyms"]
