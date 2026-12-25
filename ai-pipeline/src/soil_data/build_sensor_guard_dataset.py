from __future__ import annotations

import json
import math
import re
import unicodedata
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

BATCH_FEATURE_COLS: list[str] = [
    "moisture_med",
    "temp_med",
    "ec_med",
    "ph_med",
    "moisture_std",
    "temp_std",
    "ec_std",
    "ph_std",
    "moisture_iqr",
    "ec_iqr",
    "moisture_drift",
    "ec_drift",
    "ph_drift",
    "max_repeat_ratio_moist",
    "max_repeat_ratio_ec",
    "zero_var_channels",
    "ec_log",
    "ec_per_moisture",
    "moist_sat_margin",
    "window_size",
]

CANONICAL_CHANNELS: tuple[str, str, str, str] = (
    "moisture",
    "temperature",
    "ec_us",
    "ph_raw",
)

COLUMN_ALIASES: dict[str, tuple[str, ...]] = {
    "moisture": (
        "moisture",
        "soil_moisture",
        "Moisture_%",
        "Độ ẩm (%)",
        "humidity(%)",
        "humidity",
        "vwc",
        "sm",
        "sue",
        "sui",
        "sut",
    ),
    "temperature": (
        "temperature",
        "Temperature_C",
        "soil_temperature_0-7cm",
        "soil_temperature_7-18cm",
        "Nhiệt độ (°C)",
        "Temperature (℃)",
        "Temperature (°C)",
        "weather_temp",
        "inside_temperature",
        "outside_temperature",
        "ste",
        "sti",
        "temp",
    ),
    "ec_us": (
        "ec_us",
        "ec",
        "EC_raw_mS_cm",  # LSACROFT 3wzp9nz3fh stores raw probe EC in uS/cm per 1_Sensor_Details.xlsx
        "EC (µS/cm)",
        "EC (uS/cm)",
        "conductivity(us/cm)",
        "conductivity",
        "ce",
    ),
    "ph_raw": (
        "ph_raw",
        "ph",
        "pH",
        "PH",
    ),
}

META_COLS: list[str] = [
    "label",
    "source",
    "group_id",
    "environment",
    "is_single_sample_fallback",
]

SPLIT_NAMES: tuple[str, str, str] = ("train", "val", "test")

_UNSEEN_REAL_CSV_ORIGIN_LABELS: dict[str, str] = {
    "unseen_esp32_real_soil": "VALID_SOIL",
    "unseen_mendeley_ugu_farm": "VALID_SOIL",
    "unseen_telemetry_DatNgapNuoc": "WATER_OR_FAULT",
}

_EXTRA_ESP32_CSV_ORIGIN_LABELS: dict[str, str] = {
    "esp32_ngoai_khong_khi": "IN_AIR",
    "esp32_ngam_nuoc_hoac_loi": "WATER_OR_FAULT",
}

_TIME_COL_CANDIDATES: tuple[str, ...] = (
    "ts",
    "Time",
    "time",
    "timestamp",
    "Data_TimeStamp",
    "Thời gian đo (UTC)",
)


def _slugify(text: str) -> str:
    s = str(text).strip().replace("đ", "d").replace("Đ", "D")
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    s = re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")
    return s or "unknown"


def resolve_channel_columns(
    df: pd.DataFrame,
    aliases: dict[str, tuple[str, ...]] | None = None,
    source_name: str = "",
) -> dict[str, str]:
    """Resolve canonical sensor channels from a DataFrame or fail loudly with actual headers."""
    alias_map = aliases if aliases is not None else COLUMN_ALIASES
    actual_cols = [str(c) for c in df.columns]
    exact_lookup = {c: c for c in actual_cols}
    lower_lookup = {c.strip().lower(): c for c in actual_cols}

    resolved: dict[str, str] = {}
    missing: list[str] = []

    for canonical in CANONICAL_CHANNELS:
        candidates = alias_map.get(canonical, (canonical,))
        matched: str | None = None
        for cand in candidates:
            if cand in exact_lookup:
                matched = exact_lookup[cand]
                break
        if matched is None:
            for cand in candidates:
                key = cand.strip().lower()
                if key in lower_lookup:
                    matched = lower_lookup[key]
                    break
        if matched is None:
            missing.append(canonical)
        else:
            resolved[canonical] = matched

    if missing:
        prefix = f" in {source_name}" if source_name else ""
        raise KeyError(
            f"Missing required sensor channel(s) {missing}{prefix}. "
            f"Actual headers seen: {actual_cols}"
        )

    return resolved


def _channel_stats(arr: np.ndarray) -> tuple[float, float, float, float, float]:
    """Return (median, std, iqr, drift, max_repeat_ratio) for a 1D numeric array."""
    finite = arr[np.isfinite(arr)]
    if finite.size == 0:
        return 0.0, 0.0, 0.0, 0.0, 1.0

    med = float(np.median(finite))
    std = float(np.std(finite, ddof=0))
    if std < 1e-12:
        std = 0.0
    q25, q75 = np.percentile(finite, [25.0, 75.0])
    iqr = float(q75 - q25)
    if iqr < 1e-12:
        iqr = 0.0
    drift = float(finite[-1] - finite[0]) if finite.size >= 2 else 0.0
    if abs(drift) < 1e-12:
        drift = 0.0

    rounded = np.round(finite, 4)
    _, counts = np.unique(rounded, return_counts=True)
    max_repeat_ratio = float(counts.max() / finite.size)
    return med, std, iqr, drift, max_repeat_ratio


def _extract_features_from_arrays(
    moist: np.ndarray,
    temp: np.ndarray,
    ec: np.ndarray,
    ph: np.ndarray,
    window_len: int,
) -> dict[str, float]:
    m_med, m_std, m_iqr, m_drift, m_rep = _channel_stats(moist)
    t_med, t_std, _, _, _ = _channel_stats(temp)
    e_med, e_std, e_iqr, e_drift, e_rep = _channel_stats(ec)
    p_med, p_std, _, p_drift, _ = _channel_stats(ph)

    zero_var = float(sum(1 for s in (m_std, t_std, e_std, p_std) if s == 0.0))
    ec_log = float(math.log1p(max(0.0, e_med)))
    ec_per_moisture = float(e_med / max(m_med, 1.0))
    moist_sat_margin = float(100.0 - m_med)

    return {
        "moisture_med": m_med,
        "temp_med": t_med,
        "ec_med": e_med,
        "ph_med": p_med,
        "moisture_std": m_std,
        "temp_std": t_std,
        "ec_std": e_std,
        "ph_std": p_std,
        "moisture_iqr": m_iqr,
        "ec_iqr": e_iqr,
        "moisture_drift": m_drift,
        "ec_drift": e_drift,
        "ph_drift": p_drift,
        "max_repeat_ratio_moist": m_rep,
        "max_repeat_ratio_ec": e_rep,
        "zero_var_channels": zero_var,
        "ec_log": ec_log,
        "ec_per_moisture": ec_per_moisture,
        "moist_sat_margin": moist_sat_margin,
        "window_size": float(window_len),
    }


