from __future__ import annotations

import json
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.crop_sdm.fetch_soilgrids import ENV_FEATURE_COLS
from src.crop_sdm.inference_crop_sdm import (
    DEFAULT_GROUP_SUITABILITY_THRESHOLDS,
    RISK_TIER_BETA,
    CropSDMModel,
    get_crop_risk_tier,
)
from src.crop_sdm.train_crop_sdm import (
    _tune_group_suitability_thresholds_oof,
    train_and_evaluate_crop_sdm,
)


def _make_synthetic_crop_sdm_fixture(tmp_path: Path) -> tuple[Path, Path]:
    """Create a fast, separable synthetic mini-dataset with tri-state -1 masks & NaNs."""
    rng = np.random.default_rng(123)

    crops_cfg = [
        {
            "crop_id": "rice",
            "name_vi": "Lúa nước",
            "group": "cereal",
            "scientific_name": "Oryza sativa",
            "label_strategy": "cropgrids",
        },
        {
            "crop_id": "coffee",
            "name_vi": "Cà phê",
            "group": "industrial",
            "scientific_name": "Coffea canephora",
            "label_strategy": "cropgrids",
        },
        {
            "crop_id": "pepper",
            "name_vi": "Hồ tiêu",
            "group": "spice",
            "scientific_name": "Piper nigrum",
            "label_strategy": "cropgrids",
        },
        {
            "crop_id": "durian",
            "name_vi": "Sầu riêng",
            "group": "fruit",
            "scientific_name": "Durio zibethinus",
            "label_strategy": "gbif",
        },
        {
            "crop_id": "strawberry",
            "name_vi": "Dâu tây",
            "group": "fruit",
            "scientific_name": "Fragaria x ananassa",
            "label_strategy": "gbif",
        },
        {
            "crop_id": "ultra_rare",
            "name_vi": "Cây siêu hiếm",
            "group": "fruit",
            "scientific_name": "Rareus exampleus",
            "label_strategy": "gbif",
        },
    ]

    n_train, n_val, n_test = 240, 80, 80
    n_total = n_train + n_val + n_test
    splits = np.array(["train"] * n_train + ["val"] * n_val + ["test"] * n_test)

    # Geographic coordinates spanning SEA + Vietnam (ensure plenty of in_vietnam in test)
    lons = np.concatenate(
        [
            rng.uniform(100.0, 110.0, size=n_train),
            rng.uniform(102.5, 109.5, size=n_val),
            rng.uniform(102.5, 109.5, size=n_test),
        ]
    )
    lats = np.concatenate(
        [
            rng.uniform(8.5, 23.0, size=n_train),
            rng.uniform(9.0, 22.5, size=n_val),
            rng.uniform(9.0, 22.5, size=n_test),
        ]
    )
    in_vietnam = (lons >= 102.0) & (lons <= 110.0) & (lats >= 8.0) & (lats <= 24.0)
    spatial_block = [f"b_{int(lo // 2)}_{int(la // 2)}" for lo, la in zip(lons, lats)]

    # Label sources: half cropgrids_grid (where GBIF crops must be masked -1), rest gbif/background
    sources = np.where(
        np.arange(n_total) % 3 == 0,
        "cropgrids_grid",
        np.where(np.arange(n_total) % 3 == 1, "gbif_presence", "land_background"),
    )

    # Generate 17 realistic environmental features
    feat_data: dict[str, np.ndarray] = {}
    for col in ENV_FEATURE_COLS:
        feat_data[col] = rng.normal(loc=20.0, scale=5.0, size=n_total).astype(np.float64)

    feat_data["bio1"] = rng.uniform(15.0, 29.0, size=n_total)
    feat_data["bio12"] = rng.uniform(900.0, 3200.0, size=n_total)
    feat_data["elev_m"] = rng.uniform(5.0, 1600.0, size=n_total)
    feat_data["soil_ph"] = rng.uniform(4.2, 7.8, size=n_total)
    feat_data["soil_clay_pct"] = rng.uniform(10.0, 60.0, size=n_total)
    feat_data["soil_sand_pct"] = rng.uniform(10.0, 65.0, size=n_total)

    # Deliberately skew bio4 in val/test so we can verify train-only median imputation (zero leakage!)
    feat_data["bio4"] = np.concatenate(
        [
            np.full(n_train, 100.0, dtype=np.float64) + rng.normal(0.0, 2.0, size=n_train),
            np.full(n_val, 950.0, dtype=np.float64),
            np.full(n_test, 999.0, dtype=np.float64),
        ]
    )

    # Inject NaNs across splits to test imputation
    feat_data["soil_soc_gkg"][[0, 5, n_train + 1, n_train + n_val + 2]] = np.nan
    feat_data["bio4"][[1, n_train + 2, n_train + n_val + 3]] = np.nan

    # Separable synthetic ecological targets
    rice_y = ((feat_data["elev_m"] < 600.0) & (feat_data["bio12"] > 1500.0)).astype(np.int8)
    coffee_y = ((feat_data["elev_m"] > 500.0) & (feat_data["soil_ph"] < 6.2)).astype(np.int8)
    pepper_y = ((feat_data["bio1"] > 22.0) & (feat_data["soil_ph"] < 6.0)).astype(np.int8)

    # GBIF crops: masked -1 on pure cropgrids_grid cells!
    durian_raw = ((feat_data["bio1"] > 23.0) & (feat_data["bio12"] > 1800.0)).astype(np.int8)
    strawberry_raw = ((feat_data["bio1"] < 20.5) & (feat_data["elev_m"] > 800.0)).astype(np.int8)

    is_pure_cg = sources == "cropgrids_grid"
    durian_y = np.where(is_pure_cg, -1, durian_raw).astype(np.int8)
    strawberry_y = np.where(is_pure_cg, -1, strawberry_raw).astype(np.int8)

    # Ultra-rare crop: only 2 positives in train, 0 in test -> must be skipped cleanly without crashing
    ultra_rare_y = np.where(is_pure_cg, -1, 0).astype(np.int8)
    non_cg_train = np.where((splits == "train") & (~is_pure_cg))[0]
    ultra_rare_y[non_cg_train[:2]] = 1

    df = pd.DataFrame(
        {
            "lon": lons,
            "lat": lats,
            "in_vietnam": in_vietnam,
            "label_source": sources,
            "spatial_block": spatial_block,
            "split": splits,
            **feat_data,
            "rice": rice_y,
            "coffee": coffee_y,
            "pepper": pepper_y,
            "durian": durian_y,
            "strawberry": strawberry_y,
            "ultra_rare": ultra_rare_y,
        }
    )

    dataset_csv = tmp_path / "mini_crop_sdm.csv"
    crops_cfg_path = tmp_path / "mini_crops.json"
    df.to_csv(dataset_csv, index=False, encoding="utf-8")
    crops_cfg_path.write_text(json.dumps(crops_cfg, indent=2, ensure_ascii=False), encoding="utf-8")
    return dataset_csv, crops_cfg_path


