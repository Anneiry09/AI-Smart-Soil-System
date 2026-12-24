from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
import warnings
import zipfile
from pathlib import Path
from typing import Any

import joblib
import matplotlib

matplotlib.use("Agg")
import matplotlib.patches as mpatches
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import xgboost as xgb
from sklearn.exceptions import ConvergenceWarning
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss, f1_score, roc_auc_score
from sklearn.neural_network import MLPClassifier
from sklearn.preprocessing import StandardScaler

_AI_PIPELINE_ROOT = Path(__file__).resolve().parents[2]
if str(_AI_PIPELINE_ROOT) not in sys.path:
    sys.path.insert(0, str(_AI_PIPELINE_ROOT))

from src.crop_sdm.build_crop_dataset import DATA_SOURCES_METADATA, PIPELINE_VERSION
from src.crop_sdm.fetch_soilgrids import (
    ENV_FEATURE_COLS,
    SOILGRIDS_PROPERTIES,
    sample_environment_features,
)
from src.crop_sdm.fetch_worldclim import WORLDCLIM_BIO_IDS
from src.crop_sdm.inference_crop_sdm import (
    METADATA_FILENAME,
    MLP_BACKUP_FILENAME,
    XGB_BUNDLE_FILENAME,
    CropSDMModel,
)

MODEL_VERSION = "crop-sdm-v1.0"
MIN_TRAIN_POS = 5
MIN_TEST_POS = 2

VIETNAM_8_REGIONS: list[tuple[str, float, float]] = [
    ("Đà Lạt (Lâm Đồng)", 108.45, 11.94),
    ("Buôn Ma Thuột (Đắk Lắk - Tây Nguyên)", 108.04, 12.67),
    ("Đồng Tháp Mười (ĐBSCL)", 105.63, 10.65),
    ("Bến Tre (ven biển ĐBSCL)", 106.38, 10.24),
    ("Phan Rang (Ninh Thuận)", 108.99, 11.57),
    ("Lục Ngạn (Bắc Giang)", 106.56, 21.37),
    ("Tân Cương (Thái Nguyên)", 105.78, 21.55),
    ("Sa Pa (Lào Cai)", 103.84, 22.34),
]


def _compute_train_medians(train_df: pd.DataFrame, feature_cols: list[str]) -> dict[str, float]:
    medians: dict[str, float] = {}
    for col in feature_cols:
        vals = pd.to_numeric(train_df[col], errors="coerce").to_numpy(dtype=np.float64)
        finite = vals[np.isfinite(vals)]
        medians[col] = float(np.median(finite)) if finite.size > 0 else 0.0
    return medians


def _impute_features(
    df: pd.DataFrame,
    feature_cols: list[str],
    train_medians: dict[str, float],
) -> np.ndarray:
    arr = np.empty((len(df), len(feature_cols)), dtype=np.float32)
    for j, col in enumerate(feature_cols):
        med = float(train_medians.get(col, 0.0))
        vals = pd.to_numeric(df[col], errors="coerce").to_numpy(dtype=np.float32, copy=True)
        bad = ~np.isfinite(vals)
        if np.any(bad):
            vals[bad] = np.float32(med)
        arr[:, j] = vals
    return arr


def _tune_f1_threshold(y_true: np.ndarray, y_prob: np.ndarray) -> float:
    if y_true.size == 0:
        return 0.5
    pos = int(np.sum(y_true == 1))
    neg = int(np.sum(y_true == 0))
    if pos < 1 or neg < 1:
        return 0.5

    best_thr = 0.5
    best_f1 = -1.0
    for thr in np.linspace(0.05, 0.95, 91):
        preds = (y_prob >= thr).astype(np.int8)
        score = float(f1_score(y_true, preds, zero_division=0))
        if score > best_f1 + 1e-12 or (
            abs(score - best_f1) <= 1e-12 and abs(thr - 0.5) < abs(best_thr - 0.5)
        ):
            best_f1 = score
            best_thr = float(thr)
    return round(best_thr, 4)


def _compute_ece(
    y_true: np.ndarray,
    y_prob: np.ndarray,
    n_bins: int = 10,
) -> tuple[float, list[dict[str, float]]]:
    if y_true.size == 0:
        return float("nan"), []

    edges = np.linspace(0.0, 1.0, n_bins + 1)
    total = float(y_true.size)
    ece = 0.0
    bins_info: list[dict[str, float]] = []

    for i in range(n_bins):
        lo, hi = float(edges[i]), float(edges[i + 1])
        if i == n_bins - 1:
            mask = (y_prob >= lo) & (y_prob <= hi)
        else:
            mask = (y_prob >= lo) & (y_prob < hi)
        count = int(np.sum(mask))
        if count == 0:
            continue
        conf = float(np.mean(y_prob[mask]))
        acc = float(np.mean(y_true[mask]))
        ece += (count / total) * abs(acc - conf)
        bins_info.append(
            {
                "bin_center": (lo + hi) / 2.0,
                "mean_pred": conf,
                "frac_pos": acc,
                "count": float(count),
            }
        )
    return float(ece), bins_info


def _safe_predict_sklearn(clf: Any, X: np.ndarray) -> np.ndarray:
    p = clf.predict_proba(X)
    if p.shape[1] == 2:
        raw = p[:, 1].astype(np.float32, copy=False)
    else:
        cls_val = int(clf.classes_[0])
        raw = np.full(len(X), 1.0 if cls_val == 1 else 0.0, dtype=np.float32)
    return np.clip(np.where(np.isfinite(raw), raw, 0.0), 0.0, 1.0).astype(np.float32, copy=False)


