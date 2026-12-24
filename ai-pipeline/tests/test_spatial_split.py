import numpy as np
import pandas as pd

from src.common.spatial_split import assign_spatial_blocks, split_by_spatial_blocks


def _make_12_block_df() -> pd.DataFrame:
    rows = []
    # 4 lon bins (102, 104, 106, 108) x 3 lat bins (10, 12, 14) = 12 blocks
    lon_bins = [102.0, 104.0, 106.0, 108.0]
    lat_bins = [10.0, 12.0, 14.0]
    for lon_b in lon_bins:
        for lat_b in lat_bins:
            is_highland = (lon_b == 108.0) and (lat_b in (10.0, 12.0))
            for k in range(10):
                rows.append(
                    {
                        "lon": lon_b + 0.1 * (k + 1),
                        "lat": lat_b + 0.1 * (k + 1),
                        "rice": 1,
                        "coffee": 1 if lon_b in (106.0, 108.0) else 0,
                        "strawberry": 1 if (is_highland and k < 6) else 0,
                    }
                )
    return pd.DataFrame(rows)


def test_spatial_split_has_zero_block_overlap_and_protects_rare_crops() -> None:
    df = _make_12_block_df()
    # Non-default index to verify index preservation
    df.index = pd.RangeIndex(start=100, stop=100 + len(df))

    blocks = assign_spatial_blocks(
        df["lon"].to_numpy(), df["lat"].to_numpy(), block_deg=2.0
    )
    assert len(set(blocks)) == 12
    assert "B_106_10" in set(blocks)

    splits, audit = split_by_spatial_blocks(
        df,
        label_cols=["rice", "coffee", "strawberry"],
        block_deg=2.0,
        ratios=(0.70, 0.15, 0.15),
        seed=42,
    )

    assert isinstance(splits, pd.Series)
    assert splits.index.equals(df.index)
    assert set(splits.unique()) == {"train", "val", "test"}

    train_blocks = set(blocks[splits.to_numpy() == "train"])
    val_blocks = set(blocks[splits.to_numpy() == "val"])
    test_blocks = set(blocks[splits.to_numpy() == "test"])

    assert train_blocks.isdisjoint(val_blocks)
    assert train_blocks.isdisjoint(test_blocks)
    assert val_blocks.isdisjoint(test_blocks)

    assert audit["block_deg"] == 2.0
    assert audit["zero_block_overlap"] is True
    assert audit["n_blocks_total"] == 12
    assert (
        audit["n_blocks_train"] + audit["n_blocks_val"] + audit["n_blocks_test"]
        == 12
    )
    assert (
        audit["n_rows_train"] + audit["n_rows_val"] + audit["n_rows_test"]
        == len(df)
    )

    # Rare highland crop (only in 2 blocks) must NEVER have 0 positives in train
    straw_counts = audit["per_label_counts"]["strawberry"]
    assert straw_counts["total"] == 12
    assert straw_counts["train"] > 0
    assert (
        straw_counts["train"] + straw_counts["val"] + straw_counts["test"]
        == straw_counts["total"]
    )

    # Crop present in >= 3 blocks should get train positives and deterministic splits
    splits_repeat, _ = split_by_spatial_blocks(
        df,
        label_cols=["rice", "coffee", "strawberry"],
        block_deg=2.0,
        ratios=(0.70, 0.15, 0.15),
        seed=42,
    )
    assert splits.equals(splits_repeat)

    # Verify rare crop protection holds across multiple seeds
    for s in (0, 1, 7, 99):
        _, seed_audit = split_by_spatial_blocks(
            df,
            label_cols=["rice", "coffee", "strawberry"],
            block_deg=2.0,
            seed=s,
        )
        assert seed_audit["zero_block_overlap"] is True
        assert seed_audit["per_label_counts"]["strawberry"]["train"] > 0


