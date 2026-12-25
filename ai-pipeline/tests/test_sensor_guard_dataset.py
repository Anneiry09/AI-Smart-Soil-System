from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.soil_data.build_sensor_guard_dataset import (
    BATCH_FEATURE_COLS,
    _sort_by_time_if_present,
    build_sensor_guard_dataset,
    extract_window_features,
    parse_esp32_raw_batches,
    parse_mendeley_iot_windows,
)


def _make_esp32_workbook(path: Path, rows: list[dict]) -> Path:
    df = pd.DataFrame(rows)
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        df.to_excel(writer, sheet_name="Du_lieu_tho", index=False)
    return path


def test_extract_window_features_detects_flatline_and_drift() -> None:
    flatline_df = pd.DataFrame(
        {
            "moisture": [42.0] * 10,
            "temperature": [26.5] * 10,
            "ec_us": [350.0] * 10,
            "ph_raw": [6.4] * 10,
        }
    )
    flat_feats = extract_window_features(flatline_df)

    assert list(flat_feats.keys()) == BATCH_FEATURE_COLS
    assert all(isinstance(v, float) and np.isfinite(v) for v in flat_feats.values())
    assert flat_feats["max_repeat_ratio_moist"] == pytest.approx(1.0)
    assert flat_feats["max_repeat_ratio_ec"] == pytest.approx(1.0)
    assert flat_feats["zero_var_channels"] == pytest.approx(4.0)
    assert flat_feats["moisture_drift"] == pytest.approx(0.0)
    assert flat_feats["ec_drift"] == pytest.approx(0.0)
    assert flat_feats["window_size"] == pytest.approx(10.0)

    drifting_df = pd.DataFrame(
        {
            "moisture": np.linspace(30.0, 48.0, 10),
            "temperature": np.linspace(25.0, 26.8, 10),
            "ec_us": np.linspace(200.0, 470.0, 10),
            "ph_raw": np.linspace(6.0, 6.9, 10),
        }
    )
    drift_feats = extract_window_features(drifting_df)

    assert drift_feats["max_repeat_ratio_moist"] == pytest.approx(0.1)
    assert drift_feats["max_repeat_ratio_ec"] == pytest.approx(0.1)
    assert drift_feats["zero_var_channels"] == pytest.approx(0.0)
    assert drift_feats["moisture_drift"] == pytest.approx(18.0)
    assert drift_feats["ec_drift"] == pytest.approx(270.0)
    assert drift_feats["ph_drift"] == pytest.approx(0.9)
    assert drift_feats["moisture_std"] > 0.0
    assert drift_feats["ec_log"] == pytest.approx(np.log1p(drift_feats["ec_med"]))

    # Single-sample graceful fallback must produce finite features (no NaN std)
    single_df = pd.DataFrame(
        {"moisture": [50.0], "temperature": [27.0], "ec_us": [400.0], "ph_raw": [6.5]}
    )
    single_feats = extract_window_features(single_df)
    assert all(np.isfinite(v) for v in single_feats.values())
    assert single_feats["window_size"] == pytest.approx(1.0)
    assert single_feats["moisture_std"] == pytest.approx(0.0)
    assert single_feats["moisture_drift"] == pytest.approx(0.0)


