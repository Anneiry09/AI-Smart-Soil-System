from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import pandas as pd
import pytest
import requests

from src.soil_data.fetch_wosis import (
    WOSIS_LAYERS,
    WOSIS_OUTPUT_FORMAT,
    WOSIS_WFS_URL,
    aggregate_wosis_topsoil,
    fetch_wosis_layer,
)


def _make_feature(
    profile_id: int | str,
    layer_id: int | None,
    lon: float,
    lat: float,
    upper_depth: float,
    lower_depth: float,
    value_avg: float,
    country_name: str = "Vietnam",
    dataset_id: str = "VN_DEMO",
    unit: str | None = None,
    use_prop_coords: bool = False,
) -> dict:
    props: dict = {
        "profile_id": profile_id,
        "layer_id": layer_id,
        "upper_depth": upper_depth,
        "lower_depth": lower_depth,
        "value_avg": value_avg,
        "country_name": country_name,
        "dataset_id": dataset_id,
    }
    if unit is not None:
        props["unit"] = unit

    if use_prop_coords:
        props["longitude"] = lon
        props["latitude"] = lat
        geometry = None
    else:
        geometry = {"type": "Point", "coordinates": [lon, lat]}

    return {
        "type": "Feature",
        "geometry": geometry,
        "properties": props,
    }


def test_wosis_layers_registry_matches_expected_10_layers() -> None:
    assert WOSIS_OUTPUT_FORMAT == "application/json; subtype=geojson"
    assert WOSIS_LAYERS == {
        "ph_h2o": "ms:wosis_latest_phaq",
        "ec_ece_dsm": "ms:wosis_latest_elcosp",
        "ec_1to25_dsm": "ms:wosis_latest_elco25",
        "clay_pct": "ms:wosis_latest_clay",
        "sand_pct": "ms:wosis_latest_sand",
        "silt_pct": "ms:wosis_latest_silt",
        "soc_gkg": "ms:wosis_latest_orgc",
        "cec_cmolkg": "ms:wosis_latest_cecph7",
        "bdod_gcm3": "ms:wosis_latest_bdfiod",
        "fc_vol_pct": "ms:wosis_latest_wv0033",
        "wp_vol_pct": "ms:wosis_latest_wv1500",
    }


def test_wosis_server_topsoil_filter_and_bdod_unit_guard(tmp_path: Path) -> None:
    observed: list[dict] = []
    features = [
        _make_feature(201, 1, 105.5, 10.2, 0.0, 15.0, 135.0),  # cg/cm3 -> 1.35 g/cm3
        _make_feature(202, 2, 106.0, 11.0, 0.0, 20.0, 142.0),  # cg/cm3 -> 1.42 g/cm3
    ]

    def fake_get(url: str, params: dict | None = None, timeout: float = 60.0, **kwargs):
        params = dict(params or {})
        observed.append(params)
        resp = MagicMock()
        resp.status_code = 200
        resp.raise_for_status.return_value = None
        if params.get("STARTINDEX") == 0:
            resp.json.return_value = {"type": "FeatureCollection", "features": features}
        else:
            resp.json.return_value = {"type": "FeatureCollection", "features": []}
        return resp

    with patch("src.soil_data.fetch_wosis.requests.Session.get", side_effect=fake_get):
        df = fetch_wosis_layer(
            layer_name="bdod_gcm3",
            bbox=(95.0, 7.0, 120.0, 26.0),
            out_csv=tmp_path / "bdod.csv",
            page_size=10,
            max_records=100,
            server_topsoil_filter=True,
        )

    assert "BBOX" not in observed[0]
    assert "FILTER" in observed[0]
    flt = observed[0]["FILTER"]
    assert "<gml:lowerCorner>7.0 95.0</gml:lowerCorner>" in flt
    assert "<gml:upperCorner>26.0 120.0</gml:upperCorner>" in flt
    assert "<fes:ValueReference>upper_depth</fes:ValueReference>" in flt
    assert np.allclose(sorted(df["value"].tolist()), [1.35, 1.42])


