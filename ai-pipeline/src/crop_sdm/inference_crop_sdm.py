from __future__ import annotations

import json
import zipfile
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
import xgboost as xgb

XGB_BUNDLE_FILENAME = "model_crop_sdm_xgb_bundle.zip"
MLP_BACKUP_FILENAME = "model_crop_sdm_mlp.joblib"
METADATA_FILENAME = "metadata_crop_sdm.json"

RISK_TIER_BETA: dict[str, float] = {
    "perennial_high_capex": 0.8,
    "staple_mid_cycle": 1.0,
    "short_cycle_veg": 1.2,
}

DEFAULT_GROUP_SUITABILITY_THRESHOLDS: dict[str, float] = {
    "perennial_high_capex": 0.68,
    "staple_mid_cycle": 0.65,
    "short_cycle_veg": 0.60,
}

CROP_RISK_TIER_MAP: dict[str, str] = {
    # perennial_high_capex (13 crops, beta=0.8, precision-weighted)
    "coffee_arabica": "perennial_high_capex",
    "coffee_robusta": "perennial_high_capex",
    "durian": "perennial_high_capex",
    "avocado": "perennial_high_capex",
    "rubber": "perennial_high_capex",
    "cashew": "perennial_high_capex",
    "coconut": "perennial_high_capex",
    "tea": "perennial_high_capex",
    "pepper": "perennial_high_capex",
    "mango": "perennial_high_capex",
    "cinnamon": "perennial_high_capex",
    "orange": "perennial_high_capex",
    "grapefruitetc": "perennial_high_capex",
    # staple_mid_cycle (8 crops, beta=1.0, balanced F1)
    "rice": "staple_mid_cycle",
    "maize": "staple_mid_cycle",
    "cassava": "staple_mid_cycle",
    "sugarcane": "staple_mid_cycle",
    "groundnut": "staple_mid_cycle",
    "banana": "staple_mid_cycle",
    "pineapple": "staple_mid_cycle",
    "dragon_fruit": "staple_mid_cycle",
    # short_cycle_veg (8 crops, beta=1.2, recall-weighted)
    "sweetpotato": "short_cycle_veg",
    "onion": "short_cycle_veg",
    "watermelon": "short_cycle_veg",
    "pimento": "short_cycle_veg",
    "cabbage": "short_cycle_veg",
    "potato": "short_cycle_veg",
    "cauliflower": "short_cycle_veg",
    "cucumberetc": "short_cycle_veg",
}


def get_crop_risk_tier(crop_id: str) -> str:
    """Return deterministic 3-tier agricultural risk class (defaults to staple_mid_cycle)."""
    return CROP_RISK_TIER_MAP.get(str(crop_id), "staple_mid_cycle")