def extract_window_features(window_df: pd.DataFrame) -> dict[str, float]:
    """Extract the 20 Sensor Guard batch features from a 1..N-sample sensor window."""
    if len(window_df) == 0:
        raise ValueError("window_df must contain at least 1 row")

    col_map = resolve_channel_columns(window_df)
    moist = pd.to_numeric(window_df[col_map["moisture"]], errors="coerce").to_numpy(dtype=np.float64)
    temp = pd.to_numeric(window_df[col_map["temperature"]], errors="coerce").to_numpy(dtype=np.float64)
    ec = pd.to_numeric(window_df[col_map["ec_us"]], errors="coerce").to_numpy(dtype=np.float64)
    ph = pd.to_numeric(window_df[col_map["ph_raw"]], errors="coerce").to_numpy(dtype=np.float64)
    return _extract_features_from_arrays(moist, temp, ec, ph, len(window_df))


def _feature_signature(feats: dict[str, float]) -> tuple[float, ...]:
    return tuple(round(float(feats[c]), 4) for c in BATCH_FEATURE_COLS)


def _is_flatline(feats: dict[str, float]) -> bool:
    """Unified flatline predicate: both moisture and EC flatlined on a multi-sample window."""
    if feats["window_size"] < 3.0:
        return False
    return bool(
        feats["max_repeat_ratio_moist"] >= 0.9
        and feats["max_repeat_ratio_ec"] >= 0.9
    )


def _is_physically_valid_soil(feats: dict[str, float]) -> bool:
    return bool(
        0.0 < feats["moisture_med"] < 98.0
        and 0.0 < feats["ec_med"] <= 10000.0
        and 3.0 <= feats["ph_med"] <= 9.5
        and not _is_flatline(feats)
    )


def _has_out_of_range_spike(
    m: np.ndarray, e: np.ndarray, p: np.ndarray
) -> bool:
    mf = m[np.isfinite(m)]
    ef = e[np.isfinite(e)]
    pf = p[np.isfinite(p)]
    if mf.size > 0 and bool(np.any((mf < 0.0) | (mf > 105.0))):
        return True
    if ef.size > 0 and bool(np.any((ef < 0.0) | (ef > 15000.0))):
        return True
    if pf.size > 0 and bool(np.any((pf <= 0.0) | (pf > 14.0))):
        return True
    return False


def _has_zero_dropout(m: np.ndarray, e: np.ndarray) -> bool:
    mf = m[np.isfinite(m)]
    ef = e[np.isfinite(e)]
    if mf.size > 0 and bool(np.any(mf <= 0.0)):
        return True
    if ef.size > 0 and bool(np.any(ef <= 0.0)):
        return True
    return False


def _map_esp32_environment_to_label(env: str) -> str:
    norm = _slugify(env)
    if norm in {"ngoai_khong_khi", "in_air"} or "khong_khi" in norm:
        return "IN_AIR"
    if "ngap" in norm or "nuoc" in norm or "water" in norm or "fault" in norm:
        return "WATER_OR_FAULT"
    if "dat" in norm or "soil" in norm:
        return "VALID_SOIL"
    raise ValueError(f"Unrecognized ESP32 environment {env!r} (slug={norm!r})")


def _format_id_token(val: Any) -> str:
    if isinstance(val, (int, np.integer)):
        return str(int(val))
    if isinstance(val, (float, np.floating)):
        if float(val).is_integer():
            return str(int(val))
        return str(float(val))
    return str(val).strip()


def _parse_real_soil_csv(real_soil_csv: Path, window_size: int) -> list[dict[str, Any]]:
    df = pd.read_csv(real_soil_csv)
    col_map = resolve_channel_columns(df, source_name=str(real_soil_csv))
    if "origin" not in df.columns:
        raise KeyError(
            f"Missing required column 'origin' in {real_soil_csv}. "
            f"Actual headers seen: {list(df.columns)}"
        )

    records: list[dict[str, Any]] = []
    for origin_val, grp in df.groupby("origin", sort=True):
        origin = str(origin_val).strip()
        label = _UNSEEN_REAL_CSV_ORIGIN_LABELS.get(origin)
        if label is None:
            continue

        moist_all = pd.to_numeric(grp[col_map["moisture"]], errors="coerce").to_numpy(dtype=np.float64)
        temp_all = pd.to_numeric(grp[col_map["temperature"]], errors="coerce").to_numpy(dtype=np.float64)
        ec_all = pd.to_numeric(grp[col_map["ec_us"]], errors="coerce").to_numpy(dtype=np.float64)
        ph_all = pd.to_numeric(grp[col_map["ph_raw"]], errors="coerce").to_numpy(dtype=np.float64)

        origin_slug = _slugify(origin)
        # Keep one group_id per origin/site to prevent intra-series leakage across splits.
        group_id = f"real_csv_{origin_slug}"
        n = len(grp)
        for start in range(0, n, window_size):
            end = min(start + window_size, n)
            feats = _extract_features_from_arrays(
                moist_all[start:end],
                temp_all[start:end],
                ec_all[start:end],
                ph_all[start:end],
                end - start,
            )
            feats.update(
                {
                    "label": label,
                    "source": f"esp32_real_csv_{origin_slug}",
                    "group_id": group_id,
                    "environment": origin,
                    "is_single_sample_fallback": bool((end - start) == 1),
                }
            )
            records.append(feats)
    return records


