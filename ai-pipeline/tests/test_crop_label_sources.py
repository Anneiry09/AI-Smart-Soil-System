from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import h5py
import numpy as np
import pytest

from src.crop_sdm.fetch_cropgrids import (
    HttpRangeFile,
    fetch_cropgrids_sea,
    read_cropgrids_nc,
)
from src.crop_sdm.fetch_gbif import (
    fetch_gbif_occurrences,
    resolve_taxon_key,
    snap_to_grid,
)


def test_gbif_filters_fossils_high_uncertainty_and_thins_to_005_deg(tmp_path: Path) -> None:
    crops_cfg = [
        {
            "crop_id": "rice",
            "scientific_name": "Oryza sativa",
            "gbif_synonyms": [],
            "cropgrids_name": "rice",
            "label_strategy": "cropgrids",
        },
        {
            "crop_id": "dragon_fruit",
            "scientific_name": "Selenicereus undatus",
            "gbif_synonyms": ["Hylocereus undatus"],
            "cropgrids_name": None,
            "label_strategy": "gbif",
        },
    ]

    def fake_get(url: str, params: dict | None = None, timeout: float = 30.0, **kwargs):
        resp = MagicMock()
        resp.status_code = 200
        resp.raise_for_status.return_value = None
        params = params or {}

        if url.endswith("/species/match"):
            name = params.get("name")
            if name == "Selenicereus undatus":
                resp.json.return_value = {"matchType": "NONE"}
            elif name == "Hylocereus undatus":
                resp.json.return_value = {"matchType": "EXACT", "usageKey": 5384111}
            else:
                raise AssertionError(f"Unexpected species match name: {name}")
            return resp

        if url.endswith("/occurrence/search"):
            assert params.get("taxonKey") == 5384111
            assert params.get("hasCoordinate") == "true"
            assert params.get("hasGeospatialIssue") == "false"
            resp.json.return_value = {
                "endOfRecords": True,
                "results": [
                    # 1. Fossil specimen -> must be excluded
                    {
                        "key": 101,
                        "decimalLongitude": 105.015,
                        "decimalLatitude": 10.015,
                        "coordinateUncertaintyInMeters": 10.0,
                        "basisOfRecord": "FOSSIL_SPECIMEN",
                        "countryCode": "VN",
                        "year": 2022,
                    },
                    # 2. High uncertainty (> 10000 m) -> must be excluded
                    {
                        "key": 102,
                        "decimalLongitude": 105.018,
                        "decimalLatitude": 10.018,
                        "coordinateUncertaintyInMeters": 25000.0,
                        "basisOfRecord": "HUMAN_OBSERVATION",
                        "countryCode": "VN",
                        "year": 2023,
                    },
                    # 3-5. Three valid records in the same 0.05-deg cell (105.025, 10.025)
                    {
                        "key": 103,
                        "decimalLongitude": 105.010,
                        "decimalLatitude": 10.010,
                        "coordinateUncertaintyInMeters": 500.0,
                        "basisOfRecord": "HUMAN_OBSERVATION",
                        "countryCode": "VN",
                        "year": 2023,
                    },
                    {
                        "key": 104,
                        "decimalLongitude": 105.022,
                        "decimalLatitude": 10.028,
                        "coordinateUncertaintyInMeters": 50.0,
                        "basisOfRecord": "PRESERVED_SPECIMEN",
                        "countryCode": "VN",
                        "year": 2021,
                    },
                    {
                        "key": 105,
                        "decimalLongitude": 105.041,
                        "decimalLatitude": 10.044,
                        "coordinateUncertaintyInMeters": None,
                        "basisOfRecord": "HUMAN_OBSERVATION",
                        "countryCode": "VN",
                        "year": 2024,
                    },
                ],
            }
            return resp

        raise AssertionError(f"Unexpected GBIF URL: {url}")

    mock_session = MagicMock()
    mock_session.get.side_effect = fake_get

    # Direct unit checks for helper functions
    assert (
        resolve_taxon_key(
            "Selenicereus undatus",
            session=mock_session,
            synonyms=["Hylocereus undatus"],
        )
        == 5384111
    )
    snapped = snap_to_grid(np.array([105.010, 105.049, 10.000]), grid_deg=0.05)
    np.testing.assert_allclose(snapped, np.array([105.025, 105.025, 10.025]))

    out_csv = tmp_path / "gbif_occurrences.csv"
    with (
        patch("src.crop_sdm.fetch_gbif.requests.Session", return_value=mock_session),
        patch("src.crop_sdm.fetch_gbif.time.sleep"),
    ):
        df = fetch_gbif_occurrences(
            crops_cfg=crops_cfg,
            bbox=(102.0, 8.0, 110.0, 24.0),
            out_csv=out_csv,
            max_per_crop=1500,
            grid_deg=0.05,
            max_uncertainty_m=10000.0,
            overwrite=False,
        )

    expected_cols = [
        "crop_id",
        "gbif_id",
        "lon",
        "lat",
        "cell_lon",
        "cell_lat",
        "country",
        "year",
        "basis_of_record",
    ]
    assert list(df.columns) == expected_cols
    assert len(df) == 1
    row = df.iloc[0]
    assert row["crop_id"] == "dragon_fruit"
    assert int(row["gbif_id"]) == 104
    assert row["cell_lon"] == pytest.approx(105.025)
    assert row["cell_lat"] == pytest.approx(10.025)
    assert row["country"] == "VN"
    assert int(row["year"]) == 2021
    assert row["basis_of_record"] == "PRESERVED_SPECIMEN"
    assert out_csv.exists()

    # Cached read should not invoke network again
    with patch("src.crop_sdm.fetch_gbif.requests.Session") as mock_sess_cls:
        df_cached = fetch_gbif_occurrences(
            crops_cfg=crops_cfg,
            bbox=(102.0, 8.0, 110.0, 24.0),
            out_csv=out_csv,
            overwrite=False,
        )
        mock_sess_cls.assert_not_called()
    assert len(df_cached) == 1
    assert int(df_cached.iloc[0]["gbif_id"]) == 104