def test_spatial_split_handles_tristate_masked_labels_and_rare_warning() -> None:
    rows = []
    lon_bins = [102.0, 104.0, 106.0, 108.0]
    lat_bins = [10.0, 12.0, 14.0]
    block_idx = 0
    for lon_b in lon_bins:
        for lat_b in lat_bins:
            for k in range(10):
                # common_crop: 1 in first 4 rows of every block (48 positives),
                # -1 (unobserved mask) in next 4 rows (48 masked), 0 in last 2 rows
                if k < 4:
                    common_label = 1
                elif k < 8:
                    common_label = -1
                else:
                    common_label = 0

                # rare_crop: 10 positives total (5 in block 0, 5 in block 1),
                # -1 in all other blocks to verify -1 is NOT counted as positive
                if block_idx in (0, 1) and k < 5:
                    rare_label = 1
                elif block_idx in (0, 1):
                    rare_label = 0
                else:
                    rare_label = -1

                rows.append(
                    {
                        "lon": lon_b + 0.15 * (k + 1),
                        "lat": lat_b + 0.15 * (k + 1),
                        "common_crop": common_label,
                        "rare_crop": rare_label,
                    }
                )
            block_idx += 1

    df = pd.DataFrame(rows)
    splits, audit = split_by_spatial_blocks(
        df,
        label_cols=["common_crop", "rare_crop"],
        block_deg=2.0,
        ratios=(0.70, 0.15, 0.15),
        seed=42,
    )

    assert audit["zero_block_overlap"] is True
    assert len(splits) == len(df)

    # -1 must NOT be counted as positive
    common_counts = audit["per_label_counts"]["common_crop"]
    assert common_counts["total"] == 48
    assert (
        common_counts["train"] + common_counts["val"] + common_counts["test"]
        == 48
    )

    rare_counts = audit["per_label_counts"]["rare_crop"]
    assert rare_counts["total"] == 10
    assert rare_counts["train"] > 0
    assert rare_counts["train"] + rare_counts["val"] + rare_counts["test"] == 10

    # Rare warning emitted ONLY for rare_crop (< 20 positives)
    warnings = audit["rare_crop_warnings"]
    assert len(warnings) == 1
    w = warnings[0]
    assert w["crop"] == "rare_crop"
    assert w["total_positives"] == 10
    assert w["train_positives"] == rare_counts["train"]
    assert w["val_positives"] == rare_counts["val"]
    assert w["test_positives"] == rare_counts["test"]


def test_spatial_split_supports_unlabeled_and_missing_coords_fallback() -> None:
    rows = []
    # 6 spatial blocks (geolocated rows)
    for lon_b in (102.0, 104.0, 106.0):
        for lat_b in (10.0, 12.0):
            for k in range(4):
                rows.append(
                    {
                        "lon": lon_b + 0.2 * (k + 1),
                        "lat": lat_b + 0.2 * (k + 1),
                        "source_group": f"geo_{int(lon_b)}_{int(lat_b)}",
                    }
                )

    # 6 non-geolocated lab groups with NaN coordinates
    for g in range(6):
        for _ in range(4):
            rows.append(
                {
                    "lon": np.nan,
                    "lat": np.nan,
                    "source_group": f"lab_batch_{g}",
                }
            )

    df = pd.DataFrame(rows)

    raw_blocks = assign_spatial_blocks(
        df["lon"].to_numpy(), df["lat"].to_numpy(), block_deg=2.0
    )
    assert np.all(raw_blocks[24:] == "B_UNKNOWN")
    assert raw_blocks[0] == "B_102_10"

    splits, audit = split_by_spatial_blocks(
        df,
        label_cols=None,
        block_deg=2.0,
        ratios=(0.70, 0.15, 0.15),
        seed=42,
        fallback_group_col="source_group",
    )

    assert splits.index.equals(df.index)
    assert splits.notna().all()
    assert set(splits.unique()) == {"train", "val", "test"}

    # Zero overlap across both spatial blocks and fallback groups
    assert audit["zero_block_overlap"] is True
    assert audit["n_blocks_total"] == 12
    assert (
        audit["n_rows_train"] + audit["n_rows_val"] + audit["n_rows_test"]
        == len(df)
    )
    assert audit["rare_crop_warnings"] == []
    assert audit["per_label_counts"] == {}

    # Explicitly verify each fallback group stays in exactly one split
    nan_df = df.iloc[24:].copy()
    nan_df["split"] = splits.iloc[24:]
    groups_per_split = nan_df.groupby("source_group")["split"].nunique()
    assert (groups_per_split == 1).all()

    # Also verify fallback_group_col=None assigns per-row deterministic groups cleanly
    splits_row_fb, audit_row_fb = split_by_spatial_blocks(
        df.iloc[24:],
        label_cols=None,
        block_deg=2.0,
        ratios=(0.70, 0.15, 0.15),
        seed=42,
        fallback_group_col=None,
    )
    assert splits_row_fb.index.equals(df.iloc[24:].index)
    assert audit_row_fb["zero_block_overlap"] is True
    assert audit_row_fb["n_blocks_total"] == 24
    assert (
        audit_row_fb["n_rows_train"]
        + audit_row_fb["n_rows_val"]
        + audit_row_fb["n_rows_test"]
        == 24
    )