class CropSDMModel:
    """Lightweight inference wrapper for multi-label ecological Crop SDM models."""

    def __init__(
        self,
        *,
        backend: str,
        feature_cols: list[str],
        train_medians: dict[str, float],
        crops: list[dict[str, Any]],
        thresholds: dict[str, float],
        model_version: str,
        models: dict[str, Any],
        scaler: Any | None = None,
        group_suitability_thresholds: dict[str, float] | None = None,
    ) -> None:
        self.backend = backend
        self.feature_cols = list(feature_cols)
        self.train_medians = {k: float(v) for k, v in train_medians.items()}
        self.crops = list(crops)
        self.crop_ids = [str(c["crop_id"]) for c in self.crops]
        self.crop_meta = {str(c["crop_id"]): c for c in self.crops}
        self.thresholds = {str(k): float(v) for k, v in thresholds.items()}
        merged_group_thr = dict(DEFAULT_GROUP_SUITABILITY_THRESHOLDS)
        if group_suitability_thresholds:
            for k, v in group_suitability_thresholds.items():
                merged_group_thr[str(k)] = float(v)
        self.group_suitability_thresholds = merged_group_thr
        self.model_version = str(model_version)
        self.models = models
        self.scaler = scaler

    @classmethod
    def from_dir(
        cls,
        artifact_dir: Path | str,
        backend: str = "xgboost",
    ) -> CropSDMModel:
        artifact_dir = Path(artifact_dir)
        meta_path = artifact_dir / METADATA_FILENAME
        if not meta_path.is_file():
            raise FileNotFoundError(f"Missing metadata file: {meta_path}")

        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        feature_cols = list(meta["feature_cols"])
        train_medians = {str(k): float(v) for k, v in meta["train_medians"].items()}
        crops = list(meta["crops"])
        model_version = str(meta.get("model_version", "crop-sdm-v1.2"))
        raw_group_thr = meta.get("group_suitability_thresholds")
        group_suitability_thresholds = (
            {str(k): float(v) for k, v in raw_group_thr.items()}
            if isinstance(raw_group_thr, dict) and raw_group_thr
            else None
        )

        if backend == "xgboost":
            zip_path = artifact_dir / XGB_BUNDLE_FILENAME
            if not zip_path.is_file():
                raise FileNotFoundError(f"Missing XGBoost bundle: {zip_path}")

            boosters: dict[str, xgb.Booster | None] = {}
            with zipfile.ZipFile(zip_path, "r") as zf:
                available = set(zf.namelist())
                for entry in crops:
                    cid = str(entry["crop_id"])
                    member = f"{cid}.ubj"
                    if member in available:
                        raw = zf.read(member)
                        booster = xgb.Booster()
                        booster.load_model(bytearray(raw))
                        booster.set_param({"nthread": 1})
                        boosters[cid] = booster
                    else:
                        boosters[cid] = None

            thresholds = {
                str(k): float(v) for k, v in meta.get("thresholds", {}).items()
            }
            return cls(
                backend="xgboost",
                feature_cols=feature_cols,
                train_medians=train_medians,
                crops=crops,
                thresholds=thresholds,
                model_version=model_version,
                models=boosters,
                scaler=None,
                group_suitability_thresholds=group_suitability_thresholds,
            )

        if backend == "mlp":
            mlp_path = artifact_dir / MLP_BACKUP_FILENAME
            if not mlp_path.is_file():
                raise FileNotFoundError(f"Missing MLP backup artifact: {mlp_path}")

            payload = joblib.load(mlp_path)
            thresholds_src = meta.get("mlp_thresholds") or meta.get("thresholds", {})
            thresholds = {str(k): float(v) for k, v in thresholds_src.items()}
            return cls(
                backend="mlp",
                feature_cols=feature_cols,
                train_medians=train_medians,
                crops=crops,
                thresholds=thresholds,
                model_version=model_version,
                models=dict(payload["models"]),
                scaler=payload["scaler"],
                group_suitability_thresholds=group_suitability_thresholds,
            )

        raise ValueError(
            f"Unsupported backend {backend!r}; expected 'xgboost' or 'mlp'"
        )

    def _prepare_matrix(self, X_df: pd.DataFrame) -> np.ndarray:
        n_rows = len(X_df)
        arr = np.empty((n_rows, len(self.feature_cols)), dtype=np.float32)
        for j, col in enumerate(self.feature_cols):
            med = float(self.train_medians.get(col, 0.0))
            if not np.isfinite(med):
                med = 0.0
            if col in X_df.columns:
                vals = pd.to_numeric(X_df[col], errors="coerce").to_numpy(
                    dtype=np.float32, copy=True
                )
                bad = ~np.isfinite(vals)
                if np.any(bad):
                    vals[bad] = np.float32(med)
                arr[:, j] = vals
            else:
                arr[:, j] = np.float32(med)
        return arr

    def predict_proba(self, X_df: pd.DataFrame) -> pd.DataFrame:
        if len(X_df) == 0:
            return pd.DataFrame(
                {cid: pd.Series(dtype=np.float32) for cid in self.crop_ids},
                index=X_df.index,
            )

        X_arr = self._prepare_matrix(X_df)
        out: dict[str, np.ndarray] = {}

        if self.backend == "xgboost":
            for cid in self.crop_ids:
                booster = self.models.get(cid)
                if booster is None:
                    fallback = float(self.crop_meta[cid].get("fallback_prob", 0.0))
                    probs = np.full(len(X_df), fallback, dtype=np.float32)
                else:
                    raw_pred = np.asarray(
                        booster.inplace_predict(X_arr), dtype=np.float32
                    ).ravel()
                    probs = np.clip(
                        np.where(np.isfinite(raw_pred), raw_pred, 0.0), 0.0, 1.0
                    ).astype(np.float32, copy=False)
                out[cid] = probs
        else:
            X_scaled = (
                self.scaler.transform(X_arr) if self.scaler is not None else X_arr
            )
            for cid in self.crop_ids:
                clf = self.models.get(cid)
                if clf is None:
                    fallback = float(self.crop_meta[cid].get("fallback_prob", 0.0))
                    probs = np.full(len(X_df), fallback, dtype=np.float32)
                else:
                    p = clf.predict_proba(X_scaled)
                    if p.shape[1] == 2:
                        raw_pred = p[:, 1].astype(np.float32, copy=False)
                    else:
                        cls_val = int(clf.classes_[0])
                        raw_pred = np.full(
                            len(X_df), 1.0 if cls_val == 1 else 0.0, dtype=np.float32
                        )
                    probs = np.clip(
                        np.where(np.isfinite(raw_pred), raw_pred, 0.0), 0.0, 1.0
                    ).astype(np.float32, copy=False)
                out[cid] = probs

        return pd.DataFrame(out, index=X_df.index)

    def recommend(
        self,
        env_features: dict[str, float],
        top_k: int = 5,
        ph_override: float | None = None,
        rank_by: str = "suitability",
    ) -> list[dict[str, Any]]:
        if rank_by not in {"suitability", "probability"}:
            raise ValueError(
                f"Unsupported rank_by {rank_by!r}; expected 'suitability' or 'probability'"
            )

        row = dict(env_features)
        if ph_override is not None:
            row["soil_ph"] = float(ph_override)

        proba_df = self.predict_proba(pd.DataFrame([row]))
        prob_row = proba_df.iloc[0]

        scored: list[tuple[str, float, float, float, float]] = []
        for cid in self.crop_ids:
            meta = self.crop_meta[cid]
            prob = float(prob_row[cid])
            prior = float(meta.get("train_prior", meta.get("fallback_prob", 0.0)))
            denom = prob + prior
            suitability = (prob / denom) if denom > 0.0 else 0.0
            lift = prob / max(prior, 1e-4)
            scored.append((cid, prob, suitability, lift, prior))

        if rank_by == "suitability":
            scored.sort(key=lambda t: (-t[2], -t[1], t[0]))
        else:
            scored.sort(key=lambda t: (-t[1], t[0]))

        limit = max(0, min(int(top_k), len(scored)))
        results: list[dict[str, Any]] = []
        for rank_idx, (cid, prob, suitability, lift, prior) in enumerate(
            scored[:limit], start=1
        ):
            meta = self.crop_meta[cid]
            threshold = float(self.thresholds.get(cid, 0.5))
            risk_tier = get_crop_risk_tier(cid)
            suitability_threshold = float(
                self.group_suitability_thresholds.get(
                    risk_tier,
                    DEFAULT_GROUP_SUITABILITY_THRESHOLDS["staple_mid_cycle"],
                )
            )
            if suitability >= min(0.95, suitability_threshold + 0.10):
                recommendation_tier = "HIGH_SUITABILITY"
            elif suitability >= suitability_threshold:
                recommendation_tier = "MODERATE_SUITABILITY"
            else:
                recommendation_tier = "LOW_SUITABILITY"
            recommended = (
                bool(suitability >= suitability_threshold)
                if rank_by == "suitability"
                else bool(prob >= threshold)
            )
            label_source = str(
                meta.get("label_source") or meta.get("label_strategy", "unknown")
            )
            results.append(
                {
                    "rank": rank_idx,
                    "crop_id": cid,
                    "name_vi": str(meta.get("name_vi", cid)),
                    "group": str(meta.get("group", "unknown")),
                    "label_source": label_source,
                    "probability": round(prob, 6),
                    "suitability_score": round(suitability, 6),
                    "ecological_lift": round(lift, 4),
                    "prior": round(prior, 6),
                    "threshold": round(threshold, 4),
                    "recommended": recommended,
                    "risk_tier": risk_tier,
                    "suitability_threshold": round(suitability_threshold, 4),
                    "recommendation_tier": recommendation_tier,
                }
            )
        return results