def test_wosis_bbox_uses_lat_lon_axis_order_and_paginates(tmp_path: Path) -> None:
    observed_calls: list[tuple[str, dict]] = []

    # Simulate server capping page size at 2 even when client requests page_size=10
    page_1_features = [
        _make_feature(101, 1, 105.5, 10.2, 0.0, 15.0, 5.4),
        _make_feature(102, 2, 106.1, 11.4, 5.0, 25.0, 6.1),
    ]
    page_2_features: list[dict] = []

    def fake_get(url: str, params: dict | None = None, timeout: float = 60.0, **kwargs):
        params = dict(params or {})
        observed_calls.append((url, params))
        resp = MagicMock()
        resp.status_code = 200
        resp.raise_for_status.return_value = None
        if params.get("STARTINDEX") == 0:
            resp.json.return_value = {"type": "FeatureCollection", "features": page_1_features}
        elif params.get("STARTINDEX") == 2:
            resp.json.return_value = {"type": "FeatureCollection", "features": page_2_features}
        else:
            raise AssertionError(f"Unexpected STARTINDEX: {params.get('STARTINDEX')}")
        return resp

    mock_session = MagicMock()
    mock_session.get.side_effect = fake_get

    out_csv = tmp_path / "wosis_ph.csv"
    with (
        patch("src.soil_data.fetch_wosis.requests.Session", return_value=mock_session),
        patch("src.soil_data.fetch_wosis.time.sleep"),
    ):
        df = fetch_wosis_layer(
            layer_name="ph_h2o",
            bbox=(95.0, 7.0, 120.0, 26.0),
            out_csv=out_csv,
            page_size=10,
            max_records=100,
            timeout=30.0,
            overwrite=False,
        )

    # Must NOT stop early even though page 1 returned 2 < page_size(10)
    assert len(observed_calls) == 2
    for url, params in observed_calls:
        assert url == WOSIS_WFS_URL
        assert params["map"] == "/map/wosis_latest.map"
        assert params["SERVICE"] == "WFS"
        assert params["VERSION"] == "2.0.0"
        assert params["REQUEST"] == "GetFeature"
        assert params["TYPENAMES"] == WOSIS_LAYERS["ph_h2o"]
        assert params["OUTPUTFORMAT"] == "application/json; subtype=geojson"
        assert params["BBOX"] == "7.0,95.0,26.0,120.0,urn:ogc:def:crs:EPSG::4326"

    assert observed_calls[0][1]["STARTINDEX"] == 0
    assert observed_calls[0][1]["COUNT"] == 10
    assert observed_calls[1][1]["STARTINDEX"] == 2
    assert observed_calls[1][1]["COUNT"] == 10

    expected_cols = [
        "profile_id",
        "layer_id",
        "lon",
        "lat",
        "upper_depth",
        "lower_depth",
        "value",
        "country_name",
        "dataset_id",
    ]
    assert list(df.columns) == expected_cols
    assert len(df) == 2
    assert df["profile_id"].tolist() == ["101", "102"]
    assert df["value"].tolist() == pytest.approx([5.4, 6.1])
    assert out_csv.exists()

    # Cached read should not invoke network again and must keep canonical string profile_id
    with patch("src.soil_data.fetch_wosis.requests.Session") as mock_sess_cls:
        df_cached = fetch_wosis_layer(
            layer_name="ph_h2o",
            bbox=(95.0, 7.0, 120.0, 26.0),
            out_csv=out_csv,
            overwrite=False,
        )
        mock_sess_cls.assert_not_called()
    assert len(df_cached) == 2
    assert df_cached["profile_id"].tolist() == ["101", "102"]
    assert df_cached["value"].tolist() == pytest.approx([5.4, 6.1])