def test_esp32_grouping_never_mixes_environments(tmp_path: Path) -> None:
    rows: list[dict] = []
    raw_id = 1

    # Deliberately reuse the SAME Thuộc ID Trung vị (7.0) and Lượt đo (Epoch) (10)
    # across two distinct environments: 'Ngoài không khí' vs 'Nước Cất'.
    for i in range(5):
        rows.append(
            {
                "ID thô": raw_id,
                "Thiết bị": "ESP32_SOIL_01",
                "Môi trường đo": "Ngoài không khí",
                "Lượt đo (Epoch)": 10,
                "Độ ẩm (%)": 0.0,
                "Nhiệt độ (°C)": 29.0 + i * 0.1,
                "EC (µS/cm)": 0,
                "pH": 7.0,
                "N (mg/kg)": 0,
                "P (mg/kg)": 0,
                "K (mg/kg)": 0,
                "Chất lượng": "VALID",
                "Thuộc ID Trung vị": 7.0,
                "Thời gian đo (UTC)": f"2026-12-04T10:00:0{i}+00:00",
            }
        )
        raw_id += 1

    for i in range(5):
        rows.append(
            {
                "ID thô": raw_id,
                "Thiết bị": "ESP32_SOIL_01",
                "Môi trường đo": "Nước Cất",
                "Lượt đo (Epoch)": 10,
                "Độ ẩm (%)": 100.0,
                "Nhiệt độ (°C)": 28.0 + i * 0.1,
                "EC (µS/cm)": 2,
                "pH": 7.2,
                "N (mg/kg)": 0,
                "P (mg/kg)": 0,
                "K (mg/kg)": 0,
                "Chất lượng": "VALID",
                "Thuộc ID Trung vị": 7.0,
                "Thời gian đo (UTC)": f"2026-12-04T10:01:0{i}+00:00",
            }
        )
        raw_id += 1

    # Also reuse NaN Thuộc ID Trung vị with the SAME Epoch (99) across two environments
    for env, moist, ec in [("Ngoài không khí", 0.0, 0), ("Nước Đá", 100.0, 3)]:
        rows.append(
            {
                "ID thô": raw_id,
                "Thiết bị": "ESP32_SOIL_01",
                "Môi trường đo": env,
                "Lượt đo (Epoch)": 99,
                "Độ ẩm (%)": moist,
                "Nhiệt độ (°C)": 20.0,
                "EC (µS/cm)": ec,
                "pH": 7.0,
                "N (mg/kg)": 0,
                "P (mg/kg)": 0,
                "K (mg/kg)": 0,
                "Chất lượng": "VALID",
                "Thuộc ID Trung vị": np.nan,
                "Thời gian đo (UTC)": f"2026-12-04T11:00:0{raw_id}+00:00",
            }
        )
        raw_id += 1

    xlsx_path = _make_esp32_workbook(tmp_path / "esp32_calib.xlsx", rows)
    batches = parse_esp32_raw_batches(xlsx_path)

    assert len(batches) == 4
    assert batches["group_id"].nunique() == 4

    in_air = batches[batches["environment"] == "Ngoài không khí"]
    water = batches[batches["environment"].isin(["Nước Cất", "Nước Đá"])]
    assert set(in_air["label"]) == {"IN_AIR"}
    assert set(water["label"]) == {"WATER_OR_FAULT"}
    assert (in_air["moisture_med"] == 0.0).all()
    assert (water["moisture_med"] == 100.0).all()
    assert int(batches["is_single_sample_fallback"].sum()) == 2