def test_tristate_mask_train_only_medians_and_exports(tmp_path: Path) -> None:
    dataset_csv, crops_cfg_path = _make_synthetic_crop_sdm_fixture(tmp_path)
    out_dir = tmp_path / "artifacts"

    result = train_and_evaluate_crop_sdm(
        dataset_csv=dataset_csv,
        crops_cfg_path=crops_cfg_path,
        out_dir=out_dir,
        seed=42,
    )

    assert isinstance(result, dict)

    # 1. Required files and all 7 charts exist
    xgb_zip = out_dir / "model_crop_sdm_xgb_bundle.zip"
    mlp_joblib = out_dir / "model_crop_sdm_mlp.joblib"
    meta_json = out_dir / "metadata_crop_sdm.json"
    bench_csv = out_dir / "benchmark_models.csv"
    per_crop_csv = out_dir / "per_crop_metrics.csv"
    vn_val_csv = out_dir / "vietnam_regional_validation.csv"
    tvt_csv = out_dir / "train_val_test_summary.csv"
    cv5_csv = out_dir / "spatial_5fold_cv.csv"
    cmp_csv = out_dir / "threshold_strategy_comparison.csv"

    for p in (
        xgb_zip,
        mlp_joblib,
        meta_json,
        bench_csv,
        per_crop_csv,
        vn_val_csv,
        tvt_csv,
        cv5_csv,
        cmp_csv,
    ):
        assert p.is_file() and p.stat().st_size > 0, f"Missing or empty artifact: {p}"

    chart_names = [
        "01_spatial_blocks_and_data_coverage.png",
        "02_model_benchmark_comparison.png",
        "03_per_crop_auc_and_calibration.png",
        "04_vietnam_8_regions_showcase.png",
        "05_learning_curve_overfitting_check.png",
        "06_train_val_test_and_5fold_cv.png",
        "07_feature_importance.png",
    ]
    for name in chart_names:
        chart_path = out_dir / "charts" / name
        assert chart_path.is_file() and chart_path.stat().st_size > 1000, f"Missing chart: {name}"

    # 2. Zero pickle in XGBoost ZIP bundle (only .ubj files)
    with zipfile.ZipFile(xgb_zip, "r") as zf:
        names = zf.namelist()
        assert len(names) >= 5
        assert all(n.endswith(".ubj") for n in names)
        assert not any(n.endswith((".pkl", ".pickle", ".joblib")) for n in names)

    # 3. Train-only median imputation, train_prior, v1.2 group thresholds & 5-fold CV metadata checks
    meta = json.loads(meta_json.read_text(encoding="utf-8"))
    assert meta["model_version"] == "crop-sdm-v1.2"
    assert meta["synthetic_fao_rows"] == 0
    assert meta["fold_isolated_prior_verified"] is True
    assert set(meta["group_suitability_thresholds"].keys()) == set(RISK_TIER_BETA.keys())
    assert meta["risk_tier_beta"] == RISK_TIER_BETA
    assert "oof_threshold_audit" in meta
    assert "threshold_strategy_comparison" in meta
    cmp_df = pd.read_csv(cmp_csv)
    assert set(cmp_df["strategy"]) == {"per_crop_raw_p_val10", "group_suitability_oof_3tier"}
    assert meta["feature_cols"] == ENV_FEATURE_COLS
    assert 95.0 <= meta["train_medians"]["bio4"] <= 105.0, (
        f"Leakage detected in train_medians['bio4']: {meta['train_medians']['bio4']}"
    )
    for c_meta in meta["crops"]:
        assert "train_prior" in c_meta
        assert "fallback_prob" in c_meta
        assert c_meta["train_prior"] == pytest.approx(c_meta["fallback_prob"])

    assert "train_val_test_summary" in meta
    assert "spatial_5fold_cv" in meta
    cv5_meta = meta["spatial_5fold_cv"]
    for key in (
        "cv5_macro_roc_auc_mean",
        "cv5_macro_roc_auc_std",
        "cv5_macro_pr_auc_mean",
        "cv5_macro_pr_auc_std",
        "cv5_macro_f1_mean",
        "cv5_macro_f1_std",
        "cv5_mean_brier_mean",
        "cv5_mean_brier_std",
    ):
        assert key in cv5_meta and cv5_meta[key] is not None

    # 4. Tri-state -1 mask, early stopping best_iteration & rare crop handling in per_crop_metrics.csv
    per_crop = pd.read_csv(per_crop_csv).set_index("crop_id")
    assert len(per_crop) == 6
    assert "best_iteration" in per_crop.columns
    assert int(per_crop.loc["rice", "best_iteration"]) >= 0
    # GBIF crop with -1 masks must still learn cleanly and reach high AUC
    assert per_crop.loc["durian", "test_auc"] > 0.85
    assert per_crop.loc["rice", "test_auc"] > 0.85
    # Ultra-rare crop (<5 train pos, 0 test pos) must be skipped cleanly (NaN AUC, no crash)
    assert int(per_crop.loc["ultra_rare", "train_pos"]) == 2
    assert pd.isna(per_crop.loc["ultra_rare", "test_auc"])

    # 5. Train/Val/Test summary & 5-fold CV CSVs
    tvt = pd.read_csv(tvt_csv)
    assert {"group", "split", "macro_roc_auc", "macro_pr_auc", "macro_f1", "mean_brier"}.issubset(tvt.columns)
    assert set(tvt["group"]).issuperset({"all", "cropgrids", "gbif"})
    cv5_df = pd.read_csv(cv5_csv)
    assert len(cv5_df) == 5
    assert {
        "fold",
        "macro_roc_auc",
        "macro_pr_auc",
        "macro_f1",
        "macro_precision",
        "macro_recall",
        "mean_brier",
    }.issubset(cv5_df.columns)

    # 6. Benchmark table has all 3 models with finite metrics
    bench = pd.read_csv(bench_csv)
    assert list(bench["model"]) == ["logistic_baseline", "mlp_compact", "xgboost_compact"]
    assert bench["test_macro_roc_auc"].notna().all()
    assert (bench["artifact_size_mb"] > 0).all()
    assert (bench["inference_ms_per_req"] > 0).all()

    # 7. Vietnam 8-region validation CSV has 8 iconic rows with suitability & prob
    vn_df = pd.read_csv(vn_val_csv)
    assert len(vn_df) == 8
    assert {
        "region",
        "lon",
        "lat",
        "bio1",
        "bio12",
        "elev_m",
        "soil_ph",
        "top1_crop",
        "top1_suitability",
        "top1_prob",
    }.issubset(vn_df.columns)