def test_aggregate_wosis_topsoil_filters_subsoil_and_weights_by_thickness() -> None:
    ph_df = pd.DataFrame(
        [
            # Profile 1: equal-thickness topsoil horizons (5.0 and 6.0 -> 5.5) + subsoil (excluded)
            {
                "profile_id": 1,
                "layer_id": 11,
                "lon": 105.8,
                "lat": 21.0,
                "upper_depth": 0.0,
                "lower_depth": 10.0,
                "value": 5.0,
                "country_name": "Vietnam",
                "dataset_id": "DS1",
            },
            # Duplicate (profile_id=1, layer_id=11) -> defensively deduplicated inside aggregate
            {
                "profile_id": 1,
                "layer_id": 11,
                "lon": 105.8,
                "lat": 21.0,
                "upper_depth": 0.0,
                "lower_depth": 10.0,
                "value": 9.9,
                "country_name": "Vietnam",
                "dataset_id": "DS1",
            },
            {
                "profile_id": 1,
                "layer_id": 12,
                "lon": 105.8,
                "lat": 21.0,
                "upper_depth": 10.0,
                "lower_depth": 20.0,
                "value": 6.0,
                "country_name": "Vietnam",
                "dataset_id": "DS1",
            },
            {
                "profile_id": 1,
                "layer_id": 13,
                "lon": 105.8,
                "lat": 21.0,
                "upper_depth": 40.0,
                "lower_depth": 80.0,
                "value": 8.5,
                "country_name": "Vietnam",
                "dataset_id": "DS1",
            },
            # Profile 2: unequal thickness (5 cm @ 4.0 + 15 cm @ 6.0 -> 110/20 = 5.5, not 5.0)
            # plus null layer_ids (both kept) and invalid horizons (excluded)
            {
                "profile_id": 2,
                "layer_id": None,
                "lon": 106.7,
                "lat": 10.8,
                "upper_depth": 0.0,
                "lower_depth": 5.0,
                "value": 4.0,
                "country_name": None,
                "dataset_id": "DS2",
            },
            {
                "profile_id": 2,
                "layer_id": None,
                "lon": 106.7,
                "lat": 10.8,
                "upper_depth": 5.0,
                "lower_depth": 20.0,
                "value": 6.0,
                "country_name": "Vietnam",
                "dataset_id": "DS2",
            },
            {
                "profile_id": 2,
                "layer_id": 23,
                "lon": 106.7,
                "lat": 10.8,
                "upper_depth": 16.0,
                "lower_depth": 30.0,
                "value": 9.0,
                "country_name": "Vietnam",
                "dataset_id": "DS2",
            },
            {
                "profile_id": 2,
                "layer_id": 24,
                "lon": 106.7,
                "lat": 10.8,
                "upper_depth": 10.0,
                "lower_depth": 36.0,
                "value": 9.0,
                "country_name": "Vietnam",
                "dataset_id": "DS2",
            },
            {
                "profile_id": 2,
                "layer_id": 25,
                "lon": 106.7,
                "lat": 10.8,
                "upper_depth": 10.0,
                "lower_depth": 10.0,
                "value": 9.0,
                "country_name": "Vietnam",
                "dataset_id": "DS2",
            },
            {
                "profile_id": 2,
                "layer_id": 26,
                "lon": 106.7,
                "lat": 10.8,
                "upper_depth": 0.0,
                "lower_depth": 10.0,
                "value": np.nan,
                "country_name": "Vietnam",
                "dataset_id": "DS2",
            },
        ]
    )

    clay_df = pd.DataFrame(
        [
            {
                "profile_id": 1,
                "layer_id": 11,
                "lon": 105.8,
                "lat": 21.0,
                "upper_depth": 0.0,
                "lower_depth": 20.0,
                "value": 32.0,
                "country_name": "Vietnam",
                "dataset_id": "DS1",
            },
            # Profile 3 only present in clay -> tests outer join & metadata coalescing
            {
                "profile_id": 3,
                "layer_id": 31,
                "lon": 108.2,
                "lat": 16.0,
                "upper_depth": 15.0,
                "lower_depth": 35.0,
                "value": 45.0,
                "country_name": "Thailand",
                "dataset_id": "DS3",
            },
        ]
    )

    agg = aggregate_wosis_topsoil({"ph_h2o": ph_df, "clay_pct": clay_df})
    assert list(agg.columns) == [
        "profile_id",
        "lon",
        "lat",
        "country_name",
        "dataset_id",
        "ph_h2o",
        "clay_pct",
    ]
    agg_by_id = agg.set_index("profile_id")
    assert set(agg_by_id.index.tolist()) == {"1", "2", "3"}

    assert agg_by_id.loc["1", "ph_h2o"] == pytest.approx(5.5)
    assert agg_by_id.loc["1", "clay_pct"] == pytest.approx(32.0)

    assert agg_by_id.loc["2", "ph_h2o"] == pytest.approx(5.5)
    assert pd.isna(agg_by_id.loc["2", "clay_pct"])
    assert agg_by_id.loc["2", "country_name"] == "Vietnam"

    assert pd.isna(agg_by_id.loc["3", "ph_h2o"])
    assert agg_by_id.loc["3", "clay_pct"] == pytest.approx(45.0)
    assert agg_by_id.loc["3", "lon"] == pytest.approx(108.2)
    assert agg_by_id.loc["3", "country_name"] == "Thailand"

    # Empty input handled gracefully
    empty_all = aggregate_wosis_topsoil({})
    assert list(empty_all.columns) == ["profile_id", "lon", "lat", "country_name", "dataset_id"]
    assert len(empty_all) == 0