def test_esp32_real_soil_csv_skips_overlaps_and_uses_single_group_per_origin(tmp_path: Path) -> None:
    excel_rows = [
        {
            "ID thô": 1,
            "Thiết bị": "ESP32_SOIL_01",
            "Môi trường đo": "Nước Đá",
            "Lượt đo (Epoch)": 1,
            "Độ ẩm (%)": 100.0,
            "Nhiệt độ (°C)": 5.0,
            "EC (µS/cm)": 2,
            "pH": 7.0,
            "Thuộc ID Trung vị": 1.0,
            "Thời gian đo (UTC)": "2026-12-04T10:00:00+00:00",
        }
    ]
    xlsx_path = _make_esp32_workbook(tmp_path / "esp32.xlsx", excel_rows)

    real_rows: list[dict] = []
    # 25 rows of unseen_mendeley_ugu_farm -> 3 windows (10, 10, 5), ALL sharing 1 group_id
    for i in range(25):
        real_rows.append(
            {
                "moisture": 40.0 + (i % 5),
                "temperature": 26.0 + 0.1 * i,
                "ec_us": 300.0 + i,
                "ph_raw": 6.5,
                "label": "DAT_HOP_LE",
                "origin": "unseen_mendeley_ugu_farm",
            }
        )
    # 2 rows of unseen_telemetry_DatNgapNuoc -> 1 partial window
    for i in range(2):
        real_rows.append(
            {
                "moisture": 100.0,
                "temperature": 25.0,
                "ec_us": 15.0 + i,
                "ph_raw": 7.1,
                "label": "NGAM_NUOC_HOAC_LOI",
                "origin": "unseen_telemetry_DatNgapNuoc",
            }
        )
    # Overlapping rows that MUST be skipped to avoid duplicating Du_lieu_tho
    for skip_origin in ("telemetry_Nước Cất", "esp32_ngoai_khong_khi", "unseen_telemetry_NuocDa"):
        for _ in range(10):
            real_rows.append(
                {
                    "moisture": 100.0,
                    "temperature": 25.0,
                    "ec_us": 1.0,
                    "ph_raw": 7.0,
                    "label": "NGAM_NUOC_HOAC_LOI",
                    "origin": skip_origin,
                }
            )

    csv_path = tmp_path / "real_706.csv"
    pd.DataFrame(real_rows).to_csv(csv_path, index=False)

    batches = parse_esp32_raw_batches(xlsx_path, real_soil_csv=csv_path, window_size=10)
    real_only = batches[batches["source"].str.startswith("esp32_real_csv_")]

    assert set(real_only["environment"]) == {
        "unseen_mendeley_ugu_farm",
        "unseen_telemetry_DatNgapNuoc",
    }
    ugu_rows = real_only[real_only["environment"] == "unseen_mendeley_ugu_farm"]
    assert len(ugu_rows) == 3
    assert list(ugu_rows["window_size"]) == [10.0, 10.0, 5.0]
    assert ugu_rows["group_id"].nunique() == 1
    assert set(ugu_rows["group_id"]) == {"real_csv_unseen_mendeley_ugu_farm"}
    assert set(ugu_rows["label"]) == {"VALID_SOIL"}