def test_inference_bundle_roundtrip_imputation_and_recommend(tmp_path: Path) -> None:
    dataset_csv, crops_cfg_path = _make_synthetic_crop_sdm_fixture(tmp_path)
    out_dir = tmp_path / "artifacts"

    train_and_evaluate_crop_sdm(
        dataset_csv=dataset_csv,
        crops_cfg_path=crops_cfg_path,
        out_dir=out_dir,
        seed=42,
    )

    xgb_model = CropSDMModel.from_dir(out_dir, backend="xgboost")
    mlp_model = CropSDMModel.from_dir(out_dir, backend="mlp")

    # Build test DataFrame with reversed columns, one missing column, and NaNs
    cols_shuffled = list(reversed(ENV_FEATURE_COLS[:-1]))  # deliberately omit last col
    sample_df = pd.DataFrame(
        [
            {c: float(i + 1) for i, c in enumerate(cols_shuffled)},
            {c: np.nan for c in cols_shuffled},
        ]
    )

    for model in (xgb_model, mlp_model):
        probs = model.predict_proba(sample_df)
        assert list(probs.columns) == ["rice", "coffee", "pepper", "durian", "strawberry", "ultra_rare"]
        assert probs.shape == (2, 6)
        assert all(dt == np.float32 for dt in probs.dtypes)
        assert not probs.isna().any().any()
        assert (probs.to_numpy() >= 0.0).all() and (probs.to_numpy() <= 1.0).all()

    # Verify recommend() output contract (suitability default + probability mode) & ph_override sensitivity
    base_env = {
        "bio1": 21.0,
        "bio12": 2200.0,
        "elev_m": 1000.0,
        "soil_ph": 7.5,
        "soil_clay_pct": 35.0,
        "soil_sand_pct": 25.0,
    }
    recs_suit = xgb_model.recommend(base_env, top_k=4, ph_override=7.5)
    recs_prob = xgb_model.recommend(base_env, top_k=4, ph_override=7.5, rank_by="probability")

    assert len(recs_suit) == 4
    expected_keys = {
        "rank",
        "crop_id",
        "name_vi",
        "group",
        "label_source",
        "probability",
        "suitability_score",
        "ecological_lift",
        "prior",
        "threshold",
        "recommended",
        "risk_tier",
        "suitability_threshold",
        "recommendation_tier",
    }
    for idx, item in enumerate(recs_suit, start=1):
        assert set(item.keys()) == expected_keys
        assert item["rank"] == idx
        assert 0.0 <= item["probability"] <= 1.0
        assert 0.0 <= item["suitability_score"] <= 1.0
        p = item["probability"]
        pr = item["prior"]
        expected_suit = (p / (p + pr)) if (p + pr) > 0 else 0.0
        assert item["suitability_score"] == pytest.approx(expected_suit, abs=1e-4)
        assert item["ecological_lift"] == pytest.approx(p / max(pr, 1e-4), abs=1e-3)
        assert isinstance(item["recommended"], bool)
        assert item["risk_tier"] == get_crop_risk_tier(item["crop_id"])
        assert item["recommended"] == (
            item["suitability_score"] >= item["suitability_threshold"]
        )
        s_val = item["suitability_score"]
        s_thr = item["suitability_threshold"]
        if s_val >= min(0.95, s_thr + 0.10):
            assert item["recommendation_tier"] == "HIGH_SUITABILITY"
        elif s_val >= s_thr:
            assert item["recommendation_tier"] == "MODERATE_SUITABILITY"
        else:
            assert item["recommendation_tier"] == "LOW_SUITABILITY"

    for item in recs_prob:
        assert item["recommended"] == (item["probability"] >= item["threshold"])

    # Default rank_by="suitability" sorted descending by suitability_score
    suit_list = [r["suitability_score"] for r in recs_suit]
    assert suit_list == sorted(suit_list, reverse=True)

    # rank_by="probability" sorted descending by probability
    probs_list = [r["probability"] for r in recs_prob]
    assert probs_list == sorted(probs_list, reverse=True)

    # Coffee prefers soil_ph < 6.2 in synthetic generator -> acid override must raise coffee prob
    prob_high = {r["crop_id"]: r["probability"] for r in xgb_model.recommend(base_env, top_k=6, ph_override=7.5)}
    prob_acid = {r["crop_id"]: r["probability"] for r in xgb_model.recommend(base_env, top_k=6, ph_override=4.8)}
    assert prob_acid["coffee"] > prob_high["coffee"]

    with pytest.raises(ValueError):
        xgb_model.recommend(base_env, rank_by="invalid_mode")

    with pytest.raises(ValueError):
        CropSDMModel.from_dir(out_dir, backend="unsupported_backend")


