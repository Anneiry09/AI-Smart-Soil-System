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
    ) -> None:
        self.backend = backend
        self.feature_cols = list(feature_cols)
        self.train_medians = {k: float(v) for k, v in train_medians.items()}
        self.crops = list(crops)
        self.crop_ids = [str(c["crop_id"]) for c in self.crops]
        self.crop_meta = {str(c["crop_id"]): c for c in self.crops}
        self.thresholds = {str(k): float(v) for k, v in thresholds.items()}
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
        model_version = str(meta.get("model_version", "crop-sdm-v1.1"))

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
                    "recommended": bool(prob >= threshold),
                }
            )
        return results