def test_group_split_zero_epoch_overlap(tmp_path: Path) -> None:
    rows: list[dict] = []
    raw_id = 1
    # 10 epochs IN_AIR (ec=0 -> zero EC in test), 10 epochs WATER_OR_FAULT (moist=100 -> saturated in test)
    for med_id in range(1, 11):
        for i in range(5):
            rows.append(
                {
                    "ID thô": raw_id,
                    "Thiết bị": "ESP32_SOIL_01",
                    "Môi trường đo": "Ngoài không khí",
                    "Lượt đo (Epoch)": med_id,
                    "Độ ẩm (%)": 0.0,
                    "Nhiệt độ (°C)": 28.0 + 0.1 * i,
                    "EC (µS/cm)": 0,
                    "pH": 7.0,
                    "N (mg/kg)": 0,
                    "P (mg/kg)": 0,
                    "K (mg/kg)": 0,
                    "Chất lượng": "VALID",
                    "Thuộc ID Trung vị": float(med_id),
                    "Thời gian đo (UTC)": f"2026-12-04T10:{med_id:02d}:0{i}+00:00",
                }
            )
            raw_id += 1

    for med_id in range(11, 21):
        for i in range(5):
            rows.append(
                {
                    "ID thô": raw_id,
                    "Thiết bị": "ESP32_SOIL_01",
                    "Môi trường đo": "Nước Cất",
                    "Lượt đo (Epoch)": med_id,
                    "Độ ẩm (%)": 100.0,
                    "Nhiệt độ (°C)": 27.0 + 0.1 * i,
                    "EC (µS/cm)": 1 + (i % 2),
                    "pH": 7.4,
                    "N (mg/kg)": 0,
                    "P (mg/kg)": 0,
                    "K (mg/kg)": 0,
                    "Chất lượng": "VALID",
                    "Thuộc ID Trung vị": float(med_id),
                    "Thời gian đo (UTC)": f"2026-12-04T11:{med_id:02d}:0{i}+00:00",
                }
            )
            raw_id += 1

    xlsx_path = _make_esp32_workbook(tmp_path / "esp32_calib.xlsx", rows)

    mendeley_dir = tmp_path / "mendeley"
    irr_dir = mendeley_dir / "irrigation_iot"
    sqi_dir = mendeley_dir / "soil_sensor_sqi"
    irr_dir.mkdir(parents=True)
    sqi_dir.mkdir(parents=True)

    rng = np.random.default_rng(123)
    for z in range(1, 6):
        n = 40
        valid_df = pd.DataFrame(
            {
                "ts": pd.date_range("2025-03-01", periods=n, freq="10min").astype(str),
                "soil_moisture": rng.uniform(35.0, 65.0, n),
                "soil_temperature_0-7cm": rng.uniform(18.0, 26.0, n),
                "ec": rng.uniform(250.0, 600.0, n),
                "ph": rng.uniform(5.8, 7.2, n),
            }
        )
        valid_df.loc[30:39, "ec"] = -32256.0
        valid_df.to_csv(irr_dir / f"dataset_zone_{z}_preprocessed.csv", index=False)

    out_dir = tmp_path / "out"
    df, audit = build_sensor_guard_dataset(
        mendeley_dir=mendeley_dir,
        esp32_excel=xlsx_path,
        esp32_real_csv=None,
        out_dir=out_dir,
        window_size=10,
        seed=42,
    )

    assert (out_dir / "sensor_guard_batch_dataset.csv").exists()
    assert (out_dir / "sensor_guard_audit.json").exists()
    assert audit["zero_group_overlap"] is True

    train_groups = set(df.loc[df["split"] == "train", "group_id"])
    val_groups = set(df.loc[df["split"] == "val", "group_id"])
    test_groups = set(df.loc[df["split"] == "test", "group_id"])

    assert len(train_groups & val_groups) == 0
    assert len(train_groups & test_groups) == 0
    assert len(val_groups & test_groups) == 0
    assert len(train_groups) > 0 and len(val_groups) > 0 and len(test_groups) > 0

    noise_audit = audit["noise_robustness_audit"]
    assert noise_audit["n_saturated_moisture_rows"] > 0
    assert noise_audit["n_zero_ec_rows"] > 0
    assert noise_audit["saturated_moisture_perturbed_fraction"] == pytest.approx(1.0)
    assert noise_audit["zero_ec_perturbed_fraction"] == pytest.approx(1.0)
    assert noise_audit["clamped_to_sentinel"] is False

    saved_audit = json.loads((out_dir / "sensor_guard_audit.json").read_text(encoding="utf-8"))
    assert saved_audit["zero_group_overlap"] is True


def test_alias_mapper_fails_loudly_on_missing_columns(tmp_path: Path) -> None:
    irr_dir = tmp_path / "irrigation_iot"
    sqi_dir = tmp_path / "soil_sensor_sqi"
    irr_dir.mkdir(parents=True)
    sqi_dir.mkdir(parents=True)

    bad_df = pd.DataFrame(
        {
            "ts": ["2025-03-01 00:00:00"] * 10,
            "weird_moisture_col": [40.0] * 10,
            "weird_temp_col": [25.0] * 10,
            "mystery_metric_1": [300.0] * 10,
            "mystery_metric_2": [6.5] * 10,
        }
    )
    bad_df.to_csv(irr_dir / "dataset_zone_1_preprocessed.csv", index=False)

    with pytest.raises(KeyError) as exc_info:
        parse_mendeley_iot_windows(irr_dir, sqi_dir, window_size=10)

    msg = str(exc_info.value)
    assert "weird_moisture_col" in msg
    assert "mystery_metric_1" in msg


