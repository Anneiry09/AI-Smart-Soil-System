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
_TRANSIENT_STATUSES = {429, 500, 502, 503, 504}


def _request_json_with_retry(
    session: requests.Session,
    url: str,
    params: dict[str, Any],
    timeout: float = 30.0,
    retries: int = 3,
) -> dict[str, Any]:
    last_exc: Exception | None = None
    for attempt in range(max(1, retries)):
        try:
            resp = session.get(url, params=params, timeout=timeout)
            status = getattr(resp, "status_code", 200)
            if status in _TRANSIENT_STATUSES:
                if attempt < retries - 1:
                    retry_after = None
                    headers = getattr(resp, "headers", None) or {}
                    if "Retry-After" in headers:
                        try:
                            retry_after = min(15.0, max(0.5, float(headers["Retry-After"])))
                        except (TypeError, ValueError):
                            retry_after = None
                    delay = retry_after if retry_after is not None else 1.5 * (2**attempt)
                    time.sleep(delay)
                    continue
                raise requests.HTTPError(
                    f"Transient HTTP {status} for {url}", response=resp
                )
            resp.raise_for_status()
            return dict(resp.json())
        except requests.RequestException as exc:
            last_exc = exc
            if attempt < retries - 1:
                time.sleep(1.5 * (2**attempt))
                continue
            raise
    assert last_exc is not None
    raise last_exc


def resolve_taxon_keys(
    scientific_name: str,
    session: requests.Session | None = None,
    synonyms: list[str] | None = None,
) -> list[int]:
    """Resolve all matching GBIF usageKeys across scientific_name and synonyms."""
    candidates = [name for name in [scientific_name, *(synonyms or [])] if name]
    if not candidates:
        return []

    owns_session = session is None
    sess = session if session is not None else requests.Session()
    keys: list[int] = []
    seen: set[int] = set()
    try:
        for name in candidates:
            payload = _request_json_with_retry(
                sess,
                f"{GBIF_API_BASE}/species/match",
                params={"name": name},
                timeout=30.0,
                retries=3,
            )
            if payload.get("matchType") != "NONE" and payload.get("usageKey") is not None:
                key = int(payload["usageKey"])
                if key not in seen:
                    seen.add(key)
                    keys.append(key)
        return keys
    finally:
        if owns_session:
            sess.close()


def resolve_taxon_key(
    scientific_name: str,
    session: requests.Session | None = None,
    synonyms: list[str] | None = None,
) -> int | None:
    """Resolve primary GBIF taxon usageKey via /v1/species/match with synonym fallback."""
    keys = resolve_taxon_keys(scientific_name, session=session, synonyms=synonyms)
    return keys[0] if keys else None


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
    tropical_bbox: tuple[float, float, float, float] | None = None,
    tropical_max_per_crop: int = 3000,
) -> pd.DataFrame:
    """Fetch, merge synonyms, filter, and spatially thin GBIF occurrences."""
    out_csv = Path(out_csv)
    if out_csv.exists() and not overwrite:
        return pd.read_csv(out_csv)

    gbif_crops = [
        entry for entry in crops_cfg if entry.get("label_strategy") in {"gbif", "both"}
    ]
    records: list[dict[str, Any]] = []

    if gbif_crops:
        session = requests.Session()
        try:
            for entry in gbif_crops:
                crop_id = str(entry["crop_id"])
                if entry.get("bbox") is not None:
                    crop_bbox = tuple(float(v) for v in entry["bbox"])
                    crop_max = int(entry.get("max_per_crop", max_per_crop))
                elif entry.get("gbif_scope") == "tropical_belt" and tropical_bbox is not None:
                    crop_bbox = tropical_bbox
                    crop_max = int(tropical_max_per_crop)
                else:
                    crop_bbox = bbox
                    crop_max = int(max_per_crop)

                min_lon, min_lat, max_lon, max_lat = crop_bbox
                taxon_keys = resolve_taxon_keys(
                    str(entry["scientific_name"]),
                    session=session,
                    synonyms=entry.get("gbif_synonyms"),
                )
                if not taxon_keys:
                    continue

                seen_gbif_ids: set[Any] = set()
                for taxon_key in taxon_keys:
                    offset = 0
                    while offset < crop_max:
                        limit = min(_PAGE_LIMIT, crop_max - offset)
                        payload = _request_json_with_retry(
                            session,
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
                            retries=3,
                        )
                        page_results = payload.get("results") or []
                        if not page_results:
                            break

                        for rec in page_results:
                            basis = str(rec.get("basisOfRecord") or "")
                            if basis in EXCLUDED_BASIS:
                                continue

                            gbif_id = rec.get("key")
                            if gbif_id is not None and gbif_id in seen_gbif_ids:
                                continue

                            lon = _safe_float(rec.get("decimalLongitude"))
                            lat = _safe_float(rec.get("decimalLatitude"))
                            if lon is None or lat is None:
                                continue

                            unc_raw = rec.get("coordinateUncertaintyInMeters")
                            unc_val = _safe_float(unc_raw)
                            if (
                                unc_raw is not None
                                and unc_val is not None
                                and unc_val > max_uncertainty_m
                            ):
                                continue

                            if gbif_id is not None:
                                seen_gbif_ids.add(gbif_id)

                            year_raw = rec.get("year")
                            year_val = int(year_raw) if year_raw is not None else None
                            records.append(
                                {
                                    "crop_id": crop_id,
                                    "gbif_id": gbif_id,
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