def test_gbif_merges_scientific_name_and_synonyms_with_tropical_bbox_and_retry(
    tmp_path: Path,
) -> None:
    crops_cfg = [
        {
            "crop_id": "dragon_fruit",
            "scientific_name": "Selenicereus undatus",
            "gbif_synonyms": ["Hylocereus undatus"],
            "cropgrids_name": None,
            "label_strategy": "gbif",
            "gbif_scope": "tropical_belt",
        },
    ]

    calls = {"search_attempts": 0, "queried_keys": [], "queried_lon_ranges": []}

    def fake_get(url: str, params: dict | None = None, timeout: float = 30.0, **kwargs):
        params = params or {}
        resp = MagicMock()
        resp.status_code = 200
        resp.headers = {}
        resp.raise_for_status.return_value = None

        if url.endswith("/species/match"):
            name = params.get("name")
            if name == "Selenicereus undatus":
                resp.json.return_value = {"matchType": "EXACT", "usageKey": 111111}
            elif name == "Hylocereus undatus":
                resp.json.return_value = {"matchType": "SYNONYM", "usageKey": 222222}
            else:
                raise AssertionError(f"Unexpected species match name: {name}")
            return resp

        if url.endswith("/occurrence/search"):
            calls["search_attempts"] += 1
            if calls["search_attempts"] == 1:
                resp.status_code = 429
                return resp

            tkey = params.get("taxonKey")
            calls["queried_keys"].append(tkey)
            calls["queried_lon_ranges"].append(params.get("decimalLongitude"))
            if tkey == 111111:
                resp.json.return_value = {
                    "endOfRecords": True,
                    "results": [
                        {
                            "key": 501,
                            "decimalLongitude": -99.12,
                            "decimalLatitude": 19.42,
                            "coordinateUncertaintyInMeters": 100.0,
                            "basisOfRecord": "HUMAN_OBSERVATION",
                            "countryCode": "MX",
                            "year": 2023,
                        },
                        {
                            "key": 502,
                            "decimalLongitude": 108.11,
                            "decimalLatitude": 10.92,
                            "coordinateUncertaintyInMeters": 500.0,
                            "basisOfRecord": "HUMAN_OBSERVATION",
                            "countryCode": "VN",
                            "year": 2022,
                        },
                    ],
                }
            elif tkey == 222222:
                resp.json.return_value = {
                    "endOfRecords": True,
                    "results": [
                        # Same 0.05-deg cell as 502 but lower uncertainty -> should win thinning!
                        {
                            "key": 503,
                            "decimalLongitude": 108.12,
                            "decimalLatitude": 10.91,
                            "coordinateUncertaintyInMeters": 25.0,
                            "basisOfRecord": "PRESERVED_SPECIMEN",
                            "countryCode": "VN",
                            "year": 2021,
                        },
                        # Distinct tropical Africa cell from synonym -> must be merged!
                        {
                            "key": 504,
                            "decimalLongitude": 36.82,
                            "decimalLatitude": -1.28,
                            "coordinateUncertaintyInMeters": 200.0,
                            "basisOfRecord": "HUMAN_OBSERVATION",
                            "countryCode": "KE",
                            "year": 2023,
                        },
                    ],
                }
            else:
                raise AssertionError(f"Unexpected taxonKey: {tkey}")
            return resp

        raise AssertionError(f"Unexpected GBIF URL: {url}")

    mock_session = MagicMock()
    mock_session.get.side_effect = fake_get

    out_csv = tmp_path / "gbif_tropical.csv"
    with (
        patch("src.crop_sdm.fetch_gbif.requests.Session", return_value=mock_session),
        patch("src.crop_sdm.fetch_gbif.time.sleep"),
    ):
        df = fetch_gbif_occurrences(
            crops_cfg=crops_cfg,
            bbox=(92.0, -10.0, 126.0, 26.0),
            out_csv=out_csv,
            max_per_crop=1500,
            tropical_bbox=(-115.0, -25.0, 155.0, 30.0),
            tropical_max_per_crop=3000,
            grid_deg=0.05,
            overwrite=True,
        )

    assert set(calls["queried_keys"]) == {111111, 222222}
    assert all(r == "-115.0,155.0" for r in calls["queried_lon_ranges"])
    assert calls["search_attempts"] == 3  # 1 retry on 429 + 2 successful searches
    assert len(df) == 3  # MX, VN (thinned), KE
    assert set(df["gbif_id"].astype(int).tolist()) == {501, 503, 504}