def test_mendeley_parser_tags_raw_spikes_and_flatlines_as_fault(tmp_path: Path) -> None:
    irr_dir = tmp_path / "irrigation_iot"
    sqi_dir = tmp_path / "soil_sensor_sqi"
    irr_dir.mkdir(parents=True)
    sqi_dir.mkdir(parents=True)

    rng = np.random.default_rng(7)
    # 1) Preprocessed zone 1: window 0 clean VALID_SOIL, window 1 negative EC error code
    prep_df = pd.DataFrame(
        {
            "ts": pd.date_range("2025-03-01", periods=20, freq="10min").astype(str),
            "soil_moisture": np.concatenate([rng.uniform(40, 55, 10), rng.uniform(40, 55, 10)]),
            "soil_temperature_0-7cm": rng.uniform(20, 24, 20),
            "ec": np.concatenate([rng.uniform(300, 450, 10), np.full(10, -32256.0)]),
            "ph": rng.uniform(6.0, 7.0, 20),
        }
    )
    prep_df.to_csv(irr_dir / "dataset_zone_1_preprocessed.csv", index=False)

    # 2) Raw zone 1 (non-overlapping later timestamps):
    #    window 0 negative moisture spike, window 1 stuck flatline (moist+ec), window 2 NaN dropout
    raw_df = pd.DataFrame(
        {
            "ts": pd.date_range("2025-03-02", periods=30, freq="10min").astype(str),
            "soil_moisture": np.concatenate(
                [
                    np.array([-25.0, 45.0, 46.0, 44.0, 45.5, 43.0, 44.5, 46.0, 45.0, 44.0]),
                    np.full(10, 52.0),
                    np.array([np.nan, 48.0, 49.0, np.nan, 47.0, 46.0, 48.5, 49.5, 47.5, 48.0]),
                ]
            ),
            "soil_temperature_0-7cm": rng.uniform(20, 24, 30),
            "ec": np.concatenate(
                [
                    rng.uniform(300, 400, 10),
                    np.full(10, 380.0),
                    rng.uniform(300, 400, 10),
                ]
            ),
            "ph": rng.uniform(6.0, 7.0, 30),
        }
    )
    raw_df.to_csv(irr_dir / "dataset_zone_1.csv", index=False)

    # 3) SQI workbook pair:
    #    SiteA: 10 clean rows in both -> VALID_SOIL
    #    SiteB: 10 rows in Raw with 2 zero-dropout rows (humidity=0, ec=0) -> DRIFT_OR_STUCK_SENSOR
    #    SiteC: 10 healthy 4-channel rows in Raw where 2 rows were dropped in Clean (e.g. N/P/K outlier)
    #           -> must NOT be falsely tagged DRIFT_OR_STUCK_SENSOR!
    times_a = pd.date_range("2024-06-01", periods=10, freq="1min").astype(str)
    times_b = pd.date_range("2024-06-02", periods=10, freq="1min").astype(str)
    times_c = pd.date_range("2024-06-03", periods=10, freq="1min").astype(str)
    sqi_raw_df = pd.DataFrame(
        {
            "Description": ["SiteA"] * 10 + ["SiteB"] * 10 + ["SiteC"] * 10,
            "Time": list(times_a) + list(times_b) + list(times_c),
            "Temperature (℃)": rng.uniform(26, 30, 30),
            "humidity(%)": np.concatenate(
                [
                    rng.uniform(30, 50, 10),
                    np.array([0.0, 0.0, 35, 36, 37, 38, 39, 40, 41, 42]),
                    rng.uniform(32, 48, 10),
                ]
            ),
            "conductivity(us/cm)": np.concatenate(
                [
                    rng.uniform(200, 400, 10),
                    np.array([0.0, 0.0, 250, 260, 270, 280, 290, 300, 310, 320]),
                    rng.uniform(220, 380, 10),
                ]
            ),
            "PH": rng.uniform(6.2, 7.4, 30),
        }
    )
    sqi_clean_df = sqi_raw_df.drop(index=[10, 11, 20, 21]).reset_index(drop=True)

    with pd.ExcelWriter(sqi_dir / "Raw_Soil_Dataset.xlsx", engine="openpyxl") as w:
        sqi_raw_df.to_excel(w, sheet_name="Sheet1", index=False)
    with pd.ExcelWriter(sqi_dir / "Soil_Dataset.xlsx", engine="openpyxl") as w:
        sqi_clean_df.to_excel(w, sheet_name="Soil_Dataset", index=False)

    out_df = parse_mendeley_iot_windows(irr_dir, sqi_dir, window_size=10)

    irr_rows = out_df[out_df["group_id"] == "c837v6p8ph_zone1"]
    assert (irr_rows["label"] == "VALID_SOIL").sum() == 1
    assert (irr_rows["label"] == "DRIFT_OR_STUCK_SENSOR").sum() == 4

    site_a_rows = out_df[out_df["group_id"] == "7njd2t444k_sitea"]
    assert list(site_a_rows["label"]) == ["VALID_SOIL"]

    site_b_rows = out_df[out_df["group_id"] == "7njd2t444k_siteb"]
    assert "DRIFT_OR_STUCK_SENSOR" in set(site_b_rows["label"])

    site_c_rows = out_df[out_df["group_id"] == "7njd2t444k_sitec"]
    assert "DRIFT_OR_STUCK_SENSOR" not in set(site_c_rows["label"])


