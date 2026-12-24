from __future__ import annotations

import math
import time
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import requests

GBIF_API_BASE = "https://api.gbif.org/v1"
EXCLUDED_BASIS = {"FOSSIL_SPECIMEN"}

_OUTPUT_COLS = [
    "crop_id",
    "gbif_id",
    "lon",
    "lat",
    "cell_lon",
    "cell_lat",
    "country",
    "year",
    "basis_of_record",
]
_PAGE_LIMIT = 300
_POLITE_DELAY_S = 0.15


def resolve_taxon_key(
    scientific_name: str,
    session: requests.Session | None = None,
    synonyms: list[str] | None = None,
) -> int | None:
    """Resolve a GBIF taxon usageKey via /v1/species/match with synonym fallback."""
    candidates = [name for name in [scientific_name, *(synonyms or [])] if name]
    if not candidates:
        return None

    owns_session = session is None
    sess = session if session is not None else requests.Session()
    try:
        for name in candidates:
            resp = sess.get(
                f"{GBIF_API_BASE}/species/match",
                params={"name": name},
                timeout=30.0,
            )
            resp.raise_for_status()
            payload = resp.json()
            if payload.get("matchType") != "NONE" and payload.get("usageKey") is not None:
                return int(payload["usageKey"])
        return None
    finally:
        if owns_session:
            sess.close()


def snap_to_grid(values: np.ndarray, grid_deg: float = 0.05) -> np.ndarray:
    """Snap coordinates cleanly to grid_deg cell centers."""
    arr = np.asarray(values, dtype=np.float64)
    return np.round(np.floor(arr / grid_deg) * grid_deg + grid_deg / 2.0, 4)


def _safe_float(val: Any) -> float | None:
    if val is None:
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def fetch_gbif_occurrences(
    crops_cfg: list[dict[str, Any]],
    bbox: tuple[float, float, float, float],
    out_csv: Path,
    max_per_crop: int = 1500,
    grid_deg: float = 0.05,
    max_uncertainty_m: float = 10000.0,
    overwrite: bool = False,
) -> pd.DataFrame:
    """Fetch, filter, and spatially thin GBIF occurrences for crops configured with GBIF labels."""
    out_csv = Path(out_csv)
    if out_csv.exists() and not overwrite:
        return pd.read_csv(out_csv)

    gbif_crops = [
        entry for entry in crops_cfg if entry.get("label_strategy") in {"gbif", "both"}
    ]
    min_lon, min_lat, max_lon, max_lat = bbox
    records: list[dict[str, Any]] = []

    if gbif_crops:
        session = requests.Session()
        try:
            for entry in gbif_crops:
                crop_id = str(entry["crop_id"])
                taxon_key = resolve_taxon_key(
                    str(entry["scientific_name"]),
                    session=session,
                    synonyms=entry.get("gbif_synonyms"),
                )
                if taxon_key is None:
                    continue

                offset = 0
                while offset < max_per_crop:
                    limit = min(_PAGE_LIMIT, max_per_crop - offset)
                    resp = session.get(
                        f"{GBIF_API_BASE}/occurrence/search",
                        params={
                            "taxonKey": taxon_key,
                            "hasCoordinate": "true",
                            "hasGeospatialIssue": "false",
                            "decimalLatitude": f"{min_lat},{max_lat}",
                            "decimalLongitude": f"{min_lon},{max_lon}",
                            "limit": limit,
                            "offset": offset,
                        },
                        timeout=30.0,
                    )
                    resp.raise_for_status()
                    payload = resp.json()
                    page_results = payload.get("results") or []
                    if not page_results:
                        break

                    for rec in page_results:
                        basis = str(rec.get("basisOfRecord") or "")
                        if basis in EXCLUDED_BASIS:
                            continue

                        lon = _safe_float(rec.get("decimalLongitude"))
                        lat = _safe_float(rec.get("decimalLatitude"))
                        if lon is None or lat is None:
                            continue

                        unc_raw = rec.get("coordinateUncertaintyInMeters")
                        unc_val = _safe_float(unc_raw)
                        if unc_raw is not None and unc_val is not None and unc_val > max_uncertainty_m:
                            continue

                        year_raw = rec.get("year")
                        year_val = int(year_raw) if year_raw is not None else None
                        records.append(
                            {
                                "crop_id": crop_id,
                                "gbif_id": rec.get("key"),
                                "lon": lon,
                                "lat": lat,
                                "country": rec.get("countryCode") or rec.get("country"),
                                "year": year_val,
                                "basis_of_record": basis,
                                "_uncertainty": unc_val if unc_val is not None else float("inf"),
                                "_year_sort": year_val if year_val is not None else -1,
                            }
                        )

                    offset += len(page_results)
                    if payload.get("endOfRecords") or len(page_results) < limit:
                        break
                    time.sleep(_POLITE_DELAY_S)
        finally:
            session.close()

    if not records:
        df = pd.DataFrame(columns=_OUTPUT_COLS)
    else:
        raw_df = pd.DataFrame(records)
        raw_df["cell_lon"] = snap_to_grid(raw_df["lon"].to_numpy(), grid_deg=grid_deg)
        raw_df["cell_lat"] = snap_to_grid(raw_df["lat"].to_numpy(), grid_deg=grid_deg)
        raw_df = raw_df.sort_values(
            by=["crop_id", "cell_lon", "cell_lat", "_uncertainty", "_year_sort", "gbif_id"],
            ascending=[True, True, True, True, False, True],
            kind="mergesort",
        )
        thinned = raw_df.drop_duplicates(
            subset=["crop_id", "cell_lon", "cell_lat"], keep="first"
        )
        df = thinned[_OUTPUT_COLS].reset_index(drop=True)

    out_csv.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(out_csv, index=False)
    return df
