from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import xgboost as xgb

from src.soil_data.build_sensor_guard_dataset import (
    BATCH_FEATURE_COLS,
    extract_window_features,
)
from src.soil_data.build_soil_quality_dataset import (
    classify_usda_texture,
    transform_data_driven_sqi,
)

MODEL_VERSION = "soil-guard-sqi-v1.1"
SENSOR_GUARD_CLASSES: tuple[str, ...] = (
    "VALID_SOIL",
    "IN_AIR",
    "WATER_OR_FAULT",
    "DRIFT_OR_STUCK_SENSOR",
)
SENSOR_GUARD_XGB_FILENAME = "model_sensor_guard_xgb.ubj"
PEDOTRANSFER_FC_XGB_FILENAME = "model_pedotransfer_fc_xgb.ubj"
PEDOTRANSFER_WP_XGB_FILENAME = "model_pedotransfer_wp_xgb.ubj"
SQI_FIELD_XGB_FILENAME = "model_sqi_field_xgb.ubj"
METADATA_FILENAME = "metadata_soil_model.json"

FIELD_SOIL_FEATURES: list[str] = [
    "ph_h2o",
    "ec_dsm",
    "clay_pct",
    "sand_pct",
    "silt_pct",
    "soc_gkg",
    "cec_cmolkg",
    "bdod_gcm3",
]
PEDOTRANSFER_FEATURES: list[str] = [
    "clay_pct",
    "sand_pct",
    "silt_pct",
    "soc_gkg",
    "cec_cmolkg",
    "ph_h2o",
    "bdod_gcm3",
]

_SOILGRIDS_ALIAS_MAP: dict[str, str] = {
    "soil_ph": "ph_h2o",
    "soil_clay_pct": "clay_pct",
    "soil_sand_pct": "sand_pct",
    "soil_silt_pct": "silt_pct",
    "soil_soc_gkg": "soc_gkg",
    "soil_cec_cmolkg": "cec_cmolkg",
    "soil_bdod_gcm3": "bdod_gcm3",
}

DEFAULT_SQI_TIER_CUTOFFS: tuple[float, float] = (33.33, 66.67)


def _load_ubj_booster(path: Path) -> xgb.Booster:
    if not path.is_file():
        raise FileNotFoundError(f"Missing XGBoost UBJ model artifact: {path}")
    booster = xgb.Booster()
    booster.load_model(str(path))
    booster.set_param({"nthread": 1})
    return booster


def _to_finite_float(val: Any) -> float | None:
    if val is None:
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _prepare_matrix(
    df: pd.DataFrame,
    feature_cols: list[str],
    train_medians: dict[str, float],
) -> np.ndarray:
    n_rows = len(df)
    arr = np.empty((n_rows, len(feature_cols)), dtype=np.float32)
    for j, col in enumerate(feature_cols):
        med = _to_finite_float(train_medians.get(col, 0.0))
        if med is None:
            med = 0.0
        if col in df.columns:
            vals = pd.to_numeric(df[col], errors="coerce").to_numpy(
                dtype=np.float32, copy=True
            )
            bad = ~np.isfinite(vals)
            if np.any(bad):
                vals[bad] = np.float32(med)
            arr[:, j] = vals
        else:
            arr[:, j] = np.float32(med)
    return arr