def parse_esp32_raw_batches(
    excel_path: Path,
    real_soil_csv: Path | None = None,
    window_size: int = 10,
) -> pd.DataFrame:
    """Parse ESP32 calibration batches grouped strictly by (environment, median_id)."""
    if window_size <= 0:
        raise ValueError(f"window_size must be positive, got {window_size}")

    excel_path = Path(excel_path)
    df = pd.read_excel(excel_path, sheet_name="Du_lieu_tho")
    col_map = resolve_channel_columns(df, source_name=str(excel_path))

    required_meta = ("Môi trường đo", "Thuộc ID Trung vị", "Lượt đo (Epoch)")
    missing_meta = [c for c in required_meta if c not in df.columns]
    if missing_meta:
        raise KeyError(
            f"Missing required ESP32 metadata column(s) {missing_meta} in {excel_path}. "
            f"Actual headers seen: {list(df.columns)}"
        )

    work = df.copy()
    work["_env_clean"] = work["Môi trường đo"].astype(str).str.strip()
    batch_keys: list[str] = []
    for med_val, epoch_val in zip(work["Thuộc ID Trung vị"], work["Lượt đo (Epoch)"]):
        if pd.notna(med_val):
            batch_keys.append(f"med_{_format_id_token(med_val)}")
        else:
            epoch_token = _format_id_token(epoch_val) if pd.notna(epoch_val) else "unknown"
            batch_keys.append(f"nan_epoch_{epoch_token}")
    work["_batch_key"] = batch_keys

    sort_cols = [c for c in ("Thời gian đo (UTC)", "ID thô") if c in work.columns]

    records: list[dict[str, Any]] = []
    for (env, batch_key), grp in work.groupby(["_env_clean", "_batch_key"], sort=True):
        if sort_cols:
            grp = grp.sort_values(sort_cols, kind="mergesort")

        label = _map_esp32_environment_to_label(env)
        moist = pd.to_numeric(grp[col_map["moisture"]], errors="coerce").to_numpy(dtype=np.float64)
        temp = pd.to_numeric(grp[col_map["temperature"]], errors="coerce").to_numpy(dtype=np.float64)
        ec = pd.to_numeric(grp[col_map["ec_us"]], errors="coerce").to_numpy(dtype=np.float64)
        ph = pd.to_numeric(grp[col_map["ph_raw"]], errors="coerce").to_numpy(dtype=np.float64)

        feats = _extract_features_from_arrays(moist, temp, ec, ph, len(grp))
        feats.update(
            {
                "label": label,
                "source": "esp32_calibration_du_lieu_tho",
                "group_id": f"esp32_{_slugify(env)}_{batch_key}",
                "environment": env,
                "is_single_sample_fallback": bool(len(grp) == 1),
            }
        )
        records.append(feats)

    if real_soil_csv is not None and Path(real_soil_csv).exists():
        records.extend(_parse_real_soil_csv(Path(real_soil_csv), window_size=window_size))

    out_cols = BATCH_FEATURE_COLS + META_COLS
    if not records:
        return pd.DataFrame(columns=out_cols)
    return pd.DataFrame(records)[out_cols]


def _find_time_column(df: pd.DataFrame) -> str | None:
    for col in _TIME_COL_CANDIDATES:
        if col in df.columns:
            return col
    return None


def _parse_time_series(series: pd.Series) -> pd.Series:
    parsed = pd.to_datetime(series, errors="coerce")
    if not parsed.notna().any():
        parsed = pd.to_datetime(series, errors="coerce", utc=True)
    return parsed


def _sort_by_time_if_present(df: pd.DataFrame) -> pd.DataFrame:
    time_col = _find_time_column(df)
    if time_col is None:
        return df.reset_index(drop=True)

    parsed = _parse_time_series(df[time_col])
    if parsed.notna().any():
        order = parsed.sort_values(kind="mergesort", na_position="last").index
        return df.loc[order].reset_index(drop=True)
    return df.sort_values(time_col, kind="mergesort", na_position="last").reset_index(drop=True)


def _normalize_time_keys(df: pd.DataFrame) -> list[str] | None:
    time_col = _find_time_column(df)
    if time_col is None:
        return None
    series = df[time_col]
    parsed = _parse_time_series(series)
    out: list[str] = []
    for raw_val, dt_val in zip(series, parsed):
        if pd.notna(dt_val):
            out.append(dt_val.isoformat())
        else:
            out.append(str(raw_val).strip())
    return out


def _iter_window_slices(n_rows: int, window_size: int) -> list[tuple[int, int]]:
    if n_rows <= 0:
        return []
    if n_rows < window_size:
        return [(0, n_rows)]
    return [(s, s + window_size) for s in range(0, n_rows - window_size + 1, window_size)]


