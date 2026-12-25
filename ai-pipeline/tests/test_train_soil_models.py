from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.soil_data.build_sensor_guard_dataset import (
    BATCH_FEATURE_COLS,
    extract_window_features,
)
from src.soil_data.build_soil_quality_dataset import (
    CANONICAL_SQI_FEATURES,
    classify_usda_texture,
    fit_data_driven_sqi,
    transform_data_driven_sqi,
)
from src.soil_data.inference_soil_model import (
    METADATA_FILENAME,
    MODEL_VERSION,
    PEDOTRANSFER_FC_XGB_FILENAME,
    PEDOTRANSFER_WP_XGB_FILENAME,
    SENSOR_GUARD_CLASSES,
    SENSOR_GUARD_XGB_FILENAME,
    SQI_FIELD_XGB_FILENAME,
    SoilModel,
)
from src.soil_data.train_soil_models import (
    _perturb_sensor_guard_features,
    train_all_soil_models,
)


def _make_window_row(
    rng: np.random.Generator,
    label: str,
    source: str,
    group_id: str,
    split: str,
) -> dict[str, object]:
    n = 10
    if label == "VALID_SOIL":
        moist = rng.normal(38.0, 1.8, size=n)
        temp = rng.normal(26.5, 0.4, size=n)
        ec = rng.normal(420.0, 22.0, size=n)
        ph = rng.normal(6.3, 0.08, size=n)
    elif label == "IN_AIR":
        moist = np.clip(rng.normal(0.0, 0.05, size=n), 0.0, 0.3)
        temp = rng.normal(29.0, 0.3, size=n)
        ec = np.zeros(n, dtype=np.float64)
        ph = rng.normal(7.0, 0.05, size=n)
    elif label == "WATER_OR_FAULT":
        moist = np.full(n, 100.0, dtype=np.float64)
        temp = rng.normal(25.5, 0.2, size=n)
        ec = np.clip(rng.normal(18.0, 3.0, size=n), 0.0, 40.0)
        ph = rng.normal(7.2, 0.08, size=n)
    else:  # DRIFT_OR_STUCK_SENSOR
        moist = np.full(n, float(rng.uniform(25.0, 65.0)), dtype=np.float64)
        temp = np.full(n, float(rng.uniform(22.0, 30.0)), dtype=np.float64)
        ec = np.full(n, float(rng.uniform(150.0, 800.0)), dtype=np.float64)
        ph = np.full(n, float(rng.uniform(5.5, 7.5)), dtype=np.float64)

    win_df = pd.DataFrame(
        {
            "moisture": moist,
            "temperature": temp,
            "ec_us": ec,
            "ph_raw": ph,
        }
    )
    feats = extract_window_features(win_df)
    feats.update(
        {
            "label": label,
            "source": source,
            "group_id": group_id,
            "environment": label.lower(),
            "is_single_sample_fallback": False,
            "split": split,
        }
    )
    return feats


