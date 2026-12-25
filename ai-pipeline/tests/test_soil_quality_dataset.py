from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from src.soil_data.build_soil_quality_dataset import (
    build_soil_quality_dataset,
    classify_usda_texture,
    fit_data_driven_sqi,
    transform_data_driven_sqi,
)
from src.soil_data import run_soil_pipeline


def test_usda_texture_classification_and_invalid_sum_guard() -> None:
    # Canonical cases
    assert classify_usda_texture(50, 25, 25) == "clay"
    assert classify_usda_texture(10, 85, 5) == "loamy_sand"
    assert classify_usda_texture(20, 40, 40) == "loam"
    assert classify_usda_texture(60, 60, 10) == "unknown"

    # Remaining 9 USDA texture classes (full 12-class coverage)
    assert classify_usda_texture(45, 10, 45) == "silty_clay"
    assert classify_usda_texture(40, 50, 10) == "sandy_clay"
    assert classify_usda_texture(35, 30, 35) == "clay_loam"
    assert classify_usda_texture(35, 15, 50) == "silty_clay_loam"
    assert classify_usda_texture(25, 60, 15) == "sandy_clay_loam"
    assert classify_usda_texture(15, 25, 60) == "silt_loam"
    assert classify_usda_texture(5, 10, 85) == "silt"
    assert classify_usda_texture(10, 65, 25) == "sandy_loam"
    assert classify_usda_texture(3, 92, 5) == "sand"

    # Borderline sums within default tolerance (5.0%) normalize cleanly
    assert classify_usda_texture(19.8, 39.7, 39.7) == "loam"  # sum = 99.2
    assert classify_usda_texture(50.5, 25.5, 25.5) == "clay"  # sum = 101.5
    assert classify_usda_texture(19.0, 38.0, 38.0) == "loam"  # sum = 95.0
    assert classify_usda_texture(21.0, 42.0, 42.0) == "loam"  # sum = 105.0

    # Invalid sum guards and non-finite / negative inputs
    assert classify_usda_texture(18.9, 38.0, 38.0) == "unknown"  # sum = 94.9
    assert classify_usda_texture(21.1, 42.0, 42.0) == "unknown"  # sum = 105.1
    assert classify_usda_texture(-1.0, 51.0, 50.0) == "unknown"
    assert classify_usda_texture(np.nan, 40.0, 40.0) == "unknown"
    assert classify_usda_texture(20.0, np.inf, 40.0) == "unknown"


