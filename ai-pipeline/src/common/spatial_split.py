from __future__ import annotations

import numpy as np
import pandas as pd

UNKNOWN_BLOCK_ID = "B_UNKNOWN"
RARE_CROP_POSITIVE_THRESHOLD = 20
SPLIT_NAMES = ("train", "val", "test")


def assign_spatial_blocks(
    lons: np.ndarray,
    lats: np.ndarray,
    block_deg: float = 2.0,
) -> np.ndarray:
    """Assign deterministic spatial block IDs of size `block_deg` degrees."""
    if block_deg <= 0.0 or not np.isfinite(block_deg):
        raise ValueError(f"block_deg must be a positive finite number, got {block_deg}")

    lons_arr = np.asarray(lons, dtype=np.float64).ravel()
    lats_arr = np.asarray(lats, dtype=np.float64).ravel()
    if lons_arr.shape != lats_arr.shape:
        raise ValueError("lons and lats must have the same length")

    if lons_arr.size == 0:
        return np.empty(0, dtype=object)

    blocks = np.full(lons_arr.shape, UNKNOWN_BLOCK_ID, dtype=object)
    finite = np.isfinite(lons_arr) & np.isfinite(lats_arr)
    if np.any(finite):
        lon_idx = np.floor(lons_arr[finite] / block_deg).astype(np.int64)
        lat_idx = np.floor(lats_arr[finite] / block_deg).astype(np.int64)
        if float(block_deg).is_integer():
            step = int(block_deg)
            blocks[finite] = [
                f"B_{int(lx) * step}_{int(ly) * step}"
                for lx, ly in zip(lon_idx, lat_idx)
            ]
        else:
            edge_lons = np.round(lon_idx * block_deg, 6)
            edge_lats = np.round(lat_idx * block_deg, 6)
            formatted: list[str] = []
            for ex, ey in zip(edge_lons, edge_lats):
                fx = 0.0 if ex == 0.0 else float(ex)
                fy = 0.0 if ey == 0.0 else float(ey)
                formatted.append(f"B_{fx:g}_{fy:g}")
            blocks[finite] = formatted
    return blocks


def _resolve_group_ids(
    df: pd.DataFrame,
    block_deg: float,
    lon_col: str,
    lat_col: str,
    fallback_group_col: str | None,
) -> np.ndarray:
    if fallback_group_col is not None and fallback_group_col not in df.columns:
        raise KeyError(f"fallback_group_col '{fallback_group_col}' not found in DataFrame")

    if lon_col in df.columns and lat_col in df.columns:
        lons = pd.to_numeric(df[lon_col], errors="coerce").to_numpy(dtype=np.float64)
        lats = pd.to_numeric(df[lat_col], errors="coerce").to_numpy(dtype=np.float64)
        group_ids = assign_spatial_blocks(lons, lats, block_deg=block_deg)
    else:
        group_ids = np.full(len(df), UNKNOWN_BLOCK_ID, dtype=object)

    unknown_positions = np.flatnonzero(group_ids == UNKNOWN_BLOCK_ID)
    if unknown_positions.size == 0:
        return group_ids

    if fallback_group_col is not None:
        fallback_vals = df[fallback_group_col].to_numpy()
        for pos in unknown_positions:
            val = fallback_vals[pos]
            if pd.notna(val):
                group_ids[pos] = f"G_{val}"
            else:
                group_ids[pos] = f"ROW_{int(pos)}"
    else:
        for pos in unknown_positions:
            group_ids[pos] = f"ROW_{int(pos)}"

    return group_ids