def _create_mock_processed_data(data_dir: Path, seed: int = 42) -> Path:
    data_dir.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(seed)

    # 1. Sensor Guard synthetic batch dataset (zero group overlap, all 4 classes, 4 source families)
    sg_rows: list[dict[str, object]] = []
    source_by_class = {
        "VALID_SOIL": ["mendeley_lsacroft_7in1", "mendeley_soil_sqi_clean", "esp32_calibration_du_lieu_tho"],
        "IN_AIR": ["esp32_extra_esp32_ngoai_khong_khi", "esp32_calibration_du_lieu_tho"],
        "WATER_OR_FAULT": ["esp32_extra_esp32_ngam_nuoc_hoac_loi", "mendeley_irrigation_iot_raw"],
        "DRIFT_OR_STUCK_SENSOR": ["mendeley_irrigation_iot_raw", "mendeley_soil_sqi_raw"],
    }
    split_group_counts = {"train": 6, "val": 2, "test": 3}

    for label in SENSOR_GUARD_CLASSES:
        sources = source_by_class[label]
        gid_counter = 0
        for split, n_groups in split_group_counts.items():
            for g in range(n_groups):
                gid_counter += 1
                group_id = f"{label.lower()}_{split}_g{gid_counter}"
                src = sources[(g + gid_counter) % len(sources)]
                for _ in range(4):
                    sg_rows.append(_make_window_row(rng, label, src, group_id, split))

    sg_df = pd.DataFrame(sg_rows)
    sg_df.to_csv(data_dir / "sensor_guard_batch_dataset.csv", index=False)

    # 2. Soil Quality synthetic real-lab dataset (zero spatial block overlap)
    sq_rows: list[dict[str, object]] = []
    block_plan = [
        ("train", 100.5, 10.5),
        ("train", 102.5, 12.5),
        ("train", 104.5, 14.5),
        ("train", 106.5, 16.5),
        ("train", 108.5, 18.5),
        ("train", 110.5, 20.5),
        ("val", 112.5, 10.5),
        ("val", 114.5, 12.5),
        ("test", 116.5, 14.5),
        ("test", 118.5, 16.5),
        ("test", 120.5, 18.5),
    ]
    sample_idx = 0
    for split, base_lon, base_lat in block_plan:
        for _ in range(10):
            sample_idx += 1
            clay = float(rng.uniform(10.0, 55.0))
            sand = float(rng.uniform(10.0, max(12.0, 85.0 - clay)))
            silt = max(0.0, 100.0 - clay - sand)
            soc = float(rng.uniform(5.0, 35.0))
            cec = float(6.0 + 0.35 * clay + 0.25 * soc + rng.normal(0.0, 1.2))
            ph = float(rng.uniform(4.8, 7.6))
            ec = float(rng.uniform(0.1, 1.8))
            bdod = float(np.clip(1.55 - 0.012 * soc - 0.003 * clay + rng.normal(0.0, 0.08), 0.75, 1.75))
            wp = float(np.clip(4.0 + 0.42 * clay + 0.12 * soc - 2.0 * (bdod - 1.3) + rng.normal(0.0, 1.5), 3.0, 40.0))
            fc = float(np.clip(wp + 8.0 + 0.15 * silt + 0.18 * soc - 4.0 * (bdod - 1.3) + rng.normal(0.0, 1.5), wp + 3.0, 62.0))
            tex = classify_usda_texture(clay, sand, silt)
            sq_rows.append(
                {
                    "sample_id": f"wosis_{sample_idx}",
                    "source": "wosis",
                    "group_id": f"wosis_{sample_idx}",
                    "lon": base_lon + float(rng.uniform(0.1, 1.5)),
                    "lat": base_lat + float(rng.uniform(0.1, 1.5)),
                    "country_name": "Viet Nam",
                    "dataset_id": "wosis_mock",
                    "ph_h2o": ph,
                    "ec_ece_dsm": ec,
                    "ec_1to25_dsm": np.nan,
                    "ec_sensor_dsm": np.nan,
                    "ec_dsm": ec,
                    "clay_pct": clay,
                    "sand_pct": sand,
                    "silt_pct": silt,
                    "usda_texture": tex,
                    "soc_gkg": soc,
                    "cec_cmolkg": cec,
                    "bdod_gcm3": bdod,
                    "fc_vol_pct": fc,
                    "wp_vol_pct": wp,
                    "awc_vol_pct": fc - wp,
                    "moisture_pct": np.nan,
                    "temp_c": np.nan,
                    "n_mg_kg": np.nan,
                    "p_mg_kg": np.nan,
                    "k_mg_kg": np.nan,
                    "mendeley_sqi_ref": np.nan,
                    "split": split,
                }
            )

    sq_df = pd.DataFrame(sq_rows)
    train_sq = sq_df[sq_df["split"] == "train"]
    sqi_model = fit_data_driven_sqi(train_sq, list(CANONICAL_SQI_FEATURES))
    sq_df["sqi_score"] = transform_data_driven_sqi(sq_df, sqi_model)
    sq_df.to_csv(data_dir / "soil_quality_real_dataset.csv", index=False)

    pedotransfer_by_texture: dict[str, dict[str, object]] = {}
    for tex, grp in train_sq[train_sq["usda_texture"] != "unknown"].groupby("usda_texture"):
        pedotransfer_by_texture[str(tex)] = {
            "n_train_total": int(len(grp)),
            "fc_vol_pct": {
                "n": int(len(grp)),
                "median": float(grp["fc_vol_pct"].median()),
            },
            "wp_vol_pct": {
                "n": int(len(grp)),
                "median": float(grp["wp_vol_pct"].median()),
            },
            "awc_vol_pct": {
                "n": int(len(grp)),
                "median": float(grp["awc_vol_pct"].median()),
            },
        }

    (data_dir / "sqi_pca_params.json").write_text(
        json.dumps(
            {
                "sqi_model": sqi_model,
                "pedotransfer_by_texture": pedotransfer_by_texture,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return data_dir


def test_train_soil_models_exports_zero_pickle_artifacts_and_metrics(tmp_path: Path) -> None:
    data_dir = _create_mock_processed_data(tmp_path / "processed", seed=42)
    out_dir = tmp_path / "artifacts"

    summary = train_all_soil_models(
        data_dir=data_dir,
        out_dir=out_dir,
        seed=42,
        skip_charts=False,
    )

    assert summary["model_version"] == MODEL_VERSION

    # All 4 zero-pickle UBJ models + metadata JSON must exist
    for fname in (
        SENSOR_GUARD_XGB_FILENAME,
        PEDOTRANSFER_FC_XGB_FILENAME,
        PEDOTRANSFER_WP_XGB_FILENAME,
        SQI_FIELD_XGB_FILENAME,
        METADATA_FILENAME,
    ):
        fpath = out_dir / fname
        assert fpath.is_file(), f"Missing artifact: {fname}"
        assert fpath.stat().st_size > 0

    # Strictly zero pickle/joblib artifacts on disk
    pickle_files = list(out_dir.rglob("*.pkl")) + list(out_dir.rglob("*.joblib"))
    assert pickle_files == [], f"Unexpected pickle artifacts found: {pickle_files}"

    # All 5 CSV evaluation reports must exist with required schemas
    sg_bench = pd.read_csv(out_dir / "sensor_guard_benchmark.csv")
    assert len(sg_bench) == 5
    assert set(sg_bench["model"]) == {
        "logreg_balanced",
        "rf_balanced",
        "mlp_balanced",
        "xgboost_compact",
        "xgboost_noise_robust",
    }
    for col in (
        "clean_macro_f1",
        "noisy_macro_f1",
        "noise_f1_drop",
        "model_size_kb",
        "infer_ms_per_req",
    ):
        assert col in sg_bench.columns

    per_class = pd.read_csv(out_dir / "sensor_guard_per_class.csv")
    assert list(per_class["class_name"]) == list(SENSOR_GUARD_CLASSES)

    cv_df = pd.read_csv(out_dir / "sensor_guard_5fold_cv.csv")
    assert "mean" in set(cv_df["fold"].astype(str))
    assert "std" in set(cv_df["fold"].astype(str))
    assert bool(cv_df["zero_group_overlap"].all())

    ab_df = pd.read_csv(out_dir / "sensor_guard_ablation_and_subgroups.csv")
    assert {"all_20_features", "without_temp_med"}.issubset(set(ab_df["name"]))
    assert {
        "esp32_all",
        "mendeley_lsacroft_7in1",
        "mendeley_irrigation_iot",
        "mendeley_soil_sqi",
    }.issubset(set(ab_df["name"]))

    sq_bench = pd.read_csv(out_dir / "soil_quality_benchmark.csv")
    assert set(sq_bench["task"]) == {
        "sqi_from_field",
        "pedotransfer_fc",
        "pedotransfer_wp",
    }
    for col in (
        "test_r2",
        "test_mae",
        "test_rmse",
        "test_spearman",
        "cv5_r2_mean",
        "cv5_mae_mean",
    ):
        assert col in sq_bench.columns

    # All 5 publication charts exist and are non-empty PNGs
    charts_dir = out_dir / "charts"
    for chart_name in (
        "01_sensor_guard_model_benchmark.png",
        "02_sensor_guard_confusion_and_per_class.png",
        "03_sensor_guard_feature_importance_and_ablation.png",
        "04_soil_quality_sqi_and_texture_pedotransfer.png",
        "05_soil_quality_pedotransfer_parity_and_cv.png",
    ):
        cpath = charts_dir / chart_name
        assert cpath.is_file(), f"Missing chart: {chart_name}"
        assert cpath.stat().st_size > 1024


def test_soil_model_inference_gates_invalid_sensor_and_passes_ph_override(
    tmp_path: Path,
) -> None:
    data_dir = _create_mock_processed_data(tmp_path / "processed", seed=42)
    out_dir = tmp_path / "artifacts"
    train_all_soil_models(data_dir=data_dir, out_dir=out_dir, seed=42, skip_charts=True)

    model = SoilModel.from_dir(out_dir)

    # 1. Valid 10-sample soil window -> passes guard, computes soil quality & pH override
    valid_window = pd.DataFrame(
        {
            "moisture": [37.2, 38.1, 39.0, 38.4, 37.9, 38.8, 39.3, 38.0, 37.5, 38.6],
            "temperature": [26.2, 26.4, 26.5, 26.3, 26.6, 26.5, 26.7, 26.4, 26.2, 26.5],
            "ec_us": [405, 418, 425, 430, 415, 422, 435, 419, 412, 428],
            "ph_raw": [6.20, 6.25, 6.30, 6.28, 6.24, 6.26, 6.32, 6.27, 6.23, 6.29],
        }
    )
    soilgrids_ctx = {
        "clay_pct": 35.0,
        "sand_pct": 35.0,
        "silt_pct": 30.0,
        "soc_gkg": 18.0,
        "cec_cmolkg": 16.5,
    }

    res_valid = model.analyze_batch(valid_window, soilgrids_context=soilgrids_ctx)
    assert res_valid["status"] == "VALID_SOIL"
    assert res_valid["is_valid_soil"] is True
    assert res_valid["window_size"] == 10
    assert res_valid["is_single_sample_fallback"] is False
    assert sum(res_valid["probabilities"].values()) == pytest.approx(1.0, abs=1e-5)

    expected_ph_med = float(np.median(valid_window["ph_raw"]))
    assert res_valid["ph_override_for_crop_sdm"] == pytest.approx(expected_ph_med, abs=1e-6)

    sq = res_valid["soil_quality"]
    assert sq is not None
    assert 0.0 <= sq["sqi_score"] <= 100.0
    assert 0.0 <= sq["sqi_field_pred"] <= 100.0
    assert sq["sqi_tier"] in {"LOW", "MODERATE", "HIGH"}
    assert sq["usda_texture"] == "clay_loam"
    assert 1.0 <= sq["wp_vol_pct"] < sq["fc_vol_pct"] <= 75.0
    assert sq["awc_vol_pct"] == pytest.approx(sq["fc_vol_pct"] - sq["wp_vol_pct"], abs=1e-3)
    assert sq["moisture_status"] in {
        "DROUGHT_STRESS",
        "WATER_DEFICIT",
        "OPTIMAL",
        "EXCESS_WET",
    }

    # Verify already-extracted single-row feature DataFrame input path
    extracted_df = pd.DataFrame([extract_window_features(valid_window)])
    guard_from_feats = model.predict_sensor_guard(extracted_df)
    assert guard_from_feats["status"] == "VALID_SOIL"

    # Verify single-sample fallback flag
    single_row_guard = model.predict_sensor_guard(valid_window.iloc[[0]])
    assert single_row_guard["window_size"] == 1
    assert single_row_guard["is_single_sample_fallback"] is True

    # 2. Invalid batches -> must gate out soil_quality and ph_override_for_crop_sdm
    in_air_window = pd.DataFrame(
        {
            "moisture": [0.0] * 10,
            "temperature": [29.0, 29.1, 29.2, 28.9, 29.0, 29.1, 29.0, 29.2, 29.1, 29.0],
            "ec_us": [0.0] * 10,
            "ph_raw": [7.0, 7.0, 7.01, 6.99, 7.0, 7.0, 7.02, 6.98, 7.0, 7.0],
        }
    )
    water_window = pd.DataFrame(
        {
            "moisture": [100.0] * 10,
            "temperature": [25.5, 25.4, 25.6, 25.5, 25.5, 25.4, 25.6, 25.5, 25.5, 25.4],
            "ec_us": [15.0, 16.0, 17.0, 18.0, 16.0, 15.0, 19.0, 17.0, 16.0, 18.0],
            "ph_raw": [7.2, 7.18, 7.22, 7.21, 7.19, 7.20, 7.23, 7.18, 7.20, 7.21],
        }
    )
    stuck_window = pd.DataFrame(
        {
            "moisture": [42.0] * 10,
            "temperature": [26.0] * 10,
            "ec_us": [350.0] * 10,
            "ph_raw": [6.5] * 10,
        }
    )

    for bad_window in (in_air_window, water_window, stuck_window):
        res_bad = model.analyze_batch(bad_window, soilgrids_context=soilgrids_ctx)
        assert res_bad["is_valid_soil"] is False
        assert res_bad["status"] != "VALID_SOIL"
        assert res_bad["soil_quality"] is None
        assert res_bad["ph_override_for_crop_sdm"] is None

    # 3. Verify physical moisture_status boundaries directly from WP / MADP / FC
    base_phys = {
        "ph_h2o": 6.2,
        "ec_dsm": 0.4,
        "clay_pct": 35.0,
        "sand_pct": 35.0,
        "silt_pct": 30.0,
        "soc_gkg": 18.0,
        "cec_cmolkg": 16.0,
        "fc_vol_pct": 40.0,
        "wp_vol_pct": 20.0,
    }
    assert model.predict_soil_quality({**base_phys, "moisture_pct": 15.0})["moisture_status"] == "DROUGHT_STRESS"
    assert model.predict_soil_quality({**base_phys, "moisture_pct": 25.0})["moisture_status"] == "WATER_DEFICIT"
    assert model.predict_soil_quality({**base_phys, "moisture_pct": 35.0})["moisture_status"] == "OPTIMAL"
    assert model.predict_soil_quality({**base_phys, "moisture_pct": 45.0})["moisture_status"] == "EXCESS_WET"


def test_noise_perturbation_never_clamps_saturated_moisture_or_zero_ec() -> None:
    rows = []
    for i in range(25):
        rows.append(
            {
                **{c: 0.0 for c in BATCH_FEATURE_COLS},
                "moisture_med": 100.0 if i < 15 else 42.5,
                "temp_med": 26.0,
                "ec_med": 0.0 if i < 15 else 380.0,
                "ph_med": 6.5,
                "ec_log": 0.0 if i < 15 else math.log1p(380.0),
                "ec_per_moisture": 0.0 if i < 15 else 380.0 / 42.5,
                "moist_sat_margin": 0.0 if i < 15 else 100.0 - 42.5,
                "window_size": 10.0,
            }
        )
    df = pd.DataFrame(rows)
    original_snapshot = df.copy(deep=True)

    pert_a = _perturb_sensor_guard_features(df, seed=42, temp_sigma=0.5)
    pert_b = _perturb_sensor_guard_features(df, seed=42, temp_sigma=0.5)

    # Original DataFrame must remain untouched and perturbation must be deterministic
    pd.testing.assert_frame_equal(df, original_snapshot)
    pd.testing.assert_frame_equal(pert_a, pert_b)

    sat_rows = pert_a.iloc[:15]
    assert bool((sat_rows["moisture_med"] < 100.0).all())
    assert bool((sat_rows["moisture_med"] >= 95.0).all())
    assert bool((sat_rows["ec_med"] > 0.0).all())
    assert bool((sat_rows["ec_med"] <= 3.0).all())

    # Derived features must remain strictly consistent with perturbed medians
    np.testing.assert_allclose(
        pert_a["ec_log"].to_numpy(),
        np.log1p(np.maximum(0.0, pert_a["ec_med"].to_numpy())),
        rtol=1e-7,
        atol=1e-7,
    )
    np.testing.assert_allclose(
        pert_a["moist_sat_margin"].to_numpy(),
        100.0 - pert_a["moisture_med"].to_numpy(),
        rtol=1e-7,
        atol=1e-7,
    )
    np.testing.assert_allclose(
        pert_a["ec_per_moisture"].to_numpy(),
        pert_a["ec_med"].to_numpy() / np.maximum(pert_a["moisture_med"].to_numpy(), 1.0),
        rtol=1e-7,
        atol=1e-7,
    )