class SoilModel:
    """Zero-pickle inference wrapper for Model 2 (Sensor Guard + Soil Quality & Pedotransfer)."""

    def __init__(
        self,
        *,
        model_version: str,
        sensor_guard_classes: tuple[str, ...],
        sensor_guard_feature_cols: list[str],
        sensor_guard_train_medians: dict[str, float],
        sensor_guard_booster: xgb.Booster,
        pedotransfer_feature_cols: list[str],
        pedotransfer_fc_train_medians: dict[str, float],
        pedotransfer_wp_train_medians: dict[str, float],
        pedotransfer_fc_booster: xgb.Booster,
        pedotransfer_wp_booster: xgb.Booster,
        sqi_field_feature_cols: list[str],
        sqi_field_train_medians: dict[str, float],
        sqi_field_booster: xgb.Booster,
        sqi_model: dict[str, Any],
        pedotransfer_by_texture: dict[str, dict[str, Any]],
        sqi_tier_cutoffs: tuple[float, float] = DEFAULT_SQI_TIER_CUTOFFS,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        self.model_version = str(model_version)
        self.sensor_guard_classes = tuple(str(c) for c in sensor_guard_classes)
        self.sensor_guard_feature_cols = list(sensor_guard_feature_cols)
        self.sensor_guard_train_medians = {
            str(k): float(v) for k, v in sensor_guard_train_medians.items()
        }
        self.sensor_guard_booster = sensor_guard_booster

        self.pedotransfer_feature_cols = list(pedotransfer_feature_cols)
        self.pedotransfer_fc_train_medians = {
            str(k): float(v) for k, v in pedotransfer_fc_train_medians.items()
        }
        self.pedotransfer_wp_train_medians = {
            str(k): float(v) for k, v in pedotransfer_wp_train_medians.items()
        }
        self.pedotransfer_fc_booster = pedotransfer_fc_booster
        self.pedotransfer_wp_booster = pedotransfer_wp_booster

        self.sqi_field_feature_cols = list(sqi_field_feature_cols)
        self.sqi_field_train_medians = {
            str(k): float(v) for k, v in sqi_field_train_medians.items()
        }
        self.sqi_field_booster = sqi_field_booster

        self.sqi_model = dict(sqi_model)
        self.pedotransfer_by_texture = dict(pedotransfer_by_texture)
        low_hi, mod_hi = float(sqi_tier_cutoffs[0]), float(sqi_tier_cutoffs[1])
        self.sqi_tier_cutoffs = (min(low_hi, mod_hi), max(low_hi, mod_hi))
        self.metadata = dict(metadata) if metadata is not None else {}

    @classmethod
    def from_dir(cls, artifact_dir: Path | str) -> SoilModel:
        artifact_path = Path(artifact_dir)
        meta_path = artifact_path / METADATA_FILENAME
        if not meta_path.is_file():
            raise FileNotFoundError(f"Missing SoilModel metadata file: {meta_path}")

        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        sg_meta = meta.get("sensor_guard", {})
        sq_meta = meta.get("soil_quality", {})

        model_version = str(meta.get("model_version", MODEL_VERSION))
        sg_classes = tuple(sg_meta.get("classes", SENSOR_GUARD_CLASSES))
        sg_features = list(sg_meta.get("feature_cols", BATCH_FEATURE_COLS))
        sg_medians = {
            str(k): float(v)
            for k, v in sg_meta.get("train_medians", {}).items()
        }

        pt_features = list(
            sq_meta.get("pedotransfer_feature_cols", PEDOTRANSFER_FEATURES)
        )
        pt_fc_medians = {
            str(k): float(v)
            for k, v in sq_meta.get("pedotransfer_fc_train_medians", {}).items()
        }
        pt_wp_medians = {
            str(k): float(v)
            for k, v in sq_meta.get("pedotransfer_wp_train_medians", {}).items()
        }
        sqi_field_features = list(
            sq_meta.get("sqi_field_feature_cols", FIELD_SOIL_FEATURES)
        )
        sqi_field_medians = {
            str(k): float(v)
            for k, v in sq_meta.get("sqi_field_train_medians", {}).items()
        }

        sqi_model = sq_meta.get("sqi_model")
        if not isinstance(sqi_model, dict) or not sqi_model:
            raise KeyError("Missing 'soil_quality.sqi_model' in metadata_soil_model.json")

        pedotransfer_by_texture = sq_meta.get("pedotransfer_by_texture", {})
        raw_cutoffs = sq_meta.get("sqi_tier_cutoffs", list(DEFAULT_SQI_TIER_CUTOFFS))
        if isinstance(raw_cutoffs, (list, tuple)) and len(raw_cutoffs) >= 2:
            sqi_tier_cutoffs = (float(raw_cutoffs[0]), float(raw_cutoffs[1]))
        else:
            sqi_tier_cutoffs = DEFAULT_SQI_TIER_CUTOFFS

        artifacts = meta.get("artifacts", {})
        sg_file = str(artifacts.get("sensor_guard_xgb", SENSOR_GUARD_XGB_FILENAME))
        fc_file = str(artifacts.get("pedotransfer_fc_xgb", PEDOTRANSFER_FC_XGB_FILENAME))
        wp_file = str(artifacts.get("pedotransfer_wp_xgb", PEDOTRANSFER_WP_XGB_FILENAME))
        sqi_file = str(artifacts.get("sqi_field_xgb", SQI_FIELD_XGB_FILENAME))

        return cls(
            model_version=model_version,
            sensor_guard_classes=sg_classes,
            sensor_guard_feature_cols=sg_features,
            sensor_guard_train_medians=sg_medians,
            sensor_guard_booster=_load_ubj_booster(artifact_path / sg_file),
            pedotransfer_feature_cols=pt_features,
            pedotransfer_fc_train_medians=pt_fc_medians,
            pedotransfer_wp_train_medians=pt_wp_medians,
            pedotransfer_fc_booster=_load_ubj_booster(artifact_path / fc_file),
            pedotransfer_wp_booster=_load_ubj_booster(artifact_path / wp_file),
            sqi_field_feature_cols=sqi_field_features,
            sqi_field_train_medians=sqi_field_medians,
            sqi_field_booster=_load_ubj_booster(artifact_path / sqi_file),
            sqi_model=sqi_model,
            pedotransfer_by_texture=pedotransfer_by_texture,
            sqi_tier_cutoffs=sqi_tier_cutoffs,
            metadata=meta,
        )

    def predict_sensor_guard_proba(self, X_df: pd.DataFrame) -> pd.DataFrame:
        n_classes = len(self.sensor_guard_classes)
        if len(X_df) == 0:
            return pd.DataFrame(
                {c: pd.Series(dtype=np.float32) for c in self.sensor_guard_classes},
                index=X_df.index,
            )

        X_arr = _prepare_matrix(
            X_df,
            self.sensor_guard_feature_cols,
            self.sensor_guard_train_medians,
        )
        raw_pred = np.asarray(
            self.sensor_guard_booster.inplace_predict(X_arr),
            dtype=np.float32,
        )
        if raw_pred.ndim == 1:
            raw_pred = raw_pred.reshape(len(X_df), n_classes)

        probs = np.where(np.isfinite(raw_pred), raw_pred, np.float32(0.0))
        probs = np.clip(probs, np.float32(0.0), None)
        row_sums = probs.sum(axis=1, keepdims=True)
        uniform = np.full_like(probs, np.float32(1.0 / n_classes))
        probs = np.where(row_sums > np.float32(1e-12), probs / np.where(row_sums > 0, row_sums, 1.0), uniform)
        probs = probs.astype(np.float32, copy=False)

        return pd.DataFrame(
            probs,
            columns=list(self.sensor_guard_classes),
            index=X_df.index,
            dtype=np.float32,
        )

    def predict_sensor_guard(self, window_df: pd.DataFrame) -> dict[str, Any]:
        if window_df is None or len(window_df) == 0:
            raise ValueError("window_df must contain at least 1 row")

        has_all_batch_features = all(
            col in window_df.columns for col in self.sensor_guard_feature_cols
        )
        if has_all_batch_features and len(window_df) == 1:
            feat_df = window_df[self.sensor_guard_feature_cols].iloc[[0]].copy()
            feat_row = {
                col: float(
                    pd.to_numeric(feat_df[col].iloc[0], errors="coerce")
                )
                for col in self.sensor_guard_feature_cols
            }
            for col, val in list(feat_row.items()):
                if not math.isfinite(val):
                    feat_row[col] = float(
                        self.sensor_guard_train_medians.get(col, 0.0)
                    )
        else:
            feat_row = extract_window_features(window_df)
            feat_df = pd.DataFrame([feat_row])

        proba_df = self.predict_sensor_guard_proba(feat_df)
        prob_series = proba_df.iloc[0]
        probabilities = {
            cls: float(prob_series[cls]) for cls in self.sensor_guard_classes
        }
        best_idx = int(
            np.argmax([probabilities[cls] for cls in self.sensor_guard_classes])
        )
        status = str(self.sensor_guard_classes[best_idx])
        confidence = float(probabilities[status])
        window_size = max(1, int(round(float(feat_row.get("window_size", len(window_df))))))

        return {
            "status": status,
            "is_valid_soil": bool(status == "VALID_SOIL"),
            "confidence": confidence,
            "probabilities": probabilities,
            "batch_medians": {
                "moisture_med": float(feat_row["moisture_med"]),
                "temp_med": float(feat_row["temp_med"]),
                "ec_med": float(feat_row["ec_med"]),
                "ph_med": float(feat_row["ph_med"]),
            },
            "window_size": window_size,
            "is_single_sample_fallback": bool(window_size == 1),
        }

    def predict_soil_quality(
        self,
        soil_features: dict[str, float] | pd.DataFrame,
    ) -> dict[str, Any]:
        if isinstance(soil_features, pd.DataFrame):
            if len(soil_features) != 1:
                raise ValueError(
                    f"soil_features DataFrame must contain exactly 1 row, got {len(soil_features)}"
                )
            raw_dict = soil_features.iloc[0].to_dict()
        elif isinstance(soil_features, dict):
            raw_dict = dict(soil_features)
        else:
            raise TypeError(
                f"soil_features must be a dict or 1-row DataFrame, got {type(soil_features).__name__}"
            )

        row: dict[str, float] = {}
        for k, v in raw_dict.items():
            fval = _to_finite_float(v)
            val_num = fval if fval is not None else float("nan")
            key_str = str(k)
            row[key_str] = val_num
            canonical = _SOILGRIDS_ALIAS_MAP.get(key_str)
            if canonical is not None and (canonical not in row or not math.isfinite(row[canonical])):
                row[canonical] = val_num

        usda_texture = classify_usda_texture(
            row.get("clay_pct", float("nan")),
            row.get("sand_pct", float("nan")),
            row.get("silt_pct", float("nan")),
        )

        row_df = pd.DataFrame([row])

        fc_in = _to_finite_float(row.get("fc_vol_pct"))
        if fc_in is not None:
            fc_raw = fc_in
            fc_source = "provided"
        else:
            X_fc = _prepare_matrix(
                row_df,
                self.pedotransfer_feature_cols,
                self.pedotransfer_fc_train_medians,
            )
            fc_raw = float(
                np.asarray(self.pedotransfer_fc_booster.inplace_predict(X_fc)).ravel()[0]
            )
            fc_source = "pedotransfer_xgb"

        wp_in = _to_finite_float(row.get("wp_vol_pct"))
        if wp_in is not None:
            wp_raw = wp_in
            wp_source = "provided"
        else:
            X_wp = _prepare_matrix(
                row_df,
                self.pedotransfer_feature_cols,
                self.pedotransfer_wp_train_medians,
            )
            wp_raw = float(
                np.asarray(self.pedotransfer_wp_booster.inplace_predict(X_wp)).ravel()[0]
            )
            wp_source = "pedotransfer_xgb"

        wp_val = float(np.clip(wp_raw if math.isfinite(wp_raw) else 15.0, 1.0, 74.0))
        fc_val = float(np.clip(fc_raw if math.isfinite(fc_raw) else 30.0, 1.0, 75.0))
        if fc_val < wp_val + 1.0:
            if wp_val + 1.0 <= 75.0:
                fc_val = wp_val + 1.0
            else:
                fc_val = 75.0
                wp_val = 74.0
        awc_val = float(fc_val - wp_val)
        madp_val = float(wp_val + 0.5 * awc_val)

        row_for_sqi = dict(row)
        row_for_sqi["fc_vol_pct"] = fc_val
        row_for_sqi["wp_vol_pct"] = wp_val
        sqi_score = float(
            np.clip(
                transform_data_driven_sqi(pd.DataFrame([row_for_sqi]), self.sqi_model)[0],
                0.0,
                100.0,
            )
        )

        X_field = _prepare_matrix(
            row_df,
            self.sqi_field_feature_cols,
            self.sqi_field_train_medians,
        )
        sqi_field_raw = float(
            np.asarray(self.sqi_field_booster.inplace_predict(X_field)).ravel()[0]
        )
        sqi_field_pred = float(
            np.clip(sqi_field_raw if math.isfinite(sqi_field_raw) else sqi_score, 0.0, 100.0)
        )

        low_hi, mod_hi = self.sqi_tier_cutoffs
        if sqi_score < low_hi:
            sqi_tier = "LOW"
        elif sqi_score < mod_hi:
            sqi_tier = "MODERATE"
        else:
            sqi_tier = "HIGH"

        moisture_pct = _to_finite_float(row.get("moisture_pct"))
        if moisture_pct is None:
            moisture_status: str | None = None
        elif moisture_pct < wp_val:
            moisture_status = "DROUGHT_STRESS"
        elif moisture_pct < madp_val:
            moisture_status = "WATER_DEFICIT"
        elif moisture_pct <= fc_val:
            moisture_status = "OPTIMAL"
        else:
            moisture_status = "EXCESS_WET"

        return {
            "usda_texture": usda_texture,
            "fc_vol_pct": round(fc_val, 4),
            "wp_vol_pct": round(wp_val, 4),
            "awc_vol_pct": round(awc_val, 4),
            "madp_vol_pct": round(madp_val, 4),
            "fc_source": fc_source,
            "wp_source": wp_source,
            "texture_pedotransfer_ref": self.pedotransfer_by_texture.get(usda_texture),
            "sqi_score": round(sqi_score, 4),
            "sqi_field_pred": round(sqi_field_pred, 4),
            "sqi_tier": sqi_tier,
            "moisture_status": moisture_status,
            "model_version": self.model_version,
        }

    def analyze_batch(
        self,
        raw_window_df: pd.DataFrame,
        soilgrids_context: dict[str, float] | None = None,
    ) -> dict[str, Any]:
        guard = self.predict_sensor_guard(raw_window_df)
        if not guard["is_valid_soil"]:
            return {
                **guard,
                "soil_quality": None,
                "ph_override_for_crop_sdm": None,
            }

        merged: dict[str, float] = (
            dict(soilgrids_context) if soilgrids_context is not None else {}
        )
        ph_med = float(guard["batch_medians"]["ph_med"])
        ec_med = float(guard["batch_medians"]["ec_med"])
        moisture_med = float(guard["batch_medians"]["moisture_med"])

        merged["ph_h2o"] = ph_med
        merged["ec_dsm"] = ec_med / 1000.0
        merged["moisture_pct"] = moisture_med

        soil_quality = self.predict_soil_quality(merged)
        return {
            **guard,
            "soil_quality": soil_quality,
            "ph_override_for_crop_sdm": ph_med,
        }