def test_cropgrids_slices_ascending_and_descending_lat_and_filters_sentinels(tmp_path: Path) -> None:
    raw_dir = tmp_path / "cropgrids_raw"
    raw_dir.mkdir(parents=True, exist_ok=True)

    lons = np.array([104.975, 105.025, 105.075, 105.125], dtype=np.float32)
    lats_asc = np.array([9.975, 10.025, 10.075, 10.125], dtype=np.float32)
    lats_desc = lats_asc[::-1].copy()

    # Inside bbox (105.0, 10.0, 105.1, 10.1) -> lons [105.025, 105.075] (cols 1, 2)
    # and lats [10.025, 10.075] (rows 1, 2 in ascending lat):
    #   (lat=10.025, lon=105.025): rice = -1.0 (ocean/NoData), coffee = -1.0 -> excluded!
    #   (lat=10.025, lon=105.075): rice = 25.0 (>=5 -> 1), coffee = 2.0 (<5 -> 0) -> active!
    #   (lat=10.075, lon=105.025): rice = 3.0 (<5 -> 0), coffee = 10.0 (>=5 -> 1) -> active!
    #   (lat=10.075, lon=105.075): rice = -9999.0 (sentinel), coffee = 0.0 -> total=0 -> excluded!
    rice_grid_asc = np.full((4, 4), -1.0, dtype=np.float32)
    rice_grid_asc[1, 1] = -1.0
    rice_grid_asc[1, 2] = 25.0
    rice_grid_asc[2, 1] = 3.0
    rice_grid_asc[2, 2] = -9999.0

    rice_nc = raw_dir / "CROPGRIDSv1.08_rice.nc"
    with h5py.File(rice_nc, "w") as hf:
        hf.create_dataset("lon", data=lons)
        hf.create_dataset("lat", data=lats_asc)
        hf.create_dataset("harvarea", data=rice_grid_asc)

    # Coffee file uses DESCENDING lat AND (lon, lat) orientation (non-square test via 5 lons)
    lons_coffee = np.array([104.975, 105.025, 105.075, 105.125, 105.175], dtype=np.float32)
    coffee_grid_lat_lon_asc = np.full((4, 5), -1.0, dtype=np.float32)
    coffee_grid_lat_lon_asc[1, 1] = -1.0
    coffee_grid_lat_lon_asc[1, 2] = 2.0
    coffee_grid_lat_lon_asc[2, 1] = 10.0
    coffee_grid_lat_lon_asc[2, 2] = 0.0
    # Reverse lat to match lats_desc, then transpose to (lon, lat)
    coffee_grid_lon_lat_desc = coffee_grid_lat_lon_asc[::-1, :].T.copy()

    coffee_nc = raw_dir / "CROPGRIDSv1.08_coffee.nc"
    with h5py.File(coffee_nc, "w") as hf:
        hf.create_dataset("lon", data=lons_coffee)
        hf.create_dataset("lat", data=lats_desc)
        hf.create_dataset("harvarea", data=coffee_grid_lon_lat_desc)

    bbox = (105.0, 10.0, 105.1, 10.1)

    r_lons, r_lats, r_arr = read_cropgrids_nc(rice_nc, bbox)
    c_lons, c_lats, c_arr = read_cropgrids_nc(coffee_nc, bbox)

    np.testing.assert_allclose(r_lons, np.array([105.025, 105.075]))
    np.testing.assert_allclose(r_lats, np.array([10.025, 10.075]))
    np.testing.assert_allclose(c_lons, np.array([105.025, 105.075]))
    np.testing.assert_allclose(c_lats, np.array([10.025, 10.075]))

    assert r_arr.shape == (2, 2)
    assert c_arr.shape == (2, 2)
    # Negative sentinels (-1, -9999) masked out (NaN or 0.0; non-negative valid values preserved)
    assert np.isnan(r_arr[0, 0]) or r_arr[0, 0] == 0.0
    assert np.isnan(r_arr[1, 1]) or r_arr[1, 1] == 0.0
    assert r_arr[0, 1] == pytest.approx(25.0)
    assert r_arr[1, 0] == pytest.approx(3.0)
    assert c_arr[0, 1] == pytest.approx(2.0)
    assert c_arr[1, 0] == pytest.approx(10.0)
    assert c_arr[1, 1] == pytest.approx(0.0)

    crops_cfg = [
        {"crop_id": "rice", "cropgrids_name": "rice", "label_strategy": "cropgrids"},
        {"crop_id": "coffee", "cropgrids_name": "coffee", "label_strategy": "cropgrids"},
        {"crop_id": "durian", "cropgrids_name": None, "label_strategy": "gbif"},
    ]

    with patch("src.crop_sdm.fetch_cropgrids.HttpRangeFile") as mock_range:
        df = fetch_cropgrids_sea(
            crops_cfg=crops_cfg,
            bbox=bbox,
            raw_dir=raw_dir,
            min_harv_area_ha=5.0,
            overwrite=False,
        )
        mock_range.assert_not_called()

    assert len(df) == 2
    assert "durian" not in df.columns
    assert "harv_durian" not in df.columns

    df_sorted = df.sort_values(["cell_lat", "cell_lon"]).reset_index(drop=True)
    # Cell 0: (105.075, 10.025) -> rice=25.0 (1), coffee=2.0 (0), total=27.0
    assert df_sorted.loc[0, "cell_lon"] == pytest.approx(105.075)
    assert df_sorted.loc[0, "cell_lat"] == pytest.approx(10.025)
    assert df_sorted.loc[0, "total_cropland_ha"] == pytest.approx(27.0)
    assert int(df_sorted.loc[0, "rice"]) == 1
    assert int(df_sorted.loc[0, "coffee"]) == 0
    assert df_sorted.loc[0, "harv_rice"] == pytest.approx(25.0)
    assert df_sorted.loc[0, "harv_coffee"] == pytest.approx(2.0)

    # Cell 1: (105.025, 10.075) -> rice=3.0 (0), coffee=10.0 (1), total=13.0
    assert df_sorted.loc[1, "cell_lon"] == pytest.approx(105.025)
    assert df_sorted.loc[1, "cell_lat"] == pytest.approx(10.075)
    assert df_sorted.loc[1, "total_cropland_ha"] == pytest.approx(13.0)
    assert int(df_sorted.loc[1, "rice"]) == 0
    assert int(df_sorted.loc[1, "coffee"]) == 1
    assert df_sorted.loc[1, "harv_rice"] == pytest.approx(3.0)
    assert df_sorted.loc[1, "harv_coffee"] == pytest.approx(10.0)

    # Commercial 50 ha threshold with adaptive_p90_cap preserves small-patch crops (>=5 ha floor)
    with patch("src.crop_sdm.fetch_cropgrids.HttpRangeFile"):
        df_50 = fetch_cropgrids_sea(
            crops_cfg=crops_cfg,
            bbox=bbox,
            raw_dir=raw_dir,
            min_harv_area_ha=50.0,
            overwrite=False,
            adaptive_p90_cap=True,
        )
    assert int(df_50["rice"].sum()) == 1
    assert int(df_50["coffee"].sum()) == 1