def test_all_29_crops_map_cleanly_to_three_risk_tiers() -> None:
    crops_cfg_path = (
        Path(__file__).resolve().parents[1] / "config" / "crops_vn_core.json"
    )
    crops_cfg = json.loads(crops_cfg_path.read_text(encoding="utf-8"))
    assert len(crops_cfg) == 29

    assert RISK_TIER_BETA == {
        "perennial_high_capex": 0.8,
        "staple_mid_cycle": 1.0,
        "short_cycle_veg": 1.2,
    }
    assert DEFAULT_GROUP_SUITABILITY_THRESHOLDS == {
        "perennial_high_capex": 0.68,
        "staple_mid_cycle": 0.65,
        "short_cycle_veg": 0.60,
    }

    tier_counts: dict[str, int] = {k: 0 for k in RISK_TIER_BETA}
    for entry in crops_cfg:
        cid = str(entry["crop_id"])
        tier = get_crop_risk_tier(cid)
        assert tier in RISK_TIER_BETA
        tier_counts[tier] += 1

    assert tier_counts == {
        "perennial_high_capex": 13,
        "staple_mid_cycle": 8,
        "short_cycle_veg": 8,
    }
    # Unknown crop ID defaults cleanly to staple_mid_cycle
    assert get_crop_risk_tier("unknown_experimental_crop") == "staple_mid_cycle"