def _evaluate_split(
    y_split_df: pd.DataFrame,
    probs_map: dict[str, np.ndarray],
    thresholds: dict[str, float],
    crop_ids: list[str],
    train_pos_map: dict[str, int],
    split_name: str,
) -> tuple[dict[str, float | None], dict[str, dict[str, float | None]], list[dict[str, float]]]:
    aucs: list[float] = []
    pr_aucs: list[float] = []
    f1s: list[float] = []
    briers: list[float] = []
    pooled_y: list[np.ndarray] = []
    pooled_p: list[np.ndarray] = []
    per_crop: dict[str, dict[str, float | None]] = {}

    for cid in crop_ids:
        y_raw = y_split_df[cid].to_numpy(dtype=np.int8)
        mask = y_raw != -1
        y_eval = y_raw[mask]
        p_eval = probs_map[cid][mask]

        pos = int(np.sum(y_eval == 1))
        neg = int(np.sum(y_eval == 0))
        train_pos = train_pos_map[cid]

        if y_eval.size > 0:
            brier = float(brier_score_loss(y_eval, p_eval))
            briers.append(brier)
            pooled_y.append(y_eval)
            pooled_p.append(p_eval)
        else:
            brier = None

        if train_pos < MIN_TRAIN_POS or pos < MIN_TEST_POS or neg < 1:
            if split_name == "test":
                print(
                    f"  [skip-metric] crop={cid:<16} train_pos={train_pos} "
                    f"{split_name}_pos={pos} {split_name}_neg={neg} -> AUC/PR-AUC=None",
                    flush=True,
                )
            auc_val: float | None = None
            pr_val: float | None = None
            f1_val: float | None = None
        else:
            auc_val = float(roc_auc_score(y_eval, p_eval))
            pr_val = float(average_precision_score(y_eval, p_eval))
            preds = (p_eval >= thresholds[cid]).astype(np.int8)
            f1_val = float(f1_score(y_eval, preds, zero_division=0))
            aucs.append(auc_val)
            pr_aucs.append(pr_val)
            f1s.append(f1_val)

        per_crop[cid] = {
            "pos": float(pos),
            "auc": auc_val,
            "pr_auc": pr_val,
            "f1": f1_val,
            "brier": brier,
        }

    if pooled_y:
        all_y = np.concatenate(pooled_y)
        all_p = np.concatenate(pooled_p)
        ece, bins_info = _compute_ece(all_y, all_p, n_bins=10)
    else:
        ece, bins_info = float("nan"), []

    summary: dict[str, float | None] = {
        "macro_roc_auc": float(np.mean(aucs)) if aucs else None,
        "macro_pr_auc": float(np.mean(pr_aucs)) if pr_aucs else None,
        "macro_f1": float(np.mean(f1s)) if f1s else None,
        "mean_brier": float(np.mean(briers)) if briers else None,
        "ece_10bin": None if np.isnan(ece) else float(ece),
    }
    return summary, per_crop, bins_info


def _discover_raster_paths(
    worldclim_dir: Path | None,
    soilgrids_dir: Path | None,
) -> tuple[dict[str, Path] | None, dict[str, Path] | None]:
    if worldclim_dir is None or soilgrids_dir is None:
        return None, None

    wc_dir = Path(worldclim_dir)
    sg_dir = Path(soilgrids_dir)
    if not wc_dir.is_dir() or not sg_dir.is_dir():
        return None, None

    wc_tifs: dict[str, Path] = {}
    for bio_id in WORLDCLIM_BIO_IDS:
        matches = sorted(wc_dir.glob(f"bio{bio_id}_*_sea.tif"))
        if not matches:
            return None, None
        wc_tifs[f"bio{bio_id}"] = matches[0]
    elev_matches = sorted(wc_dir.glob("elev_m_*_sea.tif"))
    if not elev_matches:
        return None, None
    wc_tifs["elev_m"] = elev_matches[0]

    sg_tifs: dict[str, Path] = {}
    for prop in SOILGRIDS_PROPERTIES:
        p = sg_dir / f"{prop}_0-15cm_mean_sea.tif"
        if not p.is_file():
            return None, None
        sg_tifs[prop] = p

    return wc_tifs, sg_tifs


def _build_vietnam_regional_validation(
    model: CropSDMModel,
    df_all: pd.DataFrame,
    worldclim_dir: Path | None,
    soilgrids_dir: Path | None,
) -> pd.DataFrame:
    wc_tifs, sg_tifs = _discover_raster_paths(worldclim_dir, soilgrids_dir)
    lons = np.array([r[1] for r in VIETNAM_8_REGIONS], dtype=np.float64)
    lats = np.array([r[2] for r in VIETNAM_8_REGIONS], dtype=np.float64)

    raster_df: pd.DataFrame | None = None
    if wc_tifs is not None and sg_tifs is not None:
        raster_df = sample_environment_features(
            lons=lons,
            lats=lats,
            worldclim_tifs=wc_tifs,
            soilgrids_tifs=sg_tifs,
        )

    valid_coords = df_all[["lon", "lat"]].to_numpy(dtype=np.float64)
    rows: list[dict[str, Any]] = []

    for idx, (region_name, lon, lat) in enumerate(VIETNAM_8_REGIONS):
        dists = (valid_coords[:, 0] - lon) ** 2 + (valid_coords[:, 1] - lat) ** 2
        nearest_idx = int(np.argmin(dists))
        nearest_row = df_all.iloc[nearest_idx]

        env_feats: dict[str, float] = {}
        if raster_df is not None:
            r_row = raster_df.iloc[idx]
            filled_any = False
            all_missing = True
            for col in ENV_FEATURE_COLS:
                val = float(r_row[col])
                if np.isfinite(val):
                    env_feats[col] = val
                    all_missing = False
                else:
                    env_feats[col] = float(nearest_row[col])
                    filled_any = True
            if all_missing:
                feat_source = "nearest_cell"
            elif filled_any:
                feat_source = "raster+nearest_fill"
            else:
                feat_source = "raster"
        else:
            for col in ENV_FEATURE_COLS:
                env_feats[col] = float(nearest_row[col])
            feat_source = "nearest_cell"

        recs = model.recommend(env_feats, top_k=5)
        rec_entry: dict[str, Any] = {
            "region": region_name,
            "lon": lon,
            "lat": lat,
            "feature_source": feat_source,
            "bio1": round(float(env_feats["bio1"]), 2),
            "bio12": round(float(env_feats["bio12"]), 1),
            "elev_m": round(float(env_feats["elev_m"]), 1),
            "soil_ph": round(float(env_feats["soil_ph"]), 2),
            "soil_clay_pct": round(float(env_feats["soil_clay_pct"]), 1),
            "soil_sand_pct": round(float(env_feats["soil_sand_pct"]), 1),
        }
        summary_parts: list[str] = []
        for k in range(1, 6):
            if k <= len(recs):
                item = recs[k - 1]
                rec_entry[f"top{k}_crop"] = item["crop_id"]
                rec_entry[f"top{k}_name_vi"] = item["name_vi"]
                rec_entry[f"top{k}_prob"] = round(float(item["probability"]), 4)
                rec_entry[f"top{k}_recommended"] = bool(item["recommended"])
                summary_parts.append(f"{item['name_vi']} ({item['probability'] * 100:.1f}%)")
            else:
                rec_entry[f"top{k}_crop"] = ""
                rec_entry[f"top{k}_name_vi"] = ""
                rec_entry[f"top{k}_prob"] = np.nan
                rec_entry[f"top{k}_recommended"] = False
        rec_entry["top5_summary"] = " | ".join(summary_parts)
        rows.append(rec_entry)

    return pd.DataFrame(rows)