def test_data_driven_sqi_fits_strictly_on_train_without_leakage() -> None:
    n_train = 80
    n_test = 25

    def _make_soil_df(n: int, seed_offset: int) -> pd.DataFrame:
        local_rng = np.random.default_rng(123 + seed_offset)
        fertility = local_rng.normal(0.0, 1.0, size=n)
        clay = np.clip(28.0 + 6.0 * fertility + local_rng.normal(0, 3, n), 5, 70)
        sand = np.clip(40.0 - 8.0 * fertility + local_rng.normal(0, 3, n), 5, 85)
        silt = np.clip(100.0 - clay - sand, 5, 80)
        return pd.DataFrame(
            {
                "ph_h2o": np.clip(6.2 + 0.3 * fertility + local_rng.normal(0, 0.2, n), 4.0, 8.5),
                "ec_dsm": np.clip(0.8 - 0.1 * fertility + local_rng.normal(0, 0.15, n), 0.05, 4.0),
                "clay_pct": clay,
                "sand_pct": sand,
                "silt_pct": silt,
                "soc_gkg": np.clip(18.0 + 7.0 * fertility + local_rng.normal(0, 1.5, n), 1.0, 60.0),
                "cec_cmolkg": np.clip(16.0 + 5.0 * fertility + local_rng.normal(0, 1.2, n), 2.0, 50.0),
                "fc_vol_pct": np.clip(30.0 + 6.0 * fertility + local_rng.normal(0, 1.5, n), 10.0, 55.0),
                "wp_vol_pct": np.clip(14.0 + 2.0 * fertility + local_rng.normal(0, 1.0, n), 4.0, 30.0),
            }
        )

    feature_cols = [
        "ph_h2o",
        "ec_dsm",
        "clay_pct",
        "sand_pct",
        "silt_pct",
        "soc_gkg",
        "cec_cmolkg",
        "fc_vol_pct",
        "wp_vol_pct",
    ]
    train_df = _make_soil_df(n_train, 0)
    test_df = _make_soil_df(n_test, 1)

    # Inject NaNs to verify train-only median imputation
    train_df.loc[0, "soc_gkg"] = np.nan
    train_df.loc[1, "cec_cmolkg"] = np.nan
    test_df.loc[0, "soc_gkg"] = np.nan

    sqi_model = fit_data_driven_sqi(train_df, feature_cols)

    # Must be JSON-serializable without numpy/sklearn types
    serialized = json.dumps(sqi_model)
    reloaded = json.loads(serialized)
    assert reloaded["feature_cols"] == feature_cols
    assert reloaded["n_components_retained"] >= 1
    assert np.isclose(sum(reloaded["feature_weights"].values()), 1.0, atol=1e-6)
    assert all(w >= 0.0 for w in reloaded["feature_weights"].values())

    train_scores = transform_data_driven_sqi(train_df, reloaded)
    test_scores = transform_data_driven_sqi(test_df, reloaded)
    assert train_scores.shape == (n_train,)
    assert test_scores.shape == (n_test,)
    assert np.all(np.isfinite(train_scores))
    assert np.all(np.isfinite(test_scores))
    assert np.all((train_scores >= 0.0) & (train_scores <= 100.0))
    assert np.all((test_scores >= 0.0) & (test_scores <= 100.0))

    # Sign alignment check: richer SOC/CEC/FC rows should score higher than poorer rows
    high_soc_mask = train_df["soc_gkg"] > train_df["soc_gkg"].median()
    low_soc_mask = train_df["soc_gkg"] < train_df["soc_gkg"].median()
    assert float(train_scores[high_soc_mask].mean()) > float(train_scores[low_soc_mask].mean())

    # Leakage check: extreme corruption in test_df has ZERO effect on fit or train scores
    corrupted_test = test_df.copy()
    corrupted_test.loc[0, "soc_gkg"] = 1e9
    corrupted_test.loc[1, "ec_dsm"] = -1e9
    corrupted_test.loc[2, "ph_h2o"] = np.nan

    sqi_model_again = fit_data_driven_sqi(train_df, feature_cols)
    assert sqi_model_again == sqi_model
    train_scores_again = transform_data_driven_sqi(train_df, sqi_model_again)
    np.testing.assert_allclose(train_scores_again, train_scores, rtol=0.0, atol=0.0)

    corrupted_scores = transform_data_driven_sqi(corrupted_test, sqi_model_again)
    assert np.all(np.isfinite(corrupted_scores))
    assert np.all((corrupted_scores >= 0.0) & (corrupted_scores <= 100.0))