def _parse_irrigation_iot_dir(
    irrigation_dir: Path,
    window_size: int,
) -> list[dict[str, Any]]:
    if not irrigation_dir.exists():
        return []

    zone_csvs = sorted(irrigation_dir.glob("dataset_zone_*.csv"))
    if not zone_csvs:
        return []

    zone_pattern = re.compile(r"^dataset_zone_(.+?)(_preprocessed)?\.csv$", re.IGNORECASE)
    preprocessed_files: dict[str, Path] = {}
    raw_files: dict[str, Path] = {}

    for csv_path in zone_csvs:
        match = zone_pattern.match(csv_path.name)
        if not match:
            continue
        zone_id = _slugify(match.group(1))
        if match.group(2):
            preprocessed_files[zone_id] = csv_path
        else:
            raw_files[zone_id] = csv_path

    records: list[dict[str, Any]] = []
    preprocessed_ts_by_zone: dict[str, set[str]] = {}
    emitted_sigs_by_zone: dict[str, set[tuple[float, ...]]] = {}

    for zone_id, csv_path in sorted(preprocessed_files.items()):
        df = pd.read_csv(csv_path)
        col_map = resolve_channel_columns(df, source_name=str(csv_path))
        df = _sort_by_time_if_present(df)
        time_keys = _normalize_time_keys(df)

        moist_all = pd.to_numeric(df[col_map["moisture"]], errors="coerce").to_numpy(dtype=np.float64)
        temp_all = pd.to_numeric(df[col_map["temperature"]], errors="coerce").to_numpy(dtype=np.float64)
        ec_all = pd.to_numeric(df[col_map["ec_us"]], errors="coerce").to_numpy(dtype=np.float64)
        ph_all = pd.to_numeric(df[col_map["ph_raw"]], errors="coerce").to_numpy(dtype=np.float64)

        group_id = f"c837v6p8ph_zone{zone_id}"
        covered_ts = preprocessed_ts_by_zone.setdefault(zone_id, set())
        emitted_sigs = emitted_sigs_by_zone.setdefault(zone_id, set())

        for start, end in _iter_window_slices(len(df), window_size):
            m = moist_all[start:end]
            t = temp_all[start:end]
            e = ec_all[start:end]
            p = ph_all[start:end]

            if not (np.any(np.isfinite(m)) and np.any(np.isfinite(t)) and np.any(np.isfinite(e)) and np.any(np.isfinite(p))):
                continue

            feats = _extract_features_from_arrays(m, t, e, p, end - start)
            has_missing = bool(
                np.any(~np.isfinite(m))
                or np.any(~np.isfinite(t))
                or np.any(~np.isfinite(e))
                or np.any(~np.isfinite(p))
            )
            has_error_code = _has_out_of_range_spike(m, e, p)
            is_flat = _is_flatline(feats)
            is_water_sat = bool(feats["moisture_med"] >= 98.0 and feats["ec_med"] <= 50.0)

            if has_error_code or is_flat or has_missing:
                label = "DRIFT_OR_STUCK_SENSOR"
            elif is_water_sat:
                label = "WATER_OR_FAULT"
            elif _is_physically_valid_soil(feats):
                label = "VALID_SOIL"
            else:
                continue

            sig = _feature_signature(feats)
            emitted_sigs.add(sig)
            if time_keys is not None:
                covered_ts.update(time_keys[start:end])

            feats.update(
                {
                    "label": label,
                    "source": "mendeley_irrigation_iot_preprocessed",
                    "group_id": group_id,
                    "environment": f"zone_{zone_id}_preprocessed",
                    "is_single_sample_fallback": bool((end - start) == 1),
                }
            )
            records.append(feats)

    for zone_id, csv_path in sorted(raw_files.items()):
        df = pd.read_csv(csv_path)
        col_map = resolve_channel_columns(df, source_name=str(csv_path))
        df = _sort_by_time_if_present(df)
        time_keys = _normalize_time_keys(df)

        moist_all = pd.to_numeric(df[col_map["moisture"]], errors="coerce").to_numpy(dtype=np.float64)
        temp_all = pd.to_numeric(df[col_map["temperature"]], errors="coerce").to_numpy(dtype=np.float64)
        ec_all = pd.to_numeric(df[col_map["ec_us"]], errors="coerce").to_numpy(dtype=np.float64)
        ph_all = pd.to_numeric(df[col_map["ph_raw"]], errors="coerce").to_numpy(dtype=np.float64)

        has_preprocessed = zone_id in preprocessed_files
        covered_ts = preprocessed_ts_by_zone.get(zone_id, set())
        emitted_sigs = emitted_sigs_by_zone.setdefault(zone_id, set())
        group_id = f"c837v6p8ph_zone{zone_id}"

        for start, end in _iter_window_slices(len(df), window_size):
            m = moist_all[start:end]
            t = temp_all[start:end]
            e = ec_all[start:end]
            p = ph_all[start:end]

            # Require at least 1 finite observation on each sensor channel
            if not (np.any(np.isfinite(m)) and np.any(np.isfinite(t)) and np.any(np.isfinite(e)) and np.any(np.isfinite(p))):
                continue

            feats = _extract_features_from_arrays(m, t, e, p, end - start)
            sig = _feature_signature(feats)
            if sig in emitted_sigs:
                continue

            has_missing = bool(
                np.any(~np.isfinite(m))
                or np.any(~np.isfinite(t))
                or np.any(~np.isfinite(e))
                or np.any(~np.isfinite(p))
            )
            has_spike = _has_out_of_range_spike(m, e, p)
            is_flat = _is_flatline(feats)
            is_water_sat = bool(feats["moisture_med"] >= 98.0 and feats["ec_med"] <= 50.0)

            overlaps_preprocessed = bool(
                time_keys is not None
                and covered_ts
                and any(tk in covered_ts for tk in time_keys[start:end])
            )
            if overlaps_preprocessed and not (has_missing or has_spike):
                continue

            if has_missing or has_spike or is_flat:
                label = "DRIFT_OR_STUCK_SENSOR"
            elif is_water_sat:
                label = "WATER_OR_FAULT"
            elif not has_preprocessed and _is_physically_valid_soil(feats):
                label = "VALID_SOIL"
            else:
                continue

            emitted_sigs.add(sig)
            feats.update(
                {
                    "label": label,
                    "source": "mendeley_irrigation_iot_raw",
                    "group_id": group_id,
                    "environment": f"zone_{zone_id}_raw",
                    "is_single_sample_fallback": bool((end - start) == 1),
                }
            )
            records.append(feats)

    return records


def _read_excel_preferred_sheet(path: Path, preferred_sheet: str) -> pd.DataFrame:
    with pd.ExcelFile(path) as xl:
        sheet = preferred_sheet if preferred_sheet in xl.sheet_names else xl.sheet_names[0]
        return xl.parse(sheet)