def test_http_range_file_extracts_single_zip_member_without_full_download() -> None:
    rng = np.random.default_rng(42)
    payload_a = rng.bytes(180_000)
    payload_target = b"\x89HDF\r\n\x1a\n" + rng.bytes(24_000)
    payload_c = rng.bytes(180_000)

    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("CROPGRIDSv1.08_NC_maps/CROPGRIDSv1.08_abaca.nc", payload_a)
        zf.writestr("CROPGRIDSv1.08_NC_maps/CROPGRIDSv1.08_rice.nc", payload_target)
        zf.writestr("CROPGRIDSv1.08_NC_maps/CROPGRIDSv1.08_wheat.nc", payload_c)
    zip_bytes = zip_buf.getvalue()
    total_size = len(zip_bytes)

    transferred = {"bytes": 0, "requests": 0}
    range_re = re.compile(r"^bytes=(\d+)-(\d+)$")

    def fake_get(url: str, headers: dict | None = None, **kwargs):
        headers = headers or {}
        range_hdr = headers.get("Range")
        assert range_hdr is not None, "HttpRangeFile must use Range requests"
        match = range_re.match(range_hdr)
        assert match is not None, f"Invalid Range header: {range_hdr}"
        start = int(match.group(1))
        end = min(int(match.group(2)), total_size - 1)
        chunk = zip_bytes[start : end + 1]
        transferred["bytes"] += len(chunk)
        transferred["requests"] += 1

        resp = MagicMock()
        resp.status_code = 206
        resp.url = url
        resp.content = chunk
        resp.headers = {
            "Content-Range": f"bytes {start}-{end}/{total_size}",
            "Content-Length": str(len(chunk)),
        }
        resp.raise_for_status.return_value = None
        return resp

    mock_session = MagicMock()
    mock_session.get.side_effect = fake_get
    mock_session.head.side_effect = AssertionError("HEAD must not be called (Figshare returns 403)")

    with HttpRangeFile(
        "https://example.test/cropgrids.zip",
        session=mock_session,
        block_size=16384,
    ) as rf:
        with zipfile.ZipFile(rf, "r") as zf:
            extracted = zf.read("CROPGRIDSv1.08_NC_maps/CROPGRIDSv1.08_rice.nc")

    assert extracted == payload_target
    assert transferred["bytes"] < total_size
    assert transferred["bytes"] < total_size // 2
    mock_session.head.assert_not_called()