def test_overlapping_raw_and_preprocessed_windows_never_duplicate_or_conflict(tmp_path: Path) -> None:
    irr_dir = tmp_path / "irrigation_iot"
    sqi_dir = tmp_path / "soil_sensor_sqi"
    irr_dir.mkdir(parents=True)
    sqi_dir.mkdir(parents=True)

    ts = pd.date_range("2025-03-01", periods=20, freq="10min").astype(str)
    # Window 0: quantized moisture constant (55.0) while EC varies normally -> VALID_SOIL
    # Window 1: identical EC=-32256 error code present in BOTH raw and preprocessed -> DRIFT_OR_STUCK_SENSOR (once!)
    shared_df = pd.DataFrame(
        {
            "ts": ts,
            "soil_moisture": np.concatenate([np.full(10, 55.0), np.linspace(40, 49, 10)]),
            "soil_temperature_0-7cm": np.linspace(18.0, 22.0, 20),
            "ec": np.concatenate([np.linspace(300.0, 390.0, 10), np.full(10, -32256.0)]),
            "ph": np.linspace(6.2, 6.8, 20),
        }
    )
    shared_df.to_csv(irr_dir / "dataset_zone_2_preprocessed.csv", index=False)
    shared_df.to_csv(irr_dir / "dataset_zone_2.csv", index=False)

    out_df = parse_mendeley_iot_windows(irr_dir, sqi_dir, window_size=10)
    assert len(out_df) == 2
    assert set(out_df["label"]) == {"VALID_SOIL", "DRIFT_OR_STUCK_SENSOR"}

    # No duplicate feature vectors or conflicting labels
    feat_tuples = [tuple(np.round(row, 4)) for row in out_df[BATCH_FEATURE_COLS].to_numpy()]
    assert len(feat_tuples) == len(set(feat_tuples))


def test_sort_by_time_handles_tz_aware_timestamps_with_nat() -> None:
    df = pd.DataFrame(
        {
            "ts": [
                "2026-12-04T10:05:00+00:00",
                "not-a-timestamp",
                "2026-12-04T10:01:00+00:00",
                "2026-12-04T10:03:00+00:00",
            ],
            "val": [3, 99, 1, 2],
        }
    )
    sorted_df = _sort_by_time_if_present(df)
    assert list(sorted_df["val"]) == [1, 2, 3, 99]