def _parse_sqi_dir(sqi_dir: Path, window_size: int) -> list[dict[str, Any]]:
    if not sqi_dir.exists():
        return []

    raw_path = sqi_dir / "Raw_Soil_Dataset.xlsx"
    clean_path = sqi_dir / "Soil_Dataset.xlsx"
    if not raw_path.exists() and not clean_path.exists():
        return []

    records: list[dict[str, Any]] = []
    emitted_sigs_by_group: dict[str, set[tuple[float, ...]]] = {}
    has_clean_file = clean_path.exists()

    if has_clean_file:
        clean_df = _read_excel_preferred_sheet(clean_path, "Soil_Dataset")
        clean_col_map = resolve_channel_columns(clean_df, source_name=str(clean_path))
        if "Description" not in clean_df.columns:
            raise KeyError(
                f"Missing required column 'Description' in {clean_path}. "
                f"Actual headers seen: {list(clean_df.columns)}"
            )

        clean_df = clean_df.copy()
        clean_df["_desc_norm"] = clean_df["Description"].astype(str).str.strip()

        for desc, grp in clean_df.groupby("_desc_norm", sort=True):
            grp = _sort_by_time_if_present(grp)
            moist_all = pd.to_numeric(grp[clean_col_map["moisture"]], errors="coerce").to_numpy(dtype=np.float64)
            temp_all = pd.to_numeric(grp[clean_col_map["temperature"]], errors="coerce").to_numpy(dtype=np.float64)
            ec_all = pd.to_numeric(grp[clean_col_map["ec_us"]], errors="coerce").to_numpy(dtype=np.float64)
            ph_all = pd.to_numeric(grp[clean_col_map["ph_raw"]], errors="coerce").to_numpy(dtype=np.float64)

            site_slug = _slugify(desc)
            group_id = f"7njd2t444k_{site_slug}"
            emitted_sigs = emitted_sigs_by_group.setdefault(group_id, set())

            for start, end in _iter_window_slices(len(grp), window_size):
                m = moist_all[start:end]
                t = temp_all[start:end]
                e = ec_all[start:end]
                p = ph_all[start:end]

                has_missing = bool(
                    np.any(~np.isfinite(m))
                    or np.any(~np.isfinite(t))
                    or np.any(~np.isfinite(e))
                    or np.any(~np.isfinite(p))
                )
                if has_missing or _has_out_of_range_spike(m, e, p) or _has_zero_dropout(m, e):
                    continue

                feats = _extract_features_from_arrays(m, t, e, p, end - start)
                if not _is_physically_valid_soil(feats):
                    continue

                emitted_sigs.add(_feature_signature(feats))
                feats.update(
                    {
                        "label": "VALID_SOIL",
                        "source": "mendeley_soil_sqi_clean",
                        "group_id": group_id,
                        "environment": desc,
                        "is_single_sample_fallback": bool((end - start) == 1),
                    }
                )
                records.append(feats)

    if raw_path.exists():
        raw_df = _read_excel_preferred_sheet(raw_path, "Sheet1")
        raw_col_map = resolve_channel_columns(raw_df, source_name=str(raw_path))
        if "Description" not in raw_df.columns:
            raise KeyError(
                f"Missing required column 'Description' in {raw_path}. "
                f"Actual headers seen: {list(raw_df.columns)}"
            )

        raw_df = raw_df.copy()
        raw_df["_desc_norm"] = raw_df["Description"].astype(str).str.strip()

        for desc, grp in raw_df.groupby("_desc_norm", sort=True):
            grp = _sort_by_time_if_present(grp)
            moist_all = pd.to_numeric(grp[raw_col_map["moisture"]], errors="coerce").to_numpy(dtype=np.float64)
            temp_all = pd.to_numeric(grp[raw_col_map["temperature"]], errors="coerce").to_numpy(dtype=np.float64)
            ec_all = pd.to_numeric(grp[raw_col_map["ec_us"]], errors="coerce").to_numpy(dtype=np.float64)
            ph_all = pd.to_numeric(grp[raw_col_map["ph_raw"]], errors="coerce").to_numpy(dtype=np.float64)

            site_slug = _slugify(desc)
            group_id = f"7njd2t444k_{site_slug}"
            emitted_sigs = emitted_sigs_by_group.setdefault(group_id, set())

            for start, end in _iter_window_slices(len(grp), window_size):
                m = moist_all[start:end]
                t = temp_all[start:end]
                e = ec_all[start:end]
                p = ph_all[start:end]

                if not (np.any(np.isfinite(m)) and np.any(np.isfinite(t)) and np.any(np.isfinite(e)) and np.any(np.isfinite(p))):
                    continue

                feats = _extract_features_from_arrays(m, t, e, p, end - start)
                sig = _feature_signature(feats)
                if sig in emitted_sigs:
                    continue

                has_missing = bool(
                    np.any(~np.isfinite(m))
                    or np.any(~np.isfinite(t))
                    or np.any(~np.isfinite(e))
                    or np.any(~np.isfinite(p))
                )
                has_spike = _has_out_of_range_spike(m, e, p)
                has_zero_drop = _has_zero_dropout(m, e)
                is_flat = _is_flatline(feats)

                # Tag raw SQI windows as faults ONLY for genuine 4-channel anomalies
                # (not rows dropped in Soil_Dataset.xlsx solely due to N/P/K/Fertility).
                if has_missing or has_spike or has_zero_drop or is_flat:
                    label = "DRIFT_OR_STUCK_SENSOR"
                elif not has_clean_file and _is_physically_valid_soil(feats):
                    label = "VALID_SOIL"
                else:
                    continue

                emitted_sigs.add(sig)
                feats.update(
                    {
                        "label": label,
                        "source": "mendeley_soil_sqi_raw",
                        "group_id": group_id,
                        "environment": desc,
                        "is_single_sample_fallback": bool((end - start) == 1),
                    }
                )
                records.append(feats)

    return records