def split_by_spatial_blocks(
    df: pd.DataFrame,
    label_cols: list[str] | None = None,
    block_deg: float = 2.0,
    ratios: tuple[float, float, float] = (0.70, 0.15, 0.15),
    seed: int = 42,
    lon_col: str = "lon",
    lat_col: str = "lat",
    fallback_group_col: str | None = None,
) -> tuple[pd.Series, dict]:
    """Split a DataFrame into train/val/test with zero spatial block overlap."""
    if len(ratios) != 3 or any(r < 0.0 or not np.isfinite(r) for r in ratios):
        raise ValueError(f"ratios must be 3 non-negative finite floats, got {ratios}")
    ratio_sum = float(sum(ratios))
    if not np.isclose(ratio_sum, 1.0, atol=1e-6):
        raise ValueError(f"ratios must sum to 1.0, got {ratios} (sum={ratio_sum})")

    if label_cols:
        missing_cols = [c for c in label_cols if c not in df.columns]
        if missing_cols:
            raise KeyError(f"label_cols missing from DataFrame: {missing_cols}")

    group_ids = _resolve_group_ids(
        df=df,
        block_deg=block_deg,
        lon_col=lon_col,
        lat_col=lat_col,
        fallback_group_col=fallback_group_col,
    )

    block_sizes: dict[str, int] = {}
    for gid in group_ids:
        block_sizes[gid] = block_sizes.get(gid, 0) + 1
    all_blocks = sorted(block_sizes.keys())

    n_total = len(df)
    target_rows = {
        name: ratios[i] * n_total for i, name in enumerate(SPLIT_NAMES)
    }
    active_splits = [name for i, name in enumerate(SPLIT_NAMES) if ratios[i] > 0.0]
    current_rows = {name: 0 for name in SPLIT_NAMES}
    block_to_split: dict[str, str] = {}
    rng = np.random.default_rng(seed)

    def _assign(block: str, split: str) -> None:
        block_to_split[block] = split
        current_rows[split] += block_sizes[block]

    pos_masks: dict[str, np.ndarray] = {}
    if label_cols:
        pos_blocks_by_label: dict[str, list[str]] = {}
        for col in label_cols:
            pos_mask = df[col].eq(1).fillna(False).to_numpy(dtype=bool)
            pos_masks[col] = pos_mask
            pos_blocks_by_label[col] = sorted(set(group_ids[pos_mask]))

        ordered_labels = sorted(
            label_cols, key=lambda c: (len(pos_blocks_by_label[c]), c)
        )

        # Pass 1: guarantee at least one train block for every label with positives
        if "train" in active_splits:
            for col in ordered_labels:
                pos_blocks = pos_blocks_by_label[col]
                if not pos_blocks:
                    continue
                if any(block_to_split.get(b) == "train" for b in pos_blocks):
                    continue
                unassigned = [b for b in pos_blocks if b not in block_to_split]
                if not unassigned:
                    continue
                chosen = unassigned[int(rng.integers(len(unassigned)))]
                _assign(chosen, "train")

        # Pass 2: assign val/test blocks for labels with >= 3 positive blocks
        for col in ordered_labels:
            pos_blocks = pos_blocks_by_label[col]
            if len(pos_blocks) < 3:
                continue

            assigned_splits = {
                block_to_split[b] for b in pos_blocks if b in block_to_split
            }
            unassigned = [b for b in pos_blocks if b not in block_to_split]
            if not unassigned:
                continue

            order = rng.permutation(len(unassigned))
            unassigned = [unassigned[int(i)] for i in order]

            for eval_split in ("val", "test"):
                if (
                    eval_split not in assigned_splits
                    and eval_split in active_splits
                    and unassigned
                    and current_rows[eval_split] < target_rows[eval_split]
                ):
                    _assign(unassigned.pop(0), eval_split)
                    assigned_splits.add(eval_split)

    remaining = [b for b in all_blocks if b not in block_to_split]
    if remaining:
        order = rng.permutation(len(remaining))
        for idx in order:
            block = remaining[int(idx)]
            best_split = max(
                active_splits,
                key=lambda s: target_rows[s] - current_rows[s],
            )
            _assign(block, best_split)

    split_arr = np.array([block_to_split[gid] for gid in group_ids], dtype=object)
    splits = pd.Series(split_arr, index=df.index, name="split")

    train_mask = split_arr == "train"
    val_mask = split_arr == "val"
    test_mask = split_arr == "test"

    train_blocks = set(group_ids[train_mask])
    val_blocks = set(group_ids[val_mask])
    test_blocks = set(group_ids[test_mask])

    zero_block_overlap = (
        len(train_blocks & val_blocks) == 0
        and len(train_blocks & test_blocks) == 0
        and len(val_blocks & test_blocks) == 0
    )

    per_label_counts: dict[str, dict[str, int]] = {}
    rare_crop_warnings: list[dict[str, object]] = []

    if label_cols:
        for col in label_cols:
            pos_mask = pos_masks[col]
            train_pos = int(np.sum(pos_mask & train_mask))
            val_pos = int(np.sum(pos_mask & val_mask))
            test_pos = int(np.sum(pos_mask & test_mask))
            total_pos = train_pos + val_pos + test_pos
            per_label_counts[col] = {
                "train": train_pos,
                "val": val_pos,
                "test": test_pos,
                "total": total_pos,
            }
            if total_pos < RARE_CROP_POSITIVE_THRESHOLD:
                rare_crop_warnings.append(
                    {
                        "crop": col,
                        "total_positives": total_pos,
                        "train_positives": train_pos,
                        "val_positives": val_pos,
                        "test_positives": test_pos,
                    }
                )

    audit = {
        "block_deg": float(block_deg),
        "n_blocks_total": len(all_blocks),
        "n_blocks_train": len(train_blocks),
        "n_blocks_val": len(val_blocks),
        "n_blocks_test": len(test_blocks),
        "n_rows_train": int(np.sum(train_mask)),
        "n_rows_val": int(np.sum(val_mask)),
        "n_rows_test": int(np.sum(test_mask)),
        "zero_block_overlap": bool(zero_block_overlap),
        "rare_crop_warnings": rare_crop_warnings,
        "per_label_counts": per_label_counts,
    }

    return splits, audit