def test_lsacroft_7in1_parser_handles_preamble_header_and_dry_soil(tmp_path: Path) -> None:
    lsacroft_dir = tmp_path / "lsacroft_7in1"
    lsacroft_dir.mkdir(parents=True)

    # Build a workbook matching 3wzp9nz3fh's 3-row preamble + header on row index 3
    rows = [
        ["2. SOIL DATA"] + [None] * 7,
        ["Weekly soil sensor readings"] + [None] * 7,
        ["IDENTIFICATION", None, None, "MOISTVRE", "EC", "pH", "OTHER", None],
        ["Week_No", "Data_TimeStamp", "Plot_ID", "Moisture_%", "EC_raw_mS_cm", "pH_raw", "Temperature_C", "Reading_ID"],
    ]
    # Plot A: 10 real dry-soil readings (moisture ~6-12%, EC > 100 uS/cm) -> VALID_SOIL
    for i in range(10):
        rows.append([1, f"2026-03-14 08:{i:02d}:00", "P1", 6.0 + 0.5 * i, 120.0 + 5.0 * i, 7.1 + 0.05 * i, 31.0 + 0.2 * i, i])
    # Plot B: 10 readings with a zero moisture dropout -> DRIFT_OR_STUCK_SENSOR
    for i in range(10):
        m_val = 0.0 if i == 3 else 9.0 + 0.3 * i
        rows.append([1, f"2026-03-14 09:{i:02d}:00", "P2", m_val, 140.0 + 3.0 * i, 7.0 + 0.05 * i, 30.0 + 0.1 * i, 10 + i])

    pd.DataFrame(rows).to_excel(lsacroft_dir / "2_Soil_Data.xlsx", sheet_name="2_Soil_Data", index=False, header=False)

    out_df = parse_mendeley_iot_windows(
        irrigation_dir=None,
        sqi_dir=None,
        window_size=10,
        lsacroft_dir=lsacroft_dir,
    )
    assert len(out_df) == 2
    by_plot = dict(zip(out_df["group_id"], out_df["label"]))
    assert by_plot["3wzp9nz3fh_plot_p1"] == "VALID_SOIL"
    assert by_plot["3wzp9nz3fh_plot_p2"] == "DRIFT_OR_STUCK_SENSOR"
    assert set(out_df["source"]) == {"mendeley_lsacroft_7in1"}


def test_esp32_extra_csvs_extract_non_overlapping_air_and_hw_fault_clusters(tmp_path: Path) -> None:
    csv1 = tmp_path / "01_train.csv"
    csv2 = tmp_path / "03_real.csv"

    # Air session 1 (temp ~32C, pH ~9.0) + telemetry_ row (must be ignored!)
    df1 = pd.DataFrame(
        {
            "moisture": [0.0] * 10 + [100.0] * 10 + [0.0] * 5,
            "temperature": [32.0] * 10 + [-40.0] * 10 + [29.5] * 5,
            "ec_us": [0.0] * 10 + [20000.0] * 10 + [0.0] * 5,
            "ph_raw": [9.0] * 10 + [14.0] * 10 + [7.7] * 5,
            "label": ["NGOAI_KHONG_KHI"] * 10 + ["NGAM_NUOC_HOAC_LOI"] * 10 + ["NGOAI_KHONG_KHI"] * 5,
            "origin": ["esp32_ngoai_khong_khi"] * 10 + ["esp32_ngam_nuoc_hoac_loi"] * 10 + ["telemetry_Ngoài không khí"] * 5,
        }
    )
    df1.to_csv(csv1, index=False)

    # Air session 2 (temp ~27C, pH ~6.5) + water cup (temp ~30C, EC ~105)
    df2 = pd.DataFrame(
        {
            "moisture": [2.0] * 10 + [100.0] * 10,
            "temperature": [27.0] * 10 + [30.0] * 10,
            "ec_us": [0.0] * 10 + [105.0] * 10,
            "ph_raw": [6.5] * 10 + [6.0] * 10,
            "label": ["NGOAI_KHONG_KHI"] * 10 + ["NGAM_NUOC_HOAC_LOI"] * 10,
            "origin": ["esp32_ngoai_khong_khi"] * 10 + ["esp32_ngam_nuoc_hoac_loi"] * 10,
        }
    )
    df2.to_csv(csv2, index=False)

    out_dir = tmp_path / "out"
    df_out, audit = build_sensor_guard_dataset(
        mendeley_dir=tmp_path / "empty_mendeley",
        esp32_excel=None,
        esp32_real_csv=None,
        out_dir=out_dir,
        window_size=10,
        esp32_extra_csvs=(csv1, csv2),
    )
    assert audit["zero_group_overlap"] is True
    assert len(df_out) == 4
    assert audit["label_counts"] == {"IN_AIR": 2, "WATER_OR_FAULT": 2}
    # Distinct session clusters -> 4 distinct group_ids (hw_fault separated from water cup, 2 air sessions separated)
    assert df_out["group_id"].nunique() == 4
    assert any("hw_fault" in g for g in df_out["group_id"])