def _parse_esp32_extra_csvs(
    csv_paths: tuple[Path, ...],
    window_size: int = 10,
) -> list[dict[str, Any]]:
    """Extract non-overlapping real ESP32 IN_AIR and WATER_OR_FAULT batches grouped by session cluster."""
    frames: list[pd.DataFrame] = []
    for path in csv_paths:
        p = Path(path)
        if not p.is_file():
            continue
        df = pd.read_csv(p)
        col_map = resolve_channel_columns(df, source_name=str(p))
        if "origin" not in df.columns:
            continue
        sub = df[df["origin"].astype(str).str.strip().isin(_EXTRA_ESP32_CSV_ORIGIN_LABELS)].copy()
        if sub.empty:
            continue
        sub = pd.DataFrame(
            {
                "moisture": pd.to_numeric(sub[col_map["moisture"]], errors="coerce"),
                "temperature": pd.to_numeric(sub[col_map["temperature"]], errors="coerce"),
                "ec_us": pd.to_numeric(sub[col_map["ec_us"]], errors="coerce"),
                "ph_raw": pd.to_numeric(sub[col_map["ph_raw"]], errors="coerce"),
                "origin": sub["origin"].astype(str).str.strip(),
            }
        )
        frames.append(sub)

    if not frames:
        return []

    pooled = pd.concat(frames, ignore_index=True)
    records: list[dict[str, Any]] = []

    for origin, orig_df in pooled.groupby("origin", sort=True):
        label = _EXTRA_ESP32_CSV_ORIGIN_LABELS[str(origin)]
        origin_slug = _slugify(str(origin))
        work = orig_df.copy()

        # Assign deterministic physical session cluster IDs so repeated readings from
        # the same measurement cup / air-test session stay strictly in one group_id.
        cluster_keys: list[str] = []
        for m, t, e, ph in zip(
            work["moisture"].to_numpy(dtype=np.float64),
            work["temperature"].to_numpy(dtype=np.float64),
            work["ec_us"].to_numpy(dtype=np.float64),
            work["ph_raw"].to_numpy(dtype=np.float64),
        ):
            if label == "IN_AIR":
                t_bin = int(round(t)) if np.isfinite(t) else -999
                ph_bin = int(round(ph * 2.0)) if np.isfinite(ph) else -999
                cluster_keys.append(f"t{t_bin}_ph{ph_bin}")
            else:
                is_hw_fault = int(
                    (np.isfinite(t) and t <= -20.0)
                    or (np.isfinite(e) and e >= 15000.0)
                    or (np.isfinite(ph) and ph >= 13.5)
                )
                if is_hw_fault:
                    cluster_keys.append("hw_fault")
                else:
                    t_bin = int(round(t)) if np.isfinite(t) else -999
                    ec_bin = int(round(e / 50.0)) if np.isfinite(e) else -999
                    ph_bin = int(round(ph)) if np.isfinite(ph) else -999
                    cluster_keys.append(f"cup_t{t_bin}_ec{ec_bin}_ph{ph_bin}")

        work["_cluster"] = cluster_keys
        for cluster_key, grp in work.groupby("_cluster", sort=True):
            moist_all = grp["moisture"].to_numpy(dtype=np.float64)
            temp_all = grp["temperature"].to_numpy(dtype=np.float64)
            ec_all = grp["ec_us"].to_numpy(dtype=np.float64)
            ph_all = grp["ph_raw"].to_numpy(dtype=np.float64)
            group_id = f"esp32_extra_{origin_slug}_{cluster_key}"

            n = len(grp)
            for start in range(0, n, window_size):
                end = min(start + window_size, n)
                # Drop tiny 1-2 row trailing shards when full windows already exist in this cluster
                if start > 0 and (end - start) < 3:
                    continue
                feats = _extract_features_from_arrays(
                    moist_all[start:end],
                    temp_all[start:end],
                    ec_all[start:end],
                    ph_all[start:end],
                    end - start,
                )
                feats.update(
                    {
                        "label": label,
                        "source": f"esp32_extra_{origin_slug}",
                        "group_id": group_id,
                        "environment": str(origin),
                        "is_single_sample_fallback": bool((end - start) == 1),
                    }
                )
                records.append(feats)
    return records


def _parse_lsacroft_7in1_dir(lsacroft_dir: Path, window_size: int = 10) -> list[dict[str, Any]]:
    """Parse Mendeley 3wzp9nz3fh (LSACROFT Ghana 7-in-1 RS485 soil probe) grouped by Plot_ID."""
    if not lsacroft_dir.exists() or not lsacroft_dir.is_dir():
        return []

    soil_file = next(
        (p for p in sorted(lsacroft_dir.iterdir()) if p.is_file() and p.name.lower() == "2_soil_data.xlsx"),
        None,
    )
    if soil_file is None:
        return []

    with pd.ExcelFile(soil_file) as xl:
        sheet = "2_Soil_Data" if "2_Soil_Data" in xl.sheet_names else xl.sheet_names[0]
        raw_preview = xl.parse(sheet, header=None, nrows=10)
        header_row = 0
        for idx in range(len(raw_preview)):
            row_vals = {str(v).strip() for v in raw_preview.iloc[idx].tolist() if pd.notna(v)}
            if "Moisture_%" in row_vals or "Plot_ID" in row_vals:
                header_row = idx
                break
        df = xl.parse(sheet, header=header_row)

    df = df.dropna(how="all").reset_index(drop=True)
    col_map = resolve_channel_columns(df, source_name=str(soil_file))

    plot_col = "Plot_ID" if "Plot_ID" in df.columns else None
    groups = (
        df.groupby(plot_col, sort=True)
        if plot_col is not None
        else [("plot_default", df)]
    )

    records: list[dict[str, Any]] = []
    for plot_val, grp in groups:
        plot_str = str(plot_val).strip()
        plot_slug = _slugify(plot_str)
        group_id = f"3wzp9nz3fh_plot_{plot_slug}"

        sub = grp.copy()
        sort_cols = [c for c in ("Week_No", "Data_TimeStamp", "Reading_ID") if c in sub.columns]
        if sort_cols:
            sub = sub.sort_values(sort_cols, kind="mergesort", na_position="last").reset_index(drop=True)

        moist_all = pd.to_numeric(sub[col_map["moisture"]], errors="coerce").to_numpy(dtype=np.float64)
        temp_all = pd.to_numeric(sub[col_map["temperature"]], errors="coerce").to_numpy(dtype=np.float64)
        ec_all = pd.to_numeric(sub[col_map["ec_us"]], errors="coerce").to_numpy(dtype=np.float64)
        ph_all = pd.to_numeric(sub[col_map["ph_raw"]], errors="coerce").to_numpy(dtype=np.float64)

        n = len(sub)
        for start in range(0, n, window_size):
            end = min(start + window_size, n)
            if (end - start) < min(window_size, 3):
                continue
            m = moist_all[start:end]
            t = temp_all[start:end]
            e = ec_all[start:end]
            p = ph_all[start:end]
            if not (
                np.any(np.isfinite(m))
                and np.any(np.isfinite(t))
                and np.any(np.isfinite(e))
                and np.any(np.isfinite(p))
            ):
                continue

            feats = _extract_features_from_arrays(m, t, e, p, end - start)
            has_missing = bool(
                np.any(~np.isfinite(m))
                or np.any(~np.isfinite(t))
                or np.any(~np.isfinite(e))
                or np.any(~np.isfinite(p))
            )
            has_spike = _has_out_of_range_spike(m, e, p)
            has_zero_drop = _has_zero_dropout(m, e)
            is_flat = _is_flatline(feats)

            if has_missing or has_spike or has_zero_drop or is_flat:
                label = "DRIFT_OR_STUCK_SENSOR"
            elif _is_physically_valid_soil(feats):
                label = "VALID_SOIL"
            else:
                continue

            feats.update(
                {
                    "label": label,
                    "source": "mendeley_lsacroft_7in1",
                    "group_id": group_id,
                    "environment": plot_str,
                    "is_single_sample_fallback": bool((end - start) == 1),
                }
            )
            records.append(feats)

    return records