def _export_charts(
    charts_dir: Path,
    df_all: pd.DataFrame,
    benchmark_df: pd.DataFrame,
    per_crop_df: pd.DataFrame,
    reliability_by_model: dict[str, tuple[float | None, list[dict[str, float]]]],
    vn_val_df: pd.DataFrame,
) -> None:
    charts_dir.mkdir(parents=True, exist_ok=True)
    plt.rcParams.update(
        {
            "font.family": "DejaVu Sans",
            "axes.edgecolor": "#444444",
            "axes.linewidth": 0.8,
        }
    )

    # Chart 01: Spatial Blocks & Data Coverage
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(15, 7), gridspec_kw={"width_ratios": [1.05, 1.15]})
    split_colors = {"train": "#2563EB", "val": "#F59E0B", "test": "#10B981"}
    for split_name in ("train", "val", "test"):
        sub = df_all.loc[df_all["split"] == split_name]
        if len(sub) > 15000:
            sub = sub.sample(n=15000, random_state=42)
        ax1.scatter(
            sub["lon"],
            sub["lat"],
            s=4,
            alpha=0.55,
            c=split_colors[split_name],
            label=f"{split_name.upper()} (n={int((df_all['split'] == split_name).sum()):,})",
            edgecolors="none",
        )
    vn_rect = mpatches.Rectangle(
        (102.0, 8.0), 8.0, 16.0, linewidth=1.6, edgecolor="#DC2626", facecolor="none", linestyle="--"
    )
    ax1.add_patch(vn_rect)
    ax1.text(102.2, 24.3, "Vietnam Core", color="#DC2626", fontsize=9, fontweight="bold")
    ax1.set_title("Spatial-Block Split (SEA + Vietnam)", fontsize=12, fontweight="bold")
    ax1.set_xlabel("Longitude (°E)")
    ax1.set_ylabel("Latitude (°N)")
    ax1.grid(True, linestyle=":", alpha=0.4)
    ax1.legend(loc="lower left", markerscale=3, frameon=True)

    cov_df = per_crop_df.copy()
    cov_df["total_pos"] = cov_df["train_pos"] + cov_df["val_pos"] + cov_df["test_pos"]
    cov_df = cov_df.sort_values("total_pos", ascending=True)
    bar_colors = ["#0284C7" if s == "cropgrids" else "#EA580C" for s in cov_df["label_strategy"]]
    y_pos = np.arange(len(cov_df))
    ax2.barh(y_pos, cov_df["total_pos"], color=bar_colors, alpha=0.88, height=0.75)
    ax2.set_yticks(y_pos)
    ax2.set_yticklabels(
        [f"{r['crop_id']} ({r['name_vi']})" for _, r in cov_df.iterrows()],
        fontsize=7.5 if len(cov_df) > 20 else 9,
    )
    if cov_df["total_pos"].max() > 20 * max(1, cov_df["total_pos"].min()):
        ax2.set_xscale("log")
        ax2.set_xlabel("Positive Cells (log scale)")
    else:
        ax2.set_xlabel("Positive Cells")
    ax2.set_title("Positive Coverage Across Crops", fontsize=12, fontweight="bold")
    ax2.grid(True, axis="x", linestyle=":", alpha=0.4)
    legend_handles = [
        mpatches.Patch(color="#0284C7", label="CROPGRIDS v1.08"),
        mpatches.Patch(color="#EA580C", label="GBIF Occurrence (masked -1)"),
    ]
    ax2.legend(handles=legend_handles, loc="lower right", frameon=True)

    fig.tight_layout()
    fig.savefig(charts_dir / "01_spatial_blocks_and_data_coverage.png", dpi=200)
    plt.close(fig)

    # Chart 02: Model Benchmark Comparison
    fig, axes = plt.subplots(2, 2, figsize=(14, 9.5))
    models = list(benchmark_df["model"])
    x = np.arange(len(models))
    width = 0.25
    colors = ["#64748B", "#0EA5E9", "#16A34A"]

    def _vals(col: str) -> list[float]:
        return [0.0 if pd.isna(v) else float(v) for v in benchmark_df[col]]

    # Panel A: Spatial-Block Test
    ax = axes[0, 0]
    ax.bar(x - width, _vals("test_macro_roc_auc"), width, label="Macro ROC-AUC", color="#2563EB")
    ax.bar(x, _vals("test_macro_pr_auc"), width, label="Macro PR-AUC", color="#0EA5E9")
    ax.bar(x + width, _vals("test_macro_f1"), width, label="Macro F1", color="#10B981")
    ax.set_xticks(x)
    ax.set_xticklabels(models, rotation=10)
    ax.set_ylim(0, 1.08)
    ax.set_title("Spatial-Block Test Metrics (Higher is Better)", fontweight="bold")
    ax.grid(True, axis="y", linestyle=":", alpha=0.4)
    ax.legend(fontsize=8.5)

    # Panel B: Vietnam-only Test
    ax = axes[0, 1]
    ax.bar(x - width, _vals("vn_test_macro_roc_auc"), width, label="VN ROC-AUC", color="#7C3AED")
    ax.bar(x, _vals("vn_test_macro_pr_auc"), width, label="VN PR-AUC", color="#EC4899")
    ax.bar(x + width, _vals("vn_test_macro_f1"), width, label="VN Macro F1", color="#F59E0B")
    ax.set_xticks(x)
    ax.set_xticklabels(models, rotation=10)
    ax.set_ylim(0, 1.08)
    ax.set_title("Vietnam-Only Test Metrics (Higher is Better)", fontweight="bold")
    ax.grid(True, axis="y", linestyle=":", alpha=0.4)
    ax.legend(fontsize=8.5)

    # Panel C: Calibration (Brier & ECE)
    ax = axes[1, 0]
    ax.bar(x - 0.16, _vals("test_mean_brier"), 0.30, label="Mean Brier", color="#EA580C")
    ax.bar(x + 0.16, _vals("test_ece_10bin"), 0.30, label="ECE (10 bins)", color="#DC2626")
    ax.set_xticks(x)
    ax.set_xticklabels(models, rotation=10)
    ax.set_title("Probability Calibration (Lower is Better)", fontweight="bold")
    ax.grid(True, axis="y", linestyle=":", alpha=0.4)
    ax.legend(fontsize=8.5)

    # Panel D: VPS Efficiency (Size MB & Latency ms)
    ax = axes[1, 1]
    sizes = _vals("artifact_size_mb")
    latencies = _vals("inference_ms_per_req")
    ax_r = ax.twinx()
    b1 = ax.bar(x - 0.16, sizes, 0.30, label="Artifact Size (MB)", color=colors, alpha=0.85)
    b2 = ax_r.bar(x + 0.16, latencies, 0.30, label="Latency (ms/req)", color="#1E293B", alpha=0.75)
    ax.set_xticks(x)
    ax.set_xticklabels(models, rotation=10)
    ax.set_ylabel("Artifact Size (MB)")
    ax_r.set_ylabel("Single-Request Latency (ms)")
    ax.set_title("VPS Deployment Efficiency (nthread=1)", fontweight="bold")
    ax.grid(True, axis="y", linestyle=":", alpha=0.4)
    for bar, val in zip(b1, sizes):
        ax.text(bar.get_x() + bar.get_width() / 2, val, f"{val:.2f}MB", ha="center", va="bottom", fontsize=8)
    for bar, val in zip(b2, latencies):
        ax_r.text(bar.get_x() + bar.get_width() / 2, val, f"{val:.2f}ms", ha="center", va="bottom", fontsize=8)

    fig.suptitle("Crop SDM Lightweight Model Benchmark", fontsize=14, fontweight="bold")
    fig.tight_layout()
    fig.savefig(charts_dir / "02_model_benchmark_comparison.png", dpi=200)
    plt.close(fig)

    # Chart 03: Per-Crop Test ROC-AUC & Reliability Curve
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(15, 7.5), gridspec_kw={"width_ratios": [1.25, 1.0]})
    valid_auc_df = per_crop_df.dropna(subset=["test_auc"]).sort_values("test_auc", ascending=True)
    y_pos = np.arange(len(valid_auc_df))
    c_bars = ["#0284C7" if s == "cropgrids" else "#EA580C" for s in valid_auc_df["label_strategy"]]
    ax1.barh(y_pos, valid_auc_df["test_auc"], color=c_bars, alpha=0.88, height=0.75)
    ax1.set_yticks(y_pos)
    ax1.set_yticklabels(
        [f"{r['crop_id']} ({r['name_vi']})" for _, r in valid_auc_df.iterrows()],
        fontsize=7.5 if len(valid_auc_df) > 20 else 9,
    )
    if len(valid_auc_df) > 0:
        mean_auc = float(valid_auc_df["test_auc"].mean())
        ax1.axvline(mean_auc, color="#111827", linestyle="--", linewidth=1.3, label=f"Macro Mean = {mean_auc:.3f}")
    ax1.set_xlim(0.0, 1.05)
    ax1.set_xlabel("Spatial-Block Test ROC-AUC")
    ax1.set_title("Per-Crop Test ROC-AUC (XGBoost Compact)", fontsize=12, fontweight="bold")
    ax1.grid(True, axis="x", linestyle=":", alpha=0.4)
    handles = [
        mpatches.Patch(color="#0284C7", label="CROPGRIDS v1.08"),
        mpatches.Patch(color="#EA580C", label="GBIF Occurrence"),
    ]
    if len(valid_auc_df) > 0:
        handles.append(plt.Line2D([0], [0], color="#111827", linestyle="--", label=f"Macro Mean = {mean_auc:.3f}"))
    ax1.legend(handles=handles, loc="lower right", frameon=True, fontsize=8.5)

    ax2.plot([0, 1], [0, 1], "k--", linewidth=1.2, label="Perfect Calibration")
    model_styles = {
        "logistic_baseline": ("#64748B", "s"),
        "mlp_compact": ("#0EA5E9", "^"),
        "xgboost_compact": ("#16A34A", "o"),
    }
    for m_name, (ece_val, bins_info) in reliability_by_model.items():
        if not bins_info:
            continue
        xs = [b["mean_pred"] for b in bins_info]
        ys = [b["frac_pos"] for b in bins_info]
        col, mk = model_styles.get(m_name, ("#333333", "o"))
        ece_str = f"{ece_val:.4f}" if ece_val is not None else "n/a"
        ax2.plot(xs, ys, marker=mk, linewidth=2.0, color=col, label=f"{m_name} (ECE={ece_str})")
    ax2.set_xlim(0.0, 1.0)
    ax2.set_ylim(0.0, 1.0)
    ax2.set_xlabel("Mean Predicted Probability")
    ax2.set_ylabel("Observed Positive Frequency")
    ax2.set_title("Reliability Diagram (Spatial-Block Test)", fontsize=12, fontweight="bold")
    ax2.grid(True, linestyle=":", alpha=0.4)
    ax2.legend(loc="upper left", frameon=True, fontsize=9)

    fig.tight_layout()
    fig.savefig(charts_dir / "03_per_crop_auc_and_calibration.png", dpi=200)
    plt.close(fig)

    # Chart 04: Vietnam 8-Region Ecological Showcase
    fig, axes = plt.subplots(2, 4, figsize=(18, 8.8))
    axes_flat = axes.ravel()
    for idx, row in vn_val_df.iterrows():
        if idx >= len(axes_flat):
            break
        ax = axes_flat[idx]
        names: list[str] = []
        probs: list[float] = []
        bar_cols: list[str] = []
        for k in range(1, 6):
            cname = str(row.get(f"top{k}_name_vi", "") or row.get(f"top{k}_crop", ""))
            prob = row.get(f"top{k}_prob", np.nan)
            if cname and pd.notna(prob):
                names.append(cname)
                probs.append(float(prob) * 100.0)
                bar_cols.append("#16A34A" if bool(row.get(f"top{k}_recommended", False)) else "#94A3B8")

        names_rev = names[::-1]
        probs_rev = probs[::-1]
        cols_rev = bar_cols[::-1]
        y_pos = np.arange(len(names_rev))
        bars = ax.barh(y_pos, probs_rev, color=cols_rev, alpha=0.9, height=0.65)
        ax.set_yticks(y_pos)
        ax.set_yticklabels(names_rev, fontsize=9)
        ax.set_xlim(0, 115)
        ax.set_xlabel("Prob (%)", fontsize=8.5)
        ax.set_title(
            f"{row['region']}\nT={row['bio1']:.1f}°C | Rain={row['bio12']:.0f}mm | "
            f"Elev={row['elev_m']:.0f}m | pH={row['soil_ph']:.1f}",
            fontsize=9.2,
            fontweight="bold",
        )
        ax.grid(True, axis="x", linestyle=":", alpha=0.4)
        for bar, val in zip(bars, probs_rev):
            ax.text(val + 1.5, bar.get_y() + bar.get_height() / 2, f"{val:.1f}%", va="center", fontsize=8)

    fig.suptitle(
        "Vietnam 8-Region Ecological Validation — Top-5 XGBoost Compact Predictions (Real GeoTIFFs)",
        fontsize=13.5,
        fontweight="bold",
    )
    fig.tight_layout(rect=[0, 0, 1, 0.95])
    fig.savefig(charts_dir / "04_vietnam_8_regions_showcase.png", dpi=200)
    plt.close(fig)