def test_aggregate_wosis_topsoil_merges_mismatched_profile_id_dtypes() -> None:
    ph_df = pd.DataFrame(
        [
            {
                "profile_id": 1,  # int
                "layer_id": 10,
                "lon": 105.0,
                "lat": 10.0,
                "upper_depth": 0.0,
                "lower_depth": 20.0,
                "value": 5.8,
                "country_name": "Vietnam",
                "dataset_id": "DS1",
            }
        ]
    )
    clay_df = pd.DataFrame(
        [
            {
                "profile_id": " 1 ",  # whitespace-padded str
                "layer_id": 10,
                "lon": 105.0,
                "lat": 10.0,
                "upper_depth": 0.0,
                "lower_depth": 20.0,
                "value": 34.0,
                "country_name": "Vietnam",
                "dataset_id": "DS1",
            }
        ]
    )
    soc_df = pd.DataFrame(
        [
            {
                "profile_id": 1.0,  # float
                "layer_id": 10,
                "lon": 105.0,
                "lat": 10.0,
                "upper_depth": 0.0,
                "lower_depth": 20.0,
                "value": 18.5,
                "country_name": "Vietnam",
                "dataset_id": "DS1",
            }
        ]
    )

    agg = aggregate_wosis_topsoil({"ph_h2o": ph_df, "clay_pct": clay_df, "soc_gkg": soc_df})
    assert len(agg) == 1
    row = agg.iloc[0]
    assert row["profile_id"] == "1"
    assert row["ph_h2o"] == pytest.approx(5.8)
    assert row["clay_pct"] == pytest.approx(34.0)
    assert row["soc_gkg"] == pytest.approx(18.5)