def parse_mendeley_iot_windows(
    irrigation_dir: Path | None,
    sqi_dir: Path | None,
    window_size: int = 10,
    lsacroft_dir: Path | None = None,
) -> pd.DataFrame:
    """Parse Mendeley irrigation_iot (c837v6p8ph), soil_sensor_sqi (7njd2t444k), and lsacroft_7in1 (3wzp9nz3fh)."""
    if window_size <= 0:
        raise ValueError(f"window_size must be positive, got {window_size}")

    records: list[dict[str, Any]] = []
    if irrigation_dir is not None:
        records.extend(_parse_irrigation_iot_dir(Path(irrigation_dir), window_size=window_size))
    if sqi_dir is not None:
        records.extend(_parse_sqi_dir(Path(sqi_dir), window_size=window_size))
    if lsacroft_dir is not None:
        records.extend(_parse_lsacroft_7in1_dir(Path(lsacroft_dir), window_size=window_size))

    out_cols = BATCH_FEATURE_COLS + META_COLS
    if not records:
        return pd.DataFrame(columns=out_cols)
    return pd.DataFrame(records)[out_cols]


def _split_groups_stratified(
    df: pd.DataFrame,
    ratios: tuple[float, float, float] = (0.70, 0.10, 0.20),
    seed: int = 42,
) -> tuple[pd.Series, bool]:
    """Assign train/val/test strictly by group_id with zero overlap and per-label balance."""
    if len(ratios) != 3 or any(r < 0.0 or not np.isfinite(r) for r in ratios):
        raise ValueError(f"ratios must be 3 non-negative finite floats, got {ratios}")
    if not np.isclose(sum(ratios), 1.0, atol=1e-6):
        raise ValueError(f"ratios must sum to 1.0, got {ratios}")

    active_splits = [name for name, r in zip(SPLIT_NAMES, ratios) if r > 0.0]
    ratio_map = {name: float(r) for name, r in zip(SPLIT_NAMES, ratios)}

    label_totals = df["label"].value_counts().to_dict()
    group_sizes = df.groupby("group_id").size().to_dict()

    buckets: dict[str, list[str]] = {}
    for gid, grp in df.groupby("group_id", sort=True):
        labels_in_group = sorted(
            grp["label"].unique(),
            key=lambda lbl: (label_totals[lbl], str(lbl)),
        )
        bucket_label = str(labels_in_group[0])
        buckets.setdefault(bucket_label, []).append(str(gid))

    rng = np.random.default_rng(seed)
    group_to_split: dict[str, str] = {}

    ordered_buckets = sorted(buckets.keys(), key=lambda lbl: (label_totals.get(lbl, 0), lbl))
    for bucket_label in ordered_buckets:
        gids = buckets[bucket_label]
        order = rng.permutation(len(gids))
        shuffled = [gids[int(i)] for i in order]

        bucket_rows = sum(group_sizes[g] for g in shuffled)
        target_rows = {s: ratio_map[s] * bucket_rows for s in active_splits}
        current_rows = {s: 0 for s in active_splits}

        if len(shuffled) >= len(active_splits):
            eval_splits = [s for s in ("val", "test") if s in active_splits]
            remaining = list(shuffled)
            if "train" in active_splits:
                g_train = remaining.pop(0)
                group_to_split[g_train] = "train"
                current_rows["train"] += group_sizes[g_train]
            for ev in eval_splits:
                best_idx = min(
                    range(len(remaining)),
                    key=lambda idx: abs((current_rows[ev] + group_sizes[remaining[idx]]) - target_rows[ev]),
                )
                g_ev = remaining.pop(best_idx)
                group_to_split[g_ev] = ev
                current_rows[ev] += group_sizes[g_ev]
        else:
            remaining = list(shuffled)

        for gid in remaining:
            best_split = max(
                active_splits,
                key=lambda s: (target_rows[s] - current_rows[s], ratio_map[s]),
            )
            group_to_split[gid] = best_split
            current_rows[best_split] += group_sizes[gid]

    splits = df["group_id"].map(group_to_split).rename("split")

    train_g = set(df.loc[splits == "train", "group_id"])
    val_g = set(df.loc[splits == "val", "group_id"])
    test_g = set(df.loc[splits == "test", "group_id"])
    zero_overlap = (
        len(train_g & val_g) == 0
        and len(train_g & test_g) == 0
        and len(val_g & test_g) == 0
    )
    return splits, zero_overlap