def test_oof_group_suitability_tuning_uses_fold_isolated_prior_and_excludes_test() -> None:
    rng = np.random.default_rng(77)
    # Build 5 spatial blocks with deliberately different positive rates per block
    # so each fold's train_prior MUST differ from the full dev prior!
    block_pos_rates = {
        "blk_0": 0.10,
        "blk_1": 0.25,
        "blk_2": 0.45,
        "blk_3": 0.65,
        "blk_4": 0.85,
    }
    rows: list[dict[str, object]] = []
    for blk, rate in block_pos_rates.items():
        n_blk = 60
        for i in range(n_blk):
            is_pos = int(i < int(round(n_blk * rate)))
            row: dict[str, object] = {
                "spatial_block": blk,
                "split": "train" if i < 50 else "val",
            }
            for col in ENV_FEATURE_COLS:
                row[col] = float(rng.normal(20.0 + (4.0 if is_pos else 0.0), 1.5))
            row["durian"] = is_pos  # perennial_high_capex
            row["rice"] = is_pos  # staple_mid_cycle
            row["cabbage"] = is_pos  # short_cycle_veg
            rows.append(row)

    dev_df = pd.DataFrame(rows)
    crop_ids = ["durian", "rice", "cabbage"]
    full_dev_prior_rice = float(np.mean(dev_df["rice"] == 1))

    thresholds, oof_audit = _tune_group_suitability_thresholds_oof(
        dev_df=dev_df,
        crop_ids=crop_ids,
        feature_cols=ENV_FEATURE_COLS,
        seed=42,
    )

    assert set(thresholds.keys()) == set(RISK_TIER_BETA.keys())
    for tier, thr in thresholds.items():
        assert 0.45 <= thr <= 0.85, f"Out-of-grid threshold for {tier}: {thr}"

    assert oof_audit["fold_isolated_prior_verified"] is True
    assert oof_audit["test_split_excluded"] is True
    rice_priors = oof_audit["per_crop_fold_priors"]["rice"]
    assert rice_priors["min_fold_prior"] < full_dev_prior_rice < rice_priors["max_fold_prior"]
    assert len(set(round(p, 6) for p in rice_priors["fold_priors"])) >= 4

    # Must explicitly refuse any DataFrame containing held-out 'test' rows
    contaminated_df = dev_df.copy()
    contaminated_df.loc[0, "split"] = "test"
    with pytest.raises(ValueError, match="test"):
        _tune_group_suitability_thresholds_oof(
            dev_df=contaminated_df,
            crop_ids=crop_ids,
            feature_cols=ENV_FEATURE_COLS,
            seed=42,
        )