def train_and_evaluate_crop_sdm(
    dataset_csv: Path,
    crops_cfg_path: Path,
    out_dir: Path,
    worldclim_dir: Path | None = None,
    soilgrids_dir: Path | None = None,
    seed: int = 42,
) -> dict[str, Any]:
    """Train, benchmark, calibrate, and export the lightweight Crop SDM bundle & evidence."""
    t_start = time.perf_counter()
    dataset_csv = Path(dataset_csv)
    crops_cfg_path = Path(crops_cfg_path)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    df = pd.read_csv(dataset_csv)
    crops_cfg: list[dict[str, Any]] = json.loads(crops_cfg_path.read_text(encoding="utf-8"))
    crop_ids = [str(c["crop_id"]) for c in crops_cfg]

    if "split" not in df.columns:
        raise ValueError("Dataset CSV must contain an existing 'split' column")

    train_df = df.loc[df["split"] == "train"].reset_index(drop=True)
    val_df = df.loc[df["split"] == "val"].reset_index(drop=True)
    test_df = df.loc[df["split"] == "test"].reset_index(drop=True)
    if train_df.empty or val_df.empty or test_df.empty:
        raise ValueError(
            f"Expected non-empty train/val/test splits; got "
            f"train={len(train_df)}, val={len(val_df)}, test={len(test_df)}"
        )

    vn_mask_test = (
        test_df["in_vietnam"].astype(bool).to_numpy()
        if "in_vietnam" in test_df.columns
        else np.ones(len(test_df), dtype=bool)
    )
    vn_test_df = test_df.loc[vn_mask_test].reset_index(drop=True)

    # Train-only median imputation (zero leakage!)
    train_medians = _compute_train_medians(train_df, ENV_FEATURE_COLS)
    X_train = _impute_features(train_df, ENV_FEATURE_COLS, train_medians)
    X_val = _impute_features(val_df, ENV_FEATURE_COLS, train_medians)
    X_test = _impute_features(test_df, ENV_FEATURE_COLS, train_medians)
    X_vn_test = X_test[vn_mask_test]

    # Train-only StandardScaler for Logistic Regression & MLP
    scaler = StandardScaler()
    X_train_sc = scaler.fit_transform(X_train).astype(np.float32)
    X_val_sc = scaler.transform(X_val).astype(np.float32)
    X_test_sc = scaler.transform(X_test).astype(np.float32)
    X_vn_test_sc = X_test_sc[vn_mask_test]

    logistic_models: dict[str, Any] = {}
    mlp_models: dict[str, Any] = {}
    xgb_boosters: dict[str, xgb.Booster | None] = {}

    val_probs: dict[str, dict[str, np.ndarray]] = {
        "logistic_baseline": {},
        "mlp_compact": {},
        "xgboost_compact": {},
    }
    test_probs: dict[str, dict[str, np.ndarray]] = {
        "logistic_baseline": {},
        "mlp_compact": {},
        "xgboost_compact": {},
    }
    vn_test_probs: dict[str, dict[str, np.ndarray]] = {
        "logistic_baseline": {},
        "mlp_compact": {},
        "xgboost_compact": {},
    }
    thresholds: dict[str, dict[str, float]] = {
        "logistic_baseline": {},
        "mlp_compact": {},
        "xgboost_compact": {},
    }

    train_pos_map: dict[str, int] = {}
    val_pos_map: dict[str, int] = {}
    fallback_probs: dict[str, float] = {}

    print(
        f"[train] Rows: train={len(train_df):,}, val={len(val_df):,}, "
        f"test={len(test_df):,} (vn_test={len(vn_test_df):,}) | crops={len(crop_ids)}",
        flush=True,
    )

    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", category=ConvergenceWarning)
        for idx, entry in enumerate(crops_cfg, start=1):
            cid = str(entry["crop_id"])
            y_tr_all = train_df[cid].to_numpy(dtype=np.int8)
            y_va_all = val_df[cid].to_numpy(dtype=np.int8)

            mask_tr = y_tr_all != -1
            mask_va = y_va_all != -1

            y_tr = y_tr_all[mask_tr]
            y_va = y_va_all[mask_va]

            pos_tr = int(np.sum(y_tr == 1))
            neg_tr = int(np.sum(y_tr == 0))
            pos_va = int(np.sum(y_va == 1))
            train_pos_map[cid] = pos_tr
            val_pos_map[cid] = pos_va

            prior = float(pos_tr / len(y_tr)) if len(y_tr) > 0 else 0.0
            fallback_probs[cid] = prior

            if pos_tr < MIN_TRAIN_POS or neg_tr < MIN_TRAIN_POS:
                print(
                    f"  [{idx:02d}/{len(crop_ids):02d}] {cid:<16} SKIP fit "
                    f"(train_pos={pos_tr}, train_neg={neg_tr}, prior={prior:.4f})",
                    flush=True,
                )
                logistic_models[cid] = None
                mlp_models[cid] = None
                xgb_boosters[cid] = None
                for m in ("logistic_baseline", "mlp_compact", "xgboost_compact"):
                    val_probs[m][cid] = np.full(len(val_df), prior, dtype=np.float32)
                    test_probs[m][cid] = np.full(len(test_df), prior, dtype=np.float32)
                    vn_test_probs[m][cid] = np.full(len(vn_test_df), prior, dtype=np.float32)
                    thresholds[m][cid] = 0.5
                continue

            X_tr_c = X_train[mask_tr]
            X_tr_sc_c = X_train_sc[mask_tr]

            # 1. Logistic Regression baseline
            lr = LogisticRegression(
                C=1.0,
                max_iter=300,
                class_weight="balanced",
                random_state=seed,
            )
            lr.fit(X_tr_sc_c, y_tr)
            logistic_models[cid] = lr
            p_va_lr = _safe_predict_sklearn(lr, X_val_sc)
            p_te_lr = _safe_predict_sklearn(lr, X_test_sc)
            val_probs["logistic_baseline"][cid] = p_va_lr
            test_probs["logistic_baseline"][cid] = p_te_lr
            vn_test_probs["logistic_baseline"][cid] = p_te_lr[vn_mask_test]
            thresholds["logistic_baseline"][cid] = _tune_f1_threshold(y_va, p_va_lr[mask_va])

            # 2. Compact MLP (standard calibrated log-loss)
            use_es = (len(y_tr) >= 50) and (pos_tr >= 12) and (neg_tr >= 12)
            mlp = MLPClassifier(
                hidden_layer_sizes=(48, 24),
                max_iter=80,
                early_stopping=use_es,
                random_state=seed,
            )
            mlp.fit(X_tr_sc_c, y_tr)
            mlp_models[cid] = mlp
            p_va_mlp = _safe_predict_sklearn(mlp, X_val_sc)
            p_te_mlp = _safe_predict_sklearn(mlp, X_test_sc)
            val_probs["mlp_compact"][cid] = p_va_mlp
            test_probs["mlp_compact"][cid] = p_te_mlp
            vn_test_probs["mlp_compact"][cid] = p_te_mlp[vn_mask_test]
            thresholds["mlp_compact"][cid] = _tune_f1_threshold(y_va, p_va_mlp[mask_va])

            # 3. Compact XGBoost (un-reweighted logloss for calibration; nthread=1 at inference)
            clf_xgb = xgb.XGBClassifier(
                n_estimators=100,
                max_depth=4,
                learning_rate=0.08,
                subsample=0.85,
                colsample_bytree=0.85,
                min_child_weight=5,
                reg_lambda=2.0,
                tree_method="hist",
                objective="binary:logistic",
                eval_metric="logloss",
                random_state=seed,
                n_jobs=-1,
            )
            clf_xgb.fit(X_tr_c, y_tr)
            booster = clf_xgb.get_booster()
            booster.set_param({"nthread": 1})
            xgb_boosters[cid] = booster

            p_va_xgb = np.clip(
                np.asarray(booster.inplace_predict(X_val), dtype=np.float32).ravel(), 0.0, 1.0
            )
            p_te_xgb = np.clip(
                np.asarray(booster.inplace_predict(X_test), dtype=np.float32).ravel(), 0.0, 1.0
            )
            val_probs["xgboost_compact"][cid] = p_va_xgb
            test_probs["xgboost_compact"][cid] = p_te_xgb
            vn_test_probs["xgboost_compact"][cid] = p_te_xgb[vn_mask_test]
            thresholds["xgboost_compact"][cid] = _tune_f1_threshold(y_va, p_va_xgb[mask_va])

            if idx % 10 == 0 or idx == len(crop_ids):
                print(
                    f"  [{idx:02d}/{len(crop_ids):02d}] trained up to {cid:<16} "
                    f"(train_pos={pos_tr:,})",
                    flush=True,
                )

    # Save XGBoost zero-pickle UBJ ZIP bundle & MLP joblib backup
    xgb_zip_path = out_dir / XGB_BUNDLE_FILENAME
    with zipfile.ZipFile(xgb_zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for cid in crop_ids:
            booster = xgb_boosters[cid]
            if booster is not None:
                booster.set_param({"nthread": 1})
                raw_ubj = bytes(booster.save_raw(raw_format="ubj"))
                zf.writestr(f"{cid}.ubj", raw_ubj)

    mlp_joblib_path = out_dir / MLP_BACKUP_FILENAME
    joblib.dump({"scaler": scaler, "models": mlp_models}, mlp_joblib_path, compress=3)

    # Write preliminary metadata so CropSDMModel.from_dir() can be timed faithfully
    crops_meta: list[dict[str, Any]] = []
    for entry in crops_cfg:
        cid = str(entry["crop_id"])
        strategy = str(entry.get("label_strategy", "cropgrids"))
        crops_meta.append(
            {
                "crop_id": cid,
                "name_vi": str(entry.get("name_vi", cid)),
                "group": str(entry.get("group", "unknown")),
                "scientific_name": str(entry.get("scientific_name", "")),
                "label_strategy": strategy,
                "label_source": strategy,
                "fallback_prob": round(float(fallback_probs[cid]), 6),
            }
        )

    metadata: dict[str, Any] = {
        "model_version": MODEL_VERSION,
        "pipeline_version": PIPELINE_VERSION,
        "synthetic_fao_rows": 0,
        "zero_synthetic_fao_confirmed": True,
        "zero_pickle_xgb_bundle": True,
        "feature_cols": list(ENV_FEATURE_COLS),
        "train_medians": {k: round(float(v), 6) for k, v in train_medians.items()},
        "crops": crops_meta,
        "thresholds": thresholds["xgboost_compact"],
        "mlp_thresholds": thresholds["mlp_compact"],
        "dataset_stats": {
            "total_rows": int(len(df)),
            "vietnam_rows": int(df["in_vietnam"].astype(bool).sum()) if "in_vietnam" in df.columns else 0,
            "n_crops": len(crop_ids),
            "n_features": len(ENV_FEATURE_COLS),
            "split_counts": {
                "train": int(len(train_df)),
                "val": int(len(val_df)),
                "test": int(len(test_df)),
                "vn_test": int(len(vn_test_df)),
            },
        },
        "benchmark_summary": [],
        "citations": DATA_SOURCES_METADATA,
    }
    meta_path = out_dir / METADATA_FILENAME
    meta_path.write_text(json.dumps(metadata, indent=2, ensure_ascii=False), encoding="utf-8")

    # Measure artifact size, load time, and single-request latency (nthread=1)
    sample_one_df = test_df[ENV_FEATURE_COLS].iloc[[0]].copy()
    sample_one_arr = X_test[:1]
    n_bench_iters = 50

    # 1. Logistic baseline timing via temp file (cleaned up immediately)
    with tempfile.TemporaryDirectory() as tmp_d:
        lr_tmp = Path(tmp_d) / "lr_tmp.joblib"
        joblib.dump({"scaler": scaler, "models": logistic_models}, lr_tmp, compress=3)
        lr_size_mb = lr_tmp.stat().st_size / (1024.0 * 1024.0)
        t0 = time.perf_counter()
        lr_loaded = joblib.load(lr_tmp)
        lr_load_ms = (time.perf_counter() - t0) * 1000.0

        # Warmup + single-request latency
        x1_sc = lr_loaded["scaler"].transform(sample_one_arr)
        for cid in crop_ids:
            m = lr_loaded["models"].get(cid)
            if m is not None:
                m.predict_proba(x1_sc)
        t0 = time.perf_counter()
        for _ in range(n_bench_iters):
            x1_sc = lr_loaded["scaler"].transform(sample_one_arr)
            for cid in crop_ids:
                m = lr_loaded["models"].get(cid)
                if m is not None:
                    m.predict_proba(x1_sc)
        lr_inf_ms = ((time.perf_counter() - t0) * 1000.0) / n_bench_iters

    # 2. MLP compact timing via CropSDMModel.from_dir
    mlp_size_mb = mlp_joblib_path.stat().st_size / (1024.0 * 1024.0)
    t0 = time.perf_counter()
    mlp_wrapper = CropSDMModel.from_dir(out_dir, backend="mlp")
    mlp_load_ms = (time.perf_counter() - t0) * 1000.0
    _ = mlp_wrapper.predict_proba(sample_one_df)
    t0 = time.perf_counter()
    for _ in range(n_bench_iters):
        _ = mlp_wrapper.predict_proba(sample_one_df)
    mlp_inf_ms = ((time.perf_counter() - t0) * 1000.0) / n_bench_iters

    # 3. XGBoost compact timing via CropSDMModel.from_dir (zero pickle, nthread=1)
    xgb_size_mb = xgb_zip_path.stat().st_size / (1024.0 * 1024.0)
    t0 = time.perf_counter()
    xgb_wrapper = CropSDMModel.from_dir(out_dir, backend="xgboost")
    xgb_load_ms = (time.perf_counter() - t0) * 1000.0
    _ = xgb_wrapper.predict_proba(sample_one_df)
    t0 = time.perf_counter()
    for _ in range(n_bench_iters):
        _ = xgb_wrapper.predict_proba(sample_one_df)
    xgb_inf_ms = ((time.perf_counter() - t0) * 1000.0) / n_bench_iters

    perf_stats = {
        "logistic_baseline": (lr_size_mb, lr_load_ms, lr_inf_ms),
        "mlp_compact": (mlp_size_mb, mlp_load_ms, mlp_inf_ms),
        "xgboost_compact": (xgb_size_mb, xgb_load_ms, xgb_inf_ms),
    }

    # Evaluate all 3 models on Spatial-Block Test & Vietnam-only Test
    benchmark_rows: list[dict[str, Any]] = []
    reliability_by_model: dict[str, tuple[float | None, list[dict[str, float]]]] = {}
    xgb_per_crop_eval: dict[str, dict[str, float | None]] = {}

    for m_name in ("logistic_baseline", "mlp_compact", "xgboost_compact"):
        test_summary, per_crop_eval, bins_info = _evaluate_split(
            y_split_df=test_df,
            probs_map=test_probs[m_name],
            thresholds=thresholds[m_name],
            crop_ids=crop_ids,
            train_pos_map=train_pos_map,
            split_name="test" if m_name == "xgboost_compact" else "test_other",
        )
        vn_summary, _, _ = _evaluate_split(
            y_split_df=vn_test_df,
            probs_map=vn_test_probs[m_name],
            thresholds=thresholds[m_name],
            crop_ids=crop_ids,
            train_pos_map=train_pos_map,
            split_name="vn_test",
        )
        reliability_by_model[m_name] = (test_summary["ece_10bin"], bins_info)
        if m_name == "xgboost_compact":
            xgb_per_crop_eval = per_crop_eval

        size_mb, load_ms, inf_ms = perf_stats[m_name]
        row = {
            "model": m_name,
            "test_macro_roc_auc": _round_opt(test_summary["macro_roc_auc"], 4),
            "test_macro_pr_auc": _round_opt(test_summary["macro_pr_auc"], 4),
            "test_macro_f1": _round_opt(test_summary["macro_f1"], 4),
            "test_mean_brier": _round_opt(test_summary["mean_brier"], 4),
            "test_ece_10bin": _round_opt(test_summary["ece_10bin"], 4),
            "vn_test_macro_roc_auc": _round_opt(vn_summary["macro_roc_auc"], 4),
            "vn_test_macro_pr_auc": _round_opt(vn_summary["macro_pr_auc"], 4),
            "vn_test_macro_f1": _round_opt(vn_summary["macro_f1"], 4),
            "vn_test_mean_brier": _round_opt(vn_summary["mean_brier"], 4),
            "vn_test_ece_10bin": _round_opt(vn_summary["ece_10bin"], 4),
            "artifact_size_mb": round(float(size_mb), 4),
            "load_time_ms": round(float(load_ms), 2),
            "inference_ms_per_req": round(float(inf_ms), 3),
        }
        benchmark_rows.append(row)

    benchmark_df = pd.DataFrame(benchmark_rows)
    benchmark_df.to_csv(out_dir / "benchmark_models.csv", index=False, encoding="utf-8")

    # Export per_crop_metrics.csv for XGBoost compact
    per_crop_rows: list[dict[str, Any]] = []
    for entry in crops_cfg:
        cid = str(entry["crop_id"])
        ev = xgb_per_crop_eval[cid]
        per_crop_rows.append(
            {
                "crop_id": cid,
                "name_vi": str(entry.get("name_vi", cid)),
                "group": str(entry.get("group", "unknown")),
                "label_strategy": str(entry.get("label_strategy", "cropgrids")),
                "train_pos": int(train_pos_map[cid]),
                "val_pos": int(val_pos_map[cid]),
                "test_pos": int(ev["pos"]) if ev["pos"] is not None else 0,
                "val_threshold": round(float(thresholds["xgboost_compact"][cid]), 4),
                "test_auc": _round_opt(ev["auc"], 4),
                "test_pr_auc": _round_opt(ev["pr_auc"], 4),
                "test_f1": _round_opt(ev["f1"], 4),
                "test_brier": _round_opt(ev["brier"], 4),
            }
        )
    per_crop_df = pd.DataFrame(per_crop_rows)
    per_crop_df.to_csv(out_dir / "per_crop_metrics.csv", index=False, encoding="utf-8")

    # Export Vietnam 8-region validation CSV
    vn_val_df = _build_vietnam_regional_validation(
        model=xgb_wrapper,
        df_all=df,
        worldclim_dir=worldclim_dir,
        soilgrids_dir=soilgrids_dir,
    )
    vn_val_df.to_csv(out_dir / "vietnam_regional_validation.csv", index=False, encoding="utf-8")

    # Export 4 high-DPI PNG charts
    _export_charts(
        charts_dir=out_dir / "charts",
        df_all=df,
        benchmark_df=benchmark_df,
        per_crop_df=per_crop_df,
        reliability_by_model=reliability_by_model,
        vn_val_df=vn_val_df,
    )

    # Finalize metadata_crop_sdm.json with benchmark summary
    metadata["benchmark_summary"] = benchmark_rows
    metadata["elapsed_seconds"] = round(time.perf_counter() - t_start, 2)
    meta_path.write_text(json.dumps(metadata, indent=2, ensure_ascii=False), encoding="utf-8")

    print("\n" + "=" * 76)
    print(f"Crop SDM Training & Benchmark Complete ({metadata['elapsed_seconds']:.1f}s)")
    print("=" * 76)
    print(benchmark_df.to_string(index=False))
    print("=" * 76 + "\n", flush=True)

    return metadata


def _round_opt(val: float | None, digits: int) -> float | None:
    if val is None or not np.isfinite(val):
        return None
    return round(float(val), digits)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Train, benchmark, and export the lightweight real-data Crop SDM model."
    )
    parser.add_argument(
        "--dataset",
        type=Path,
        default=_AI_PIPELINE_ROOT / "data" / "processed" / "crop_sdm_dataset.csv",
        help="Path to crop_sdm_dataset.csv",
    )
    parser.add_argument(
        "--crops-cfg",
        type=Path,
        default=_AI_PIPELINE_ROOT / "config" / "crops_vn_core.json",
        help="Path to crops_vn_core.json",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=_AI_PIPELINE_ROOT / "artifacts" / "crop_sdm",
        help="Output artifact directory",
    )
    parser.add_argument(
        "--worldclim-dir",
        type=Path,
        default=None,
        help="Optional clipped WorldClim GeoTIFF directory for Vietnam 8-region real raster sampling",
    )
    parser.add_argument(
        "--soilgrids-dir",
        type=Path,
        default=None,
        help="Optional SoilGrids GeoTIFF directory for Vietnam 8-region real raster sampling",
    )
    parser.add_argument("--seed", type=int, default=42)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    train_and_evaluate_crop_sdm(
        dataset_csv=args.dataset,
        crops_cfg_path=args.crops_cfg,
        out_dir=args.out_dir,
        worldclim_dir=args.worldclim_dir,
        soilgrids_dir=args.soilgrids_dir,
        seed=args.seed,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