def test_build_soil_quality_dataset_end_to_end(tmp_path: Path) -> None:
    # 1. Mock WoSIS DataFrame across 15 distinct 2-degree spatial blocks
    wosis_rows = []
    texture_triples = [
        (50.0, 25.0, 25.0),  # clay
        (20.0, 40.0, 40.0),  # loam
        (10.0, 85.0, 5.0),   # loamy_sand
        (35.0, 30.0, 35.0),  # clay_loam
        (15.0, 25.0, 60.0),  # silt_loam
    ]
    for block_idx in range(15):
        base_lon = 94.0 + (block_idx % 5) * 3.0
        base_lat = 2.0 + (block_idx // 5) * 3.0
        for j in range(3):
            clay, sand, silt = texture_triples[(block_idx + j) % len(texture_triples)]
            # Make one row intentionally fail texture sum guard
            if block_idx == 14 and j == 2:
                clay, sand, silt = 60.0, 60.0, 10.0
            fc = 20.0 + 0.35 * clay + 0.1 * silt
            wp = 6.0 + 0.25 * clay
            wosis_rows.append(
                {
                    "profile_id": f"W_{block_idx}_{j}",
                    "lon": base_lon + 0.1 * j,
                    "lat": base_lat + 0.1 * j,
                    "country_name": "Viet Nam",
                    "dataset_id": "VN_TEST",
                    "ph_h2o": 5.5 + 0.1 * ((block_idx + j) % 6),
                    "ec_ece_dsm": 0.4 + 0.05 * j,
                    "ec_1to25_dsm": np.nan,
                    "clay_pct": clay,
                    "sand_pct": sand,
                    "silt_pct": silt,
                    "soc_gkg": 12.0 + 0.8 * block_idx + j,
                    "cec_cmolkg": 10.0 + 0.5 * block_idx,
                    "fc_vol_pct": fc,
                    "wp_vol_pct": wp,
                }
            )
    wosis_df = pd.DataFrame(wosis_rows)

    # 2. Mock Mendeley Grevena Lab Excel with trailing spaces in headers
    mendeley_dir = tmp_path / "mendeley"
    grevena_dir = mendeley_dir / "grevena_lab"
    grevena_dir.mkdir(parents=True)
    grevena_df = pd.DataFrame(
        {
            "ID ": [101, 102, 103, 104, 105, 106],
            "Sand % ": [40.0, 25.0, 85.0, 30.0, 65.0, 25.0],
            "Clay % ": [20.0, 50.0, 10.0, 35.0, 10.0, 15.0],
            "Silt % ": [40.0, 25.0, 5.0, 35.0, 25.0, 60.0],
            "pH ": [6.8, 7.1, 6.5, 7.3, 6.2, 7.0],
            "EC mS/cm ": [0.55, 0.90, 0.30, 0.75, 0.40, 0.65],
            "O.M. % ": [1.724, 3.448, 0.862, 2.586, 1.724, 2.0688],
            "CACO3 % ": [2.0, 5.0, 1.0, 4.0, 0.5, 3.0],
            "N_NO3 ppm ": [15.0, 22.0, 9.0, 18.0, 12.0, 20.0],
            "P ppm ": [10.0, 14.0, 8.0, 11.0, 9.0, 13.0],
            "K ppm ": [150.0, 210.0, 110.0, 180.0, 130.0, 190.0],
            "Mg ppm ": [200.0] * 6,
            "Fe ppm ": [12.0] * 6,
            "Zn ppm ": [1.5] * 6,
            "Mn ppm ": [8.0] * 6,
            "Cu ppm ": [1.2] * 6,
            "B ppm ": [0.5] * 6,
        }
    )
    with pd.ExcelWriter(grevena_dir / "SOIL DATA GR.xlsx", engine="openpyxl") as writer:
        grevena_df.to_excel(writer, sheet_name="SOIL DATA", index=False)

    # 3. Mock Mendeley Soil Sensor SQI Excel
    sqi_dir = mendeley_dir / "soil_sensor_sqi"
    sqi_dir.mkdir(parents=True)
    sqi_rows = []
    for desc_idx in range(6):
        for rep in range(2):
            sqi_rows.append(
                {
                    "Description": f"Plot_{desc_idx}",
                    "Time": f"2024-01-01 10:0{rep}:00",
                    "Temperature (℃)": 26.5 + 0.5 * desc_idx,
                    "humidity(%)": 42.0 + 3.0 * desc_idx,
                    "conductivity(us/cm)": 500.0 + 100.0 * desc_idx,
                    "PH": 6.0 + 0.15 * desc_idx,
                    "N(mg/kg)": 30.0 + 5.0 * desc_idx,
                    "P(mg/kg)": 20.0 + 2.0 * desc_idx,
                    "K(mg/kg)": 120.0 + 10.0 * desc_idx,
                    "Fertility(mg/kg)": 170.0 + 17.0 * desc_idx,
                    "SQI": 60.0 + 3.0 * desc_idx,
                    "SQI_Class": "Medium",
                    "PH_Class": "Neutral",
                    "Soil_Condition": "Healthy",
                }
            )
    sqi_excel_df = pd.DataFrame(sqi_rows)
    with pd.ExcelWriter(sqi_dir / "Soil_Dataset.xlsx", engine="openpyxl") as writer:
        sqi_excel_df.to_excel(writer, sheet_name="Soil_Dataset", index=False)

    # 4. Run end-to-end builder (default: 100% real lab data = WoSIS + Grevena, excluding sensor-only mendeley_sqi)
    out_dir = tmp_path / "processed"
    df, audit = build_soil_quality_dataset(
        wosis_df=wosis_df,
        mendeley_dir=mendeley_dir,
        out_dir=out_dir,
        block_deg=2.0,
        ratios=(0.70, 0.10, 0.20),
        seed=42,
    )

    # Verify output artifacts exist and are valid
    csv_path = out_dir / "soil_quality_real_dataset.csv"
    params_path = out_dir / "sqi_pca_params.json"
    audit_path = out_dir / "soil_quality_audit.json"
    assert csv_path.is_file()
    assert params_path.is_file()
    assert audit_path.is_file()

    # Verify row counts & provenance (lab-only by default)
    assert len(df) == 45 + 6
    assert audit["source_counts"] == {
        "wosis": 45,
        "grevena_lab": 6,
    }
    assert audit["zero_block_overlap"] is True
    assert set(df["split"].unique()) == {"train", "val", "test"}

    # Verify zero group_id overlap across splits for non-GPS sources
    non_gps = df[df["lon"].isna()]
    split_groups = {
        s: set(non_gps.loc[non_gps["split"] == s, "group_id"])
        for s in ("train", "val", "test")
    }
    assert len(split_groups["train"] & split_groups["val"]) == 0
    assert len(split_groups["train"] & split_groups["test"]) == 0
    assert len(split_groups["val"] & split_groups["test"]) == 0

    # Verify unit conversions (Grevena lab)
    grevena_out = df[df["source"] == "grevena_lab"].reset_index(drop=True)
    # O.M.% = 1.724 -> SOC = (1.724 / 1.724) * 10 = 10.0 g/kg
    assert np.isclose(grevena_out.loc[0, "soc_gkg"], 10.0, atol=1e-6)
    assert np.isclose(grevena_out.loc[0, "ec_ece_dsm"], 0.55, atol=1e-6)
    assert grevena_out.loc[0, "usda_texture"] == "loam"

    # Verify texture guard stats (100% lab sources)
    assert audit["texture_invalid_sum_count"] == 1
    assert audit["texture_valid_count"] == 44 + 6  # 44 valid WoSIS + 6 Grevena
    assert audit["texture_missing_count"] == 0

    # Verify optional include_mendeley_sqi=True keeps probe EC out of lab ec_1to25_dsm
    df_with_sqi, audit_with_sqi = build_soil_quality_dataset(
        wosis_df=wosis_df,
        mendeley_dir=mendeley_dir,
        out_dir=tmp_path / "processed_with_sqi",
        block_deg=2.0,
        ratios=(0.70, 0.10, 0.20),
        seed=42,
        include_mendeley_sqi=True,
    )
    assert audit_with_sqi["source_counts"] == {
        "wosis": 45,
        "grevena_lab": 6,
        "mendeley_sqi": 12,
    }
    sqi_out = df_with_sqi[df_with_sqi["source"] == "mendeley_sqi"].reset_index(drop=True)
    # conductivity = 500 uS/cm -> 0.5 dS/m (kept in ec_sensor_dsm & coalesced ec_dsm, NOT lab ec_1to25_dsm)
    assert np.isclose(sqi_out.loc[0, "ec_sensor_dsm"], 0.5, atol=1e-6)
    assert np.isnan(sqi_out.loc[0, "ec_1to25_dsm"])
    assert np.isclose(sqi_out.loc[0, "ec_dsm"], 0.5, atol=1e-6)
    assert sqi_out.loc[0, "group_id"] == "mendeley_sqi_Plot_0"

    # Verify pedotransfer benchmarks from real WoSIS train observations
    params = json.loads(params_path.read_text(encoding="utf-8"))
    assert "sqi_model" in params
    assert "pedotransfer_by_texture" in params
    pt = params["pedotransfer_by_texture"]
    assert len(pt) >= 1
    for tex_cls, stats in pt.items():
        assert tex_cls != "unknown"
        assert stats["fc_vol_pct"]["n"] >= 1
        assert stats["wp_vol_pct"]["n"] >= 1
        assert stats["awc_vol_pct"]["n"] >= 1
        assert stats["fc_vol_pct"]["median"] > stats["wp_vol_pct"]["median"]
        assert np.isclose(
            stats["awc_vol_pct"]["median"],
            stats["fc_vol_pct"]["median"] - stats["wp_vol_pct"]["median"],
            atol=1e-6,
        )

    # Verify SQI score range & no NaNs
    assert np.all(np.isfinite(df["sqi_score"].to_numpy(dtype=np.float64)))
    assert float(df["sqi_score"].min()) >= 0.0
    assert float(df["sqi_score"].max()) <= 100.0
    reloaded_csv = pd.read_csv(csv_path)
    assert len(reloaded_csv) == len(df)


def test_run_soil_pipeline_cli_orchestration_smoke(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    called: dict[str, object] = {}

    def _fake_fetch_mendeley(out_dir, include_large, datasets, overwrite):
        called["mendeley_datasets"] = tuple(datasets)
        called["include_large"] = include_large
        return {}

    def _fake_load_wosis(wosis_dir, bbox, page_size, max_records, skip_download):
        called["wosis_bbox"] = bbox
        called["wosis_max_records"] = max_records
        called["wosis_page_size"] = page_size
        return pd.DataFrame(
            [
                {
                    "profile_id": f"P{i}",
                    "lon": 95.0 + i * 2.5,
                    "lat": 10.0,
                    "ph_h2o": 6.0 + 0.1 * i,
                    "ec_ece_dsm": 0.5,
                    "clay_pct": 20.0,
                    "sand_pct": 40.0,
                    "silt_pct": 40.0,
                    "soc_gkg": 15.0 + i,
                    "cec_cmolkg": 12.0 + i,
                    "fc_vol_pct": 30.0,
                    "wp_vol_pct": 12.0,
                }
                for i in range(10)
            ]
        )

    def _fake_build_sensor_guard(
        mendeley_dir,
        esp32_excel,
        esp32_real_csv,
        out_dir,
        include_irrigation_iot=True,
        esp32_extra_csvs=None,
    ):
        called["sensor_guard_out_dir"] = Path(out_dir)
        called["include_irrigation_iot"] = include_irrigation_iot
        return pd.DataFrame(), {"n_rows_total": 10, "zero_group_overlap": True}

    monkeypatch.setattr(run_soil_pipeline, "fetch_mendeley_datasets", _fake_fetch_mendeley)
    monkeypatch.setattr(run_soil_pipeline, "_load_or_fetch_wosis", _fake_load_wosis)
    monkeypatch.setattr(
        "src.soil_data.build_sensor_guard_dataset.build_sensor_guard_dataset",
        _fake_build_sensor_guard,
    )

    out_dir = tmp_path / "smoke_out"
    rc = run_soil_pipeline.main(["--mode", "smoke", "--out-dir", str(out_dir)])
    assert rc == 0
    assert called["mendeley_datasets"] == ("soil_sensor_sqi", "grevena_lab", "lsacroft_7in1")
    assert called["include_irrigation_iot"] is False
    assert called["wosis_bbox"] == (92.0, -10.0, 126.0, 26.0)
    assert called["wosis_max_records"] == 500
    assert called["wosis_page_size"] == 500
    assert called["sensor_guard_out_dir"] == out_dir

    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert payload["mode"] == "smoke"
    assert payload["sensor_guard_audit"]["zero_group_overlap"] is True
    assert payload["soil_quality_audit"]["zero_block_overlap"] is True
    assert (out_dir / "soil_quality_real_dataset.csv").is_file()
    assert (out_dir / "sqi_pca_params.json").is_file()
    assert (out_dir / "soil_quality_audit.json").is_file()


def test_data_driven_sqi_edge_cases_ties_constants_nans_and_small_n() -> None:
    # 1. Duplicate quantile knots: 80% tied at 10.0, 10% low (1.0), 10% high (20.0)
    # Mid-rank empirical CDF must place the tied median group near 50.0 (not ~89)
    vals = [1.0] * 10 + [10.0] * 80 + [20.0] * 10
    tied_df = pd.DataFrame(
        {
            "soc_gkg": vals,
            "constant_col": [5.0] * 100,
            "all_nan_col": [np.nan] * 100,
        }
    )
    model = fit_data_driven_sqi(tied_df, ["soc_gkg", "constant_col", "all_nan_col"])
    assert "all_nan_col" not in model["feature_cols"]
    assert "soc_gkg" in model["feature_cols"]
    assert "constant_col" in model["feature_cols"]

    scores = transform_data_driven_sqi(tied_df, model)
    assert np.all(np.isfinite(scores))
    assert np.all((scores >= 0.0) & (scores <= 100.0))
    tied_median_score = float(scores[50])
    assert 45.0 <= tied_median_score <= 55.0
    assert float(scores[0]) < tied_median_score < float(scores[-1])

    # 2. n=1 train_df (zero variance fallback)
    one_row_df = pd.DataFrame({"ph_h2o": [6.5], "soc_gkg": [15.0]})
    m1 = fit_data_driven_sqi(one_row_df, ["ph_h2o", "soc_gkg"])
    json.dumps(m1)
    s1 = transform_data_driven_sqi(one_row_df, m1)
    assert s1.shape == (1,)
    assert np.isclose(s1[0], 50.0)

    # 3. n=2 train_df
    two_row_df = pd.DataFrame({"ph_h2o": [5.5, 6.8], "soc_gkg": [8.0, 24.0]})
    m2 = fit_data_driven_sqi(two_row_df, ["ph_h2o", "soc_gkg"])
    json.dumps(m2)
    s2 = transform_data_driven_sqi(two_row_df, m2)
    assert s2.shape == (2,)
    assert np.all(np.isfinite(s2))
    assert float(s2[1]) > float(s2[0])


def test_smoke_mode_skips_irrigation_iot_even_when_cached_on_disk(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    fake_ai_root = tmp_path / "ai-pipeline"
    (fake_ai_root / "config").mkdir(parents=True)
    (fake_ai_root / "config" / "regions.json").write_text(
        json.dumps({"SEA_TRAIN": [92.0, -10.0, 126.0, 26.0]}), encoding="utf-8"
    )

    mendeley_dir = fake_ai_root / "data" / "raw" / "mendeley"

    # Populate irrigation_iot on disk (should be IGNORED in --mode smoke without --include-large)
    irr_dir = mendeley_dir / "irrigation_iot"
    irr_dir.mkdir(parents=True)
    irr_df = pd.DataFrame(
        {
            "soil_moisture": [35.0 + 0.1 * i for i in range(25)],
            "soil_temperature_0-7cm": [25.0 + 0.05 * i for i in range(25)],
            "ec": [450.0 + 2.0 * i for i in range(25)],
            "ph": [6.5 + 0.01 * (i % 5) for i in range(25)],
        }
    )
    irr_df.to_csv(irr_dir / "dataset_zone_1_preprocessed.csv", index=False)

    # Populate soil_sensor_sqi on disk (should be INCLUDED in smoke mode)
    sqi_dir = mendeley_dir / "soil_sensor_sqi"
    sqi_dir.mkdir(parents=True)
    sqi_rows = []
    for plot_idx in range(4):
        for t_idx in range(12):
            sqi_rows.append(
                {
                    "Description": f"Site_{plot_idx}",
                    "Time": f"2024-02-01 08:{t_idx:02d}:00",
                    "Temperature (℃)": 26.0 + 0.1 * t_idx,
                    "humidity(%)": 40.0 + 0.3 * t_idx,
                    "conductivity(us/cm)": 400.0 + 5.0 * t_idx,
                    "PH": 6.2 + 0.02 * (t_idx % 4),
                    "N(mg/kg)": 30.0,
                    "P(mg/kg)": 18.0,
                    "K(mg/kg)": 120.0,
                    "Fertility(mg/kg)": 168.0,
                    "SQI": 65.0,
                    "SQI_Class": "Medium",
                    "PH_Class": "Neutral",
                    "Soil_Condition": "Healthy",
                }
            )
    with pd.ExcelWriter(sqi_dir / "Soil_Dataset.xlsx", engine="openpyxl") as writer:
        pd.DataFrame(sqi_rows).to_excel(writer, sheet_name="Soil_Dataset", index=False)

    # Populate cached WoSIS layer CSV for --skip-download
    wosis_smoke_dir = fake_ai_root / "data" / "raw" / "wosis" / "smoke"
    wosis_smoke_dir.mkdir(parents=True)
    pd.DataFrame(
        [
            {
                "profile_id": f"W{i}",
                "layer_id": f"L{i}",
                "lon": 95.0 + i * 2.5,
                "lat": 10.0,
                "upper_depth": 0.0,
                "lower_depth": 20.0,
                "value": 5.8 + 0.1 * i,
                "country_name": "Viet Nam",
                "dataset_id": "VN",
            }
            for i in range(6)
        ]
    ).to_csv(wosis_smoke_dir / "ph_h2o.csv", index=False)

    monkeypatch.setattr(run_soil_pipeline, "_AI_PIPELINE_ROOT", fake_ai_root)
    monkeypatch.setattr(run_soil_pipeline, "_REPO_ROOT", tmp_path)

    out_dir = tmp_path / "smoke_skip_irr_out"
    rc = run_soil_pipeline.main(
        ["--mode", "smoke", "--skip-download", "--out-dir", str(out_dir)]
    )
    assert rc == 0

    captured = capsys.readouterr()
    summary = json.loads(captured.out)
    sg_sources = summary["sensor_guard_audit"]["source_counts"]
    assert all("irrigation_iot" not in src for src in sg_sources)
    assert "mendeley_soil_sqi_clean" in sg_sources

    sg_df = pd.read_csv(out_dir / "sensor_guard_batch_dataset.csv")
    assert not sg_df["source"].str.contains("irrigation_iot").any()