def test_recommend_returns_exact_recommendation_tiers_and_fallback() -> None:
    # Construct deterministic CropSDMModel using fallback_prob models (booster=None)
    # so predicted prob == fallback_prob, or override via dummy sklearn-like predictor!
    class _FixedProbModel:
        def __init__(self, p: float) -> None:
            self._p = float(p)
            self.classes_ = np.array([0, 1])

        def predict_proba(self, X: np.ndarray) -> np.ndarray:
            n = len(X)
            return np.column_stack(
                [np.full(n, 1.0 - self._p), np.full(n, self._p)]
            )

    # Prior = 0.20 for all 3 crops:
    # - durian (perennial_high_capex, s_thr=0.70 -> high>=0.80): p=0.85 -> S=0.85/1.05=0.8095 -> HIGH_SUITABILITY
    # - rice (staple_mid_cycle, s_thr=0.65 -> high>=0.75):       p=0.45 -> S=0.45/0.65=0.6923 -> MODERATE_SUITABILITY
    # - cabbage (short_cycle_veg, s_thr=0.60 -> high>=0.70):     p=0.20 -> S=0.20/0.40=0.5000 -> LOW_SUITABILITY
    crops = [
        {"crop_id": "durian", "name_vi": "Sầu riêng", "group": "fruit", "label_source": "gbif", "train_prior": 0.20, "fallback_prob": 0.20},
        {"crop_id": "rice", "name_vi": "Lúa nước", "group": "cereal", "label_source": "cropgrids", "train_prior": 0.20, "fallback_prob": 0.20},
        {"crop_id": "cabbage", "name_vi": "Bắp cải", "group": "vegetable", "label_source": "cropgrids", "train_prior": 0.20, "fallback_prob": 0.20},
    ]
    models = {
        "durian": _FixedProbModel(0.85),
        "rice": _FixedProbModel(0.45),
        "cabbage": _FixedProbModel(0.20),
    }
    model = CropSDMModel(
        backend="mlp",
        feature_cols=ENV_FEATURE_COLS,
        train_medians={c: 0.0 for c in ENV_FEATURE_COLS},
        crops=crops,
        thresholds={"durian": 0.5, "rice": 0.5, "cabbage": 0.5},
        group_suitability_thresholds={
            "perennial_high_capex": 0.70,
            "staple_mid_cycle": 0.65,
            "short_cycle_veg": 0.60,
        },
        model_version="crop-sdm-v1.2",
        models=models,
        scaler=None,
    )

    recs = model.recommend({"bio1": 25.0}, top_k=3, rank_by="suitability")
    by_id = {r["crop_id"]: r for r in recs}

    assert by_id["durian"]["risk_tier"] == "perennial_high_capex"
    assert by_id["durian"]["suitability_threshold"] == pytest.approx(0.70)
    assert by_id["durian"]["recommendation_tier"] == "HIGH_SUITABILITY"
    assert by_id["durian"]["recommended"] is True

    assert by_id["rice"]["risk_tier"] == "staple_mid_cycle"
    assert by_id["rice"]["suitability_threshold"] == pytest.approx(0.65)
    assert by_id["rice"]["recommendation_tier"] == "MODERATE_SUITABILITY"
    assert by_id["rice"]["recommended"] is True

    assert by_id["cabbage"]["risk_tier"] == "short_cycle_veg"
    assert by_id["cabbage"]["suitability_threshold"] == pytest.approx(0.60)
    assert by_id["cabbage"]["recommendation_tier"] == "LOW_SUITABILITY"
    assert by_id["cabbage"]["recommended"] is False

    # Backward-compatible fallback when group_suitability_thresholds is omitted
    fallback_model = CropSDMModel(
        backend="mlp",
        feature_cols=ENV_FEATURE_COLS,
        train_medians={c: 0.0 for c in ENV_FEATURE_COLS},
        crops=crops,
        thresholds={"durian": 0.5, "rice": 0.5, "cabbage": 0.5},
        model_version="crop-sdm-v1.1",
        models=models,
        scaler=None,
    )
    assert fallback_model.group_suitability_thresholds == DEFAULT_GROUP_SUITABILITY_THRESHOLDS