def test_two_pass_prevents_train_starvation_for_overlapping_rare_crops() -> None:
    rows = []
    # 12 blocks (10 rows each = 120 rows; target val/test = 18 rows -> fits 2 blocks each)
    for b in range(12):
        lon_b = 100.0 + 2.0 * (b % 4)
        lat_b = 10.0 + 2.0 * (b // 4)
        for k in range(10):
            rows.append(
                {
                    "lon": lon_b + 0.1 * (k + 1),
                    "lat": lat_b + 0.1 * (k + 1),
                    "crop_a": 1 if b in (0, 1, 2) else 0,
                    "crop_b": 1 if b in (3, 4, 5) else 0,
                    "crop_c": 1 if b in (1, 2, 4) else 0,
                }
            )
    df = pd.DataFrame(rows)

    for seed in range(30):
        _, audit = split_by_spatial_blocks(
            df,
            label_cols=["crop_a", "crop_b", "crop_c"],
            block_deg=2.0,
            ratios=(0.70, 0.15, 0.15),
            seed=seed,
        )
        assert audit["zero_block_overlap"] is True
        for crop in ("crop_a", "crop_b", "crop_c"):
            assert audit["per_label_counts"][crop]["train"] > 0, (
                f"{crop} had 0 train positives for seed={seed}"
            )


def test_assign_spatial_blocks_handles_negative_and_fractional_block_deg() -> None:
    neg_blocks = assign_spatial_blocks(
        np.array([-5.5, -0.1]),
        np.array([-0.1, -5.5]),
        block_deg=2.0,
    )
    assert list(neg_blocks) == ["B_-6_-2", "B_-2_-6"]

    frac_blocks = assign_spatial_blocks(
        np.array([100.1, 100.6, -0.1]),
        np.array([10.1, 10.6, 0.1]),
        block_deg=0.5,
    )
    assert frac_blocks[0] != frac_blocks[1]
    assert list(frac_blocks) == ["B_100_10", "B_100.5_10.5", "B_-0.5_0"]


def test_duplicate_index_nan_coords_uses_positional_fallback_ids() -> None:
    df = pd.DataFrame(
        {
            "lon": [np.nan] * 6,
            "lat": [np.nan] * 6,
        },
        index=[0, 0, 0, 1, 1, 1],
    )

    splits, audit = split_by_spatial_blocks(
        df,
        label_cols=None,
        block_deg=2.0,
        ratios=(0.70, 0.15, 0.15),
        seed=42,
        fallback_group_col=None,
    )

    assert splits.index.equals(df.index)
    assert audit["zero_block_overlap"] is True
    assert audit["n_blocks_total"] == 6
    assert (
        audit["n_rows_train"] + audit["n_rows_val"] + audit["n_rows_test"] == 6
    )