def test_fetch_wosis_deduplicates_and_normalizes_units(tmp_path: Path) -> None:
    # 1. Texture layer: duplicate non-null (profile_id, layer_id), two null layer_id rows
    #    (both preserved), subsoil (excluded), and low-clay unannotated g/kg distribution
    #    where median <= 100 but p95 > 100 (plus explicit unit="g/kg").
    clay_features = [
        _make_feature(1, 10, 105.1, 10.1, 0.0, 15.0, 350.0, unit="g/kg"),
        # Duplicate (profile_id=1, layer_id=10) -> must keep first (350 -> 35%)
        _make_feature(1, 10, 105.1, 10.1, 0.0, 15.0, 999.0, unit="g/kg"),
        # Low-clay unannotated g/kg distribution: [60, 70, 80, 90, 420] -> median=80, p95=354 > 100
        _make_feature(2, None, 105.2, 10.2, 0.0, 10.0, 60.0, unit=None, use_prop_coords=True),
        _make_feature(2, None, 105.2, 10.2, 10.0, 20.0, 70.0, unit=None, use_prop_coords=True),
        _make_feature(3, 30, 105.3, 10.3, 0.0, 20.0, 80.0, unit=None),
        _make_feature(4, 40, 105.4, 10.4, 0.0, 20.0, 90.0, unit=None),
        _make_feature(5, 50, 105.5, 10.5, 0.0, 20.0, 420.0, unit=None),
        # Subsoil layer -> excluded
        _make_feature(6, 60, 105.6, 10.6, 40.0, 70.0, 500.0, unit="g/kg"),
    ]

    attempts = {"count": 0}

    def fake_get_clay(url: str, params: dict | None = None, timeout: float = 60.0, **kwargs):
        params = params or {}
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise requests.ConnectionError("transient network drop")
        if attempts["count"] == 2:
            resp_503 = MagicMock()
            resp_503.status_code = 503
            return resp_503
        resp = MagicMock()
        resp.status_code = 200
        resp.raise_for_status.return_value = None
        if params.get("STARTINDEX") == 0:
            resp.json.return_value = {
                "type": "FeatureCollection",
                "numberMatched": len(clay_features),
                "features": clay_features,
            }
        else:
            resp.json.return_value = {"type": "FeatureCollection", "features": []}
        return resp

    mock_session = MagicMock()
    mock_session.get.side_effect = fake_get_clay

    clay_csv = tmp_path / "clay.csv"
    with (
        patch("src.soil_data.fetch_wosis.requests.Session", return_value=mock_session),
        patch("src.soil_data.fetch_wosis.time.sleep"),
    ):
        clay_df = fetch_wosis_layer(
            layer_name="clay_pct",
            bbox=(100.0, 8.0, 110.0, 24.0),
            out_csv=clay_csv,
            page_size=2000,
            overwrite=True,
        )

    assert attempts["count"] == 3  # 2 transient failures + 1 success (stopped via numberMatched)
    # 1 (deduped) + 2 (two null layer_id rows preserved) + 3 + 4 + 5 = 6 rows
    assert len(clay_df) == 6
    assert clay_df.loc[clay_df["profile_id"] == "1", "value"].tolist() == pytest.approx([35.0])
    assert clay_df.loc[clay_df["profile_id"] == "2", "value"].tolist() == pytest.approx([6.0, 7.0])
    assert clay_df.loc[clay_df["profile_id"] == "2", "lon"].tolist() == pytest.approx([105.2, 105.2])
    assert clay_df.loc[clay_df["profile_id"] == "3", "value"].tolist() == pytest.approx([8.0])
    assert clay_df.loc[clay_df["profile_id"] == "4", "value"].tolist() == pytest.approx([9.0])
    assert clay_df.loc[clay_df["profile_id"] == "5", "value"].tolist() == pytest.approx([42.0])

    # 2. Water retention layer (raw WFS typeName) in cm3/cm3 (0..1) with a slight outlier 1.02
    #    in a larger sample (p95 <= 1.0 and median > 0.0 -> still scales to vol %)
    wv_features = [
        _make_feature(10 + i, 100 + i, 105.5, 11.0, 0.0, 15.0, val, unit=None)
        for i, val in enumerate([0.30] * 19 + [1.02])
    ] + [
        _make_feature(99, 199, 105.6, 11.1, 0.0, 20.0, 0.28, unit="cm3/cm3"),
    ]
    mock_wv_session = MagicMock()
    resp_wv = MagicMock()
    resp_wv.status_code = 200
    resp_wv.raise_for_status.return_value = None
    resp_wv.json.return_value = {
        "type": "FeatureCollection",
        "numberMatched": len(wv_features),
        "features": wv_features,
    }
    mock_wv_session.get.return_value = resp_wv

    wv_csv = tmp_path / "wv0033.csv"
    with (
        patch("src.soil_data.fetch_wosis.requests.Session", return_value=mock_wv_session),
        patch("src.soil_data.fetch_wosis.time.sleep"),
    ):
        wv_df = fetch_wosis_layer(
            layer_name="ms:wosis_latest_wv0033",
            bbox=None,
            out_csv=wv_csv,
            page_size=2000,
            overwrite=True,
        )

    assert len(wv_df) == 21
    assert wv_df.loc[wv_df["profile_id"] == "10", "value"].iloc[0] == pytest.approx(30.0)
    assert wv_df.loc[wv_df["profile_id"] == "29", "value"].iloc[0] == pytest.approx(102.0)
    assert wv_df.loc[wv_df["profile_id"] == "99", "value"].iloc[0] == pytest.approx(28.0)
    # Ensure BBOX is omitted when bbox=None and OUTPUTFORMAT is GeoJSON subtype
    _, call_kwargs = mock_wv_session.get.call_args
    assert "BBOX" not in call_kwargs["params"]
    assert call_kwargs["params"]["OUTPUTFORMAT"] == "application/json; subtype=geojson"