def _run_noise_robustness_audit(df: pd.DataFrame, seed: int = 42) -> dict[str, Any]:
    """Audit un-clamped realistic sensor drift perturbation across all 4 channels."""
    has_test = bool((df["split"] == "test").any()) if "split" in df.columns else False
    eval_df = df[df["split"] == "test"] if has_test else df
    evaluated_split = "test" if has_test else "all"
    n = len(eval_df)

    if n == 0:
        return {
            "evaluated_split": evaluated_split,
            "n_evaluated": 0,
            "n_saturated_moisture_rows": 0,
            "saturated_moisture_perturbed_fraction": None,
            "n_zero_ec_rows": 0,
            "zero_ec_perturbed_fraction": None,
            "clamped_to_sentinel": False,
            "channel_mean_abs_delta": {},
        }

    rng = np.random.default_rng(seed + 101)

    moist = eval_df["moisture_med"].to_numpy(dtype=np.float64)
    temp = eval_df["temp_med"].to_numpy(dtype=np.float64)
    ec = eval_df["ec_med"].to_numpy(dtype=np.float64)
    ph = eval_df["ph_med"].to_numpy(dtype=np.float64)

    # Un-clamped moisture perturbation: ±2.5% general; saturated [99.5, 100.5] perturbed strictly into [95, 99.95]
    sat_mask = (moist >= 99.5) & (moist <= 100.5)
    in_range_moist = (moist >= 0.0) & (moist < 99.5)
    moist_pert = moist + rng.uniform(-2.5, 2.5, size=n)
    if np.any(in_range_moist):
        moist_pert[in_range_moist] = np.clip(moist_pert[in_range_moist], 0.0, 100.0)
    if np.any(sat_mask):
        moist_pert[sat_mask] = np.clip(
            moist[sat_mask] - rng.uniform(0.05, 5.0, size=int(np.sum(sat_mask))),
            95.0,
            99.95,
        )

    # Un-clamped EC perturbation: ±10% relative; zero/near-zero EC [0, 0.5] gets [0.05, 3.0] uS/cm floor drift
    zero_ec_mask = (ec >= 0.0) & (ec <= 0.5)
    pos_ec_mask = ec > 0.5
    ec_pert = ec * (1.0 + rng.uniform(-0.10, 0.10, size=n))
    if np.any(pos_ec_mask):
        ec_pert[pos_ec_mask] = np.maximum(0.0, ec_pert[pos_ec_mask])
    if np.any(zero_ec_mask):
        ec_pert[zero_ec_mask] = rng.uniform(0.05, 3.0, size=int(np.sum(zero_ec_mask)))

    temp_pert = temp + rng.normal(0.0, 0.5, size=n)
    ph_pert = ph + rng.normal(0.0, 0.15, size=n)

    n_sat = int(np.sum(sat_mask))
    sat_frac = float(np.mean(moist_pert[sat_mask] < 99.99)) if n_sat > 0 else None
    n_zero_ec = int(np.sum(zero_ec_mask))
    zero_ec_frac = float(np.mean(ec_pert[zero_ec_mask] > 0.0)) if n_zero_ec > 0 else None

    sat_clamped = bool(n_sat > 0 and np.any(moist_pert[sat_mask] >= 99.99))
    zero_ec_clamped = bool(n_zero_ec > 0 and np.any(ec_pert[zero_ec_mask] <= 0.0))
    clamped_to_sentinel = bool(sat_clamped or zero_ec_clamped)

    return {
        "evaluated_split": evaluated_split,
        "n_evaluated": int(n),
        "n_saturated_moisture_rows": n_sat,
        "saturated_moisture_perturbed_fraction": sat_frac,
        "n_zero_ec_rows": n_zero_ec,
        "zero_ec_perturbed_fraction": zero_ec_frac,
        "clamped_to_sentinel": clamped_to_sentinel,
        "channel_mean_abs_delta": {
            "moisture_med": float(np.mean(np.abs(moist_pert - moist))),
            "temp_med": float(np.mean(np.abs(temp_pert - temp))),
            "ec_med": float(np.mean(np.abs(ec_pert - ec))),
            "ph_med": float(np.mean(np.abs(ph_pert - ph))),
        },
    }


def build_sensor_guard_dataset(
    mendeley_dir: Path,
    esp32_excel: Path | None,
    esp32_real_csv: Path | None,
    out_dir: Path,
    window_size: int = 10,
    seed: int = 42,
    ratios: tuple[float, float, float] = (0.70, 0.10, 0.20),
    include_irrigation_iot: bool = True,
    esp32_extra_csvs: tuple[Path, ...] | None = None,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Build the unified Sensor Guard batch dataset, split strictly by group_id, and emit audit."""
    mendeley_root = Path(mendeley_dir)
    frames: list[pd.DataFrame] = []

    mendeley_df = parse_mendeley_iot_windows(
        irrigation_dir=(mendeley_root / "irrigation_iot") if include_irrigation_iot else None,
        sqi_dir=mendeley_root / "soil_sensor_sqi",
        window_size=window_size,
        lsacroft_dir=mendeley_root / "lsacroft_7in1",
    )
    if len(mendeley_df) > 0:
        frames.append(mendeley_df)

    if esp32_excel is not None:
        esp32_df = parse_esp32_raw_batches(
            excel_path=Path(esp32_excel),
            real_soil_csv=Path(esp32_real_csv) if esp32_real_csv is not None else None,
            window_size=window_size,
        )
        if len(esp32_df) > 0:
            frames.append(esp32_df)
    elif esp32_real_csv is not None and Path(esp32_real_csv).exists():
        real_records = _parse_real_soil_csv(Path(esp32_real_csv), window_size=window_size)
        if real_records:
            frames.append(pd.DataFrame(real_records)[BATCH_FEATURE_COLS + META_COLS])

    if esp32_extra_csvs:
        extra_records = _parse_esp32_extra_csvs(
            tuple(Path(p) for p in esp32_extra_csvs),
            window_size=window_size,
        )
        if extra_records:
            frames.append(pd.DataFrame(extra_records)[BATCH_FEATURE_COLS + META_COLS])

    if not frames:
        raise ValueError("No Sensor Guard windows were extracted from any provided input source.")

    df = pd.concat(frames, ignore_index=True)

    for col in BATCH_FEATURE_COLS:
        vals = pd.to_numeric(df[col], errors="coerce").to_numpy(dtype=np.float64)
        if not np.all(np.isfinite(vals)):
            raise ValueError(f"Non-finite feature value detected in column '{col}'")
        df[col] = vals

    splits, zero_group_overlap = _split_groups_stratified(df, ratios=ratios, seed=seed)
    if not zero_group_overlap:
        raise RuntimeError("Group leakage detected across train/val/test splits!")
    df["split"] = splits

    noise_audit = _run_noise_robustness_audit(df, seed=seed)

    split_counts = {s: int((df["split"] == s).sum()) for s in SPLIT_NAMES}
    group_counts_by_split = {
        s: int(df.loc[df["split"] == s, "group_id"].nunique()) for s in SPLIT_NAMES
    }
    label_counts = {str(k): int(v) for k, v in df["label"].value_counts().items()}
    label_counts_by_split = {
        s: {str(k): int(v) for k, v in df.loc[df["split"] == s, "label"].value_counts().items()}
        for s in SPLIT_NAMES
    }
    source_counts = {str(k): int(v) for k, v in df["source"].value_counts().items()}

    audit: dict[str, Any] = {
        "seed": int(seed),
        "window_size": int(window_size),
        "ratios": [float(r) for r in ratios],
        "feature_cols": list(BATCH_FEATURE_COLS),
        "n_rows_total": int(len(df)),
        "n_groups_total": int(df["group_id"].nunique()),
        "split_counts": split_counts,
        "group_counts_by_split": group_counts_by_split,
        "zero_group_overlap": bool(zero_group_overlap),
        "label_counts": label_counts,
        "label_counts_by_split": label_counts_by_split,
        "source_counts": source_counts,
        "single_sample_fallback_count": int(df["is_single_sample_fallback"].sum()),
        "noise_robustness_audit": noise_audit,
    }

    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    df.to_csv(out_path / "sensor_guard_batch_dataset.csv", index=False)
    (out_path / "sensor_guard_audit.json").write_text(
        json.dumps(audit, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return df, audit
