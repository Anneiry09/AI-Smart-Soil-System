"""ISRIC WoSIS WFS 2.0.0 topsoil soil-profile fetcher and aggregator.

Target layers and standardized output units:
- ``ph_h2o`` (``ms:wosis_latest_phaq``): Soil pH in H2O (unitless).
- ``ec_ece_dsm`` (``ms:wosis_latest_elcosp``): Saturated-paste ECe (dS/m).
- ``ec_1to25_dsm`` (``ms:wosis_latest_elco25``): 1:2.5 soil:water EC (dS/m).
- ``clay_pct`` / ``sand_pct`` / ``silt_pct`` (``ms:wosis_latest_clay|sand|silt``):
  Particle-size mass fraction in ``%`` (``g/100g``, 0..100). Values reported in
  ``g/kg`` (0..1000) are normalized by dividing by 10.
- ``soc_gkg`` (``ms:wosis_latest_orgc``): Soil organic carbon (``g/kg``).
- ``cec_cmolkg`` (``ms:wosis_latest_cecph7``): Cation exchange capacity at pH 7
  (``cmol(c)/kg``).
- ``bdod_gcm3`` (``ms:wosis_latest_bdfiod``): Fine-earth oven-dry bulk density
  (``g/cm3``, matching SoilGrids ``bdod``). Values in ``cg/cm3`` (>10) or
  ``kg/m3`` (>200) are normalized to ``g/cm3``.
- ``fc_vol_pct`` (``ms:wosis_latest_wv0033``): Volumetric water content at -33 kPa
  (field capacity) in volumetric ``%`` (``cm3/100cm3``, 0..100). Values in
  ``cm3/cm3`` (0..1) are normalized by multiplying by 100.
- ``wp_vol_pct`` (``ms:wosis_latest_wv1500``): Volumetric water content at -1500 kPa
  (wilting point) in volumetric ``%`` (``cm3/100cm3``, 0..100). Values in
  ``cm3/cm3`` (0..1) are normalized by multiplying by 100.
"""

from __future__ import annotations

import logging
import math
import time
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import requests

logger = logging.getLogger(__name__)

WOSIS_WFS_URL = "https://maps.isric.org/mapserv"
WOSIS_MAP_PATH = "/map/wosis_latest.map"
WOSIS_OUTPUT_FORMAT = "application/json; subtype=geojson"

WOSIS_LAYERS: dict[str, str] = {
    "ph_h2o": "ms:wosis_latest_phaq",
    "ec_ece_dsm": "ms:wosis_latest_elcosp",
    "ec_1to25_dsm": "ms:wosis_latest_elco25",
    "clay_pct": "ms:wosis_latest_clay",
    "sand_pct": "ms:wosis_latest_sand",
    "silt_pct": "ms:wosis_latest_silt",
    "soc_gkg": "ms:wosis_latest_orgc",
    "cec_cmolkg": "ms:wosis_latest_cecph7",
    "bdod_gcm3": "ms:wosis_latest_bdfiod",
    "fc_vol_pct": "ms:wosis_latest_wv0033",
    "wp_vol_pct": "ms:wosis_latest_wv1500",
}

_TEXTURE_TYPENAMES = {
    "ms:wosis_latest_clay",
    "ms:wosis_latest_sand",
    "ms:wosis_latest_silt",
}
_WATER_RETENTION_TYPENAMES = {
    "ms:wosis_latest_wv0033",
    "ms:wosis_latest_wv1500",
}
_BDOD_TYPENAMES = {
    "ms:wosis_latest_bdfiod",
    "ms:wosis_latest_bdfi33",
    "ms:wosis_latest_bdwsod",
}

_G_PER_KG_UNITS = {"g/kg", "gkg-1", "g/kg-1", "g.kg-1", "g*kg-1"}
_FRACTION_VOL_UNITS = {"cm3/cm3", "cm3cm-3", "cm3.cm-3", "m3/m3", "m3m-3", "v/v"}
_CG_PER_CM3_UNITS = {"cg/cm3", "cgcm-3", "cg.cm-3"}
_KG_PER_M3_UNITS = {"kg/m3", "kgm-3", "kg.m-3"}

_LAYER_OUTPUT_COLS = [
    "profile_id",
    "layer_id",
    "lon",
    "lat",
    "upper_depth",
    "lower_depth",
    "value",
    "country_name",
    "dataset_id",
]
_META_COLS = ["lon", "lat", "country_name", "dataset_id"]

_MAX_RETRIES = 3
_BACKOFF_BASE_S = 1.5
_TOPSOIL_MAX_UPPER_CM = 15.0
_TOPSOIL_MAX_LOWER_CM = 35.0


def _safe_float(val: Any) -> float | None:
    if val is None:
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _canonicalize_profile_id(val: Any) -> str | None:
    """Coerce integer-valued numeric/string IDs to a canonical string without '.0'."""
    if val is None:
        return None
    if isinstance(val, (bool, np.bool_)):
        return str(val)
    if isinstance(val, (int, np.integer)):
        return str(int(val))
    if isinstance(val, (float, np.floating)):
        fval = float(val)
        if not math.isfinite(fval):
            return None
        return str(int(fval)) if fval.is_integer() else str(fval)
    if pd.isna(val):
        return None
    s = str(val).strip()
    if not s:
        return None
    try:
        fval = float(s)
    except ValueError:
        return s
    if math.isfinite(fval) and fval.is_integer():
        return str(int(fval))
    return s


def _normalize_unit_str(unit: Any) -> str:
    if unit is None or (isinstance(unit, float) and not math.isfinite(unit)):
        return ""
    return str(unit).strip().lower().replace(" ", "")


def _parse_number_matched(payload: dict[str, Any]) -> int | None:
    raw = payload.get("numberMatched")
    if raw is None or isinstance(raw, bool):
        return None
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return None
    return val if val >= 0 else None


def _request_json_with_retry(
    session: requests.Session,
    url: str,
    params: dict[str, Any],
    timeout: float = 60.0,
    retries: int = _MAX_RETRIES,
) -> dict[str, Any]:
    attempts = max(1, retries)
    last_exc: Exception | None = None

    for attempt in range(attempts):
        try:
            resp = session.get(url, params=params, timeout=timeout)
            status = getattr(resp, "status_code", 200)
            if status >= 500 or status == 429:
                if attempt < attempts - 1:
                    time.sleep(_BACKOFF_BASE_S * (2**attempt))
                    continue
                raise requests.HTTPError(
                    f"Transient HTTP {status} for {url}", response=resp
                )
            if status >= 400:
                resp.raise_for_status()
            try:
                payload = resp.json()
            except ValueError as exc:
                snippet = str(getattr(resp, "text", ""))[:200]
                raise ValueError(
                    f"Non-JSON WFS response from {url} (status={status}): {snippet!r}"
                ) from exc
            return dict(payload)
        except requests.HTTPError as exc:
            resp = exc.response
            status = getattr(resp, "status_code", None)
            if status is not None and 400 <= status < 500 and status != 429:
                raise
            last_exc = exc
            if attempt < attempts - 1:
                time.sleep(_BACKOFF_BASE_S * (2**attempt))
                continue
            raise
        except requests.RequestException as exc:
            last_exc = exc
            if attempt < attempts - 1:
                time.sleep(_BACKOFF_BASE_S * (2**attempt))
                continue
            raise

    assert last_exc is not None
    raise last_exc


def _extract_coords(
    feature: dict[str, Any], props: dict[str, Any]
) -> tuple[float | None, float | None]:
    geom = feature.get("geometry")
    if isinstance(geom, dict):
        coords = geom.get("coordinates")
        if isinstance(coords, (list, tuple)) and len(coords) >= 2:
            lon = _safe_float(coords[0])
            lat = _safe_float(coords[1])
            if lon is not None and lat is not None:
                return lon, lat

    for lon_key, lat_key in (("longitude", "latitude"), ("X", "Y"), ("x", "y")):
        lon = _safe_float(props.get(lon_key))
        lat = _safe_float(props.get(lat_key))
        if lon is not None and lat is not None:
            return lon, lat
    return None, None


def _dedup_profile_layers(df: pd.DataFrame) -> pd.DataFrame:
    """Deduplicate (profile_id, layer_id) keeping first only where layer_id is non-null."""
    if df.empty or "layer_id" not in df.columns:
        return df
    has_layer_id = df["layer_id"].notna()
    if not has_layer_id.any():
        return df
    dup_mask = pd.Series(False, index=df.index)
    dup_mask.loc[has_layer_id] = df.loc[has_layer_id].duplicated(
        subset=["profile_id", "layer_id"], keep="first"
    )
    return df.loc[~dup_mask].copy()


def _normalize_layer_units(df: pd.DataFrame, typename: str) -> pd.DataFrame:
    if df.empty:
        return df

    df = df.copy()
    units = (
        df["_unit"].map(_normalize_unit_str)
        if "_unit" in df.columns
        else pd.Series("", index=df.index)
    )

    if typename in _TEXTURE_TYPENAMES:
        gkg_mask = units.isin(_G_PER_KG_UNITS)
        if gkg_mask.any():
            df.loc[gkg_mask, "value"] = df.loc[gkg_mask, "value"] / 10.0
            logger.info(
                "Normalized %d %s rows from g/kg to %% via unit metadata.",
                int(gkg_mask.sum()),
                typename,
            )

        unannotated_mask = units == ""
        if unannotated_mask.any():
            vals = df.loc[unannotated_mask, "value"]
            p95 = float(vals.quantile(0.95))
            if p95 > 100.0:
                df.loc[unannotated_mask, "value"] = vals / 10.0
                logger.info(
                    "Normalized %d unannotated %s rows from g/kg to %% (median=%.1f, p95=%.1f).",
                    int(unannotated_mask.sum()),
                    typename,
                    float(vals.median()),
                    p95,
                )

    elif typename in _WATER_RETENTION_TYPENAMES:
        frac_mask = units.isin(_FRACTION_VOL_UNITS)
        if frac_mask.any():
            df.loc[frac_mask, "value"] = df.loc[frac_mask, "value"] * 100.0
            logger.info(
                "Normalized %d %s rows from cm3/cm3 to vol %% via unit metadata.",
                int(frac_mask.sum()),
                typename,
            )

        unannotated_mask = units == ""
        if unannotated_mask.any():
            vals = df.loc[unannotated_mask, "value"]
            p95 = float(vals.quantile(0.95))
            med = float(vals.median())
            if p95 <= 1.0 and med > 0.0:
                df.loc[unannotated_mask, "value"] = vals * 100.0
                logger.info(
                    "Normalized %d unannotated %s rows from cm3/cm3 to vol %% (median=%.3f, p95=%.3f).",
                    int(unannotated_mask.sum()),
                    typename,
                    med,
                    p95,
                )

    elif typename in _BDOD_TYPENAMES:
        kg_mask = units.isin(_KG_PER_M3_UNITS)
        if kg_mask.any():
            df.loc[kg_mask, "value"] = df.loc[kg_mask, "value"] / 1000.0
        cg_mask = units.isin(_CG_PER_CM3_UNITS)
        if cg_mask.any():
            df.loc[cg_mask, "value"] = df.loc[cg_mask, "value"] / 100.0

        unannotated_mask = units == ""
        if unannotated_mask.any():
            vals = df.loc[unannotated_mask, "value"]
            p95 = float(vals.quantile(0.95))
            if p95 > 200.0:
                df.loc[unannotated_mask, "value"] = vals / 1000.0
                logger.info(
                    "Normalized %d unannotated %s rows from kg/m3 to g/cm3 (p95=%.1f).",
                    int(unannotated_mask.sum()),
                    typename,
                    p95,
                )
            elif p95 > 10.0:
                df.loc[unannotated_mask, "value"] = vals / 100.0
                logger.info(
                    "Normalized %d unannotated %s rows from cg/cm3 to g/cm3 (p95=%.1f).",
                    int(unannotated_mask.sum()),
                    typename,
                    p95,
                )

    return df


def _build_topsoil_wfs_filter(bbox: tuple[float, float, float, float] | None) -> str:
    """Build OGC FES 2.0 XML filter restricting horizons to topsoil (and optional lat,lon BBOX)."""
    clauses: list[str] = []
    if bbox is not None:
        min_lon, min_lat, max_lon, max_lat = (float(v) for v in bbox)
        clauses.append(
            "<fes:BBOX>"
            "<fes:ValueReference>geom</fes:ValueReference>"
            '<gml:Envelope srsName="urn:ogc:def:crs:EPSG::4326">'
            f"<gml:lowerCorner>{min_lat} {min_lon}</gml:lowerCorner>"
            f"<gml:upperCorner>{max_lat} {max_lon}</gml:upperCorner>"
            "</gml:Envelope>"
            "</fes:BBOX>"
        )
    clauses.append(
        "<fes:PropertyIsLessThanOrEqualTo>"
        "<fes:ValueReference>upper_depth</fes:ValueReference>"
        f"<fes:Literal>{int(_TOPSOIL_MAX_UPPER_CM)}</fes:Literal>"
        "</fes:PropertyIsLessThanOrEqualTo>"
    )
    clauses.append(
        "<fes:PropertyIsLessThanOrEqualTo>"
        "<fes:ValueReference>lower_depth</fes:ValueReference>"
        f"<fes:Literal>{int(_TOPSOIL_MAX_LOWER_CM)}</fes:Literal>"
        "</fes:PropertyIsLessThanOrEqualTo>"
    )
    return (
        '<fes:Filter xmlns:fes="http://www.opengis.net/fes/2.0" '
        'xmlns:gml="http://www.opengis.net/gml/3.2">'
        f"<fes:And>{''.join(clauses)}</fes:And>"
        "</fes:Filter>"
    )


def _filter_topsoil_df(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df.iloc[0:0].copy()

    out = df.copy()
    if "value" not in out.columns and "value_avg" in out.columns:
        out["value"] = out["value_avg"]

    out["profile_id"] = out["profile_id"].map(_canonicalize_profile_id)
    upper = pd.to_numeric(out["upper_depth"], errors="coerce")
    lower = pd.to_numeric(out["lower_depth"], errors="coerce")
    value = pd.to_numeric(out["value"], errors="coerce")

    mask = (
        out["profile_id"].notna()
        & np.isfinite(upper)
        & np.isfinite(lower)
        & np.isfinite(value)
        & (upper <= _TOPSOIL_MAX_UPPER_CM)
        & (lower <= _TOPSOIL_MAX_LOWER_CM)
        & (lower > upper)
    )
    out = out.loc[mask].copy()
    out["upper_depth"] = upper.loc[mask].astype(float)
    out["lower_depth"] = lower.loc[mask].astype(float)
    out["value"] = value.loc[mask].astype(float)
    return out


def fetch_wosis_layer(
    layer_name: str,
    bbox: tuple[float, float, float, float] | None,
    out_csv: Path,
    page_size: int = 2000,
    max_records: int = 20000,
    timeout: float = 60.0,
    overwrite: bool = False,
    server_topsoil_filter: bool = False,
) -> pd.DataFrame:
    """Fetch a WoSIS WFS 2.0.0 layer, filter topsoil horizons, normalize units, and cache CSV.

    Parameters
    ----------
    layer_name:
        Friendly key in ``WOSIS_LAYERS`` (e.g., ``"ph_h2o"``) or raw WFS typeName
        (e.g., ``"ms:wosis_latest_phaq"``).
    bbox:
        Optional bounding box in repo ``(min_lon, min_lat, max_lon, max_lat)`` order.
        Converted to WFS 2.0.0 ``EPSG:4326`` ``lat,lon`` axis order on the wire:
        ``BBOX={min_lat},{min_lon},{max_lat},{max_lon},urn:ogc:def:crs:EPSG::4326``.
    out_csv:
        Destination CSV cache path. Loaded without network calls when it already exists
        and ``overwrite`` is False.
    page_size:
        WFS ``COUNT`` per page.
    max_records:
        Maximum number of raw WFS features to fetch across pages.
    timeout:
        Per-request HTTP timeout in seconds.
    overwrite:
        When True, re-fetch even if ``out_csv`` exists.

    Returns
    -------
    pd.DataFrame
        Standardized topsoil horizon records with canonical string ``profile_id`` and
        columns: ``["profile_id", "layer_id", "lon", "lat", "upper_depth",
        "lower_depth", "value", "country_name", "dataset_id"]``.
        Texture layers are normalized to ``%`` (``g/100g``); water retention layers
        (``wv0033``/``wv1500``) are normalized to volumetric ``%`` (``cm3/100cm3``).
    """
    out_csv = Path(out_csv)
    if out_csv.exists() and not overwrite:
        cached = pd.read_csv(out_csv)
        if "profile_id" in cached.columns:
            cached["profile_id"] = cached["profile_id"].map(_canonicalize_profile_id)
        return cached

    typename = WOSIS_LAYERS.get(layer_name, layer_name)
    bbox_param: str | None = None
    filter_param: str | None = None
    if server_topsoil_filter:
        filter_param = _build_topsoil_wfs_filter(bbox)
    elif bbox is not None:
        min_lon, min_lat, max_lon, max_lat = (float(v) for v in bbox)
        bbox_param = f"{min_lat},{min_lon},{max_lat},{max_lon},urn:ogc:def:crs:EPSG::4326"

    collected_features: list[dict[str, Any]] = []
    if page_size > 0 and max_records > 0:
        session = requests.Session()
        try:
            start_index = 0
            while len(collected_features) < max_records:
                remaining = max_records - len(collected_features)
                count = min(page_size, remaining)
                params: dict[str, Any] = {
                    "map": WOSIS_MAP_PATH,
                    "SERVICE": "WFS",
                    "VERSION": "2.0.0",
                    "REQUEST": "GetFeature",
                    "TYPENAMES": typename,
                    "OUTPUTFORMAT": WOSIS_OUTPUT_FORMAT,
                    "COUNT": count,
                    "STARTINDEX": start_index,
                }
                if filter_param is not None:
                    params["FILTER"] = filter_param
                elif bbox_param is not None:
                    params["BBOX"] = bbox_param

                payload = _request_json_with_retry(
                    session=session,
                    url=WOSIS_WFS_URL,
                    params=params,
                    timeout=timeout,
                    retries=_MAX_RETRIES,
                )
                features = payload.get("features") or []
                if not features:
                    break

                collected_features.extend(features)
                start_index += len(features)

                if len(collected_features) >= max_records:
                    collected_features = collected_features[:max_records]
                    break

                number_matched = _parse_number_matched(payload)
                if number_matched is not None and start_index >= number_matched:
                    break
        finally:
            session.close()

    rows: list[dict[str, Any]] = []
    for feat in collected_features:
        if not isinstance(feat, dict):
            continue
        props = feat.get("properties") or {}
        if not isinstance(props, dict):
            continue

        lon, lat = _extract_coords(feat, props)
        layer_id = (
            props.get("layer_id")
            if props.get("layer_id") is not None
            else props.get("profile_layer_id")
        )
        raw_val = (
            props.get("value_avg")
            if props.get("value_avg") is not None
            else props.get("value")
        )
        rows.append(
            {
                "profile_id": _canonicalize_profile_id(props.get("profile_id")),
                "layer_id": layer_id,
                "lon": lon,
                "lat": lat,
                "upper_depth": _safe_float(props.get("upper_depth")),
                "lower_depth": _safe_float(props.get("lower_depth")),
                "value": _safe_float(raw_val),
                "country_name": props.get("country_name"),
                "dataset_id": props.get("dataset_id"),
                "_unit": props.get("unit"),
            }
        )

    if not rows:
        df = pd.DataFrame(columns=_LAYER_OUTPUT_COLS)
    else:
        raw_df = pd.DataFrame(rows)
        filtered = _filter_topsoil_df(raw_df)
        deduped = _dedup_profile_layers(filtered)
        normalized = _normalize_layer_units(deduped, typename)
        df = normalized[_LAYER_OUTPUT_COLS].reset_index(drop=True)

    out_csv.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(out_csv, index=False)
    return df


def aggregate_wosis_topsoil(layer_dfs: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Aggregate per-layer WoSIS topsoil horizons into thickness-weighted profile means.

    Defensively canonicalizes ``profile_id``, enforces the topsoil filter
    (``upper_depth <= 15``, ``lower_depth <= 35``, ``lower_depth > upper_depth``,
    finite ``value``), deduplicates non-null ``(profile_id, layer_id)`` rows when
    ``layer_id`` is present, computes depth-weighted means
    ``sum(value * thickness) / sum(thickness)`` per ``profile_id``, and outer-joins
    all properties while coalescing profile metadata (``lon``, ``lat``,
    ``country_name``, ``dataset_id``).
    """
    prop_names = list(layer_dfs.keys())
    output_cols = ["profile_id", *_META_COLS, *prop_names]
    if not layer_dfs:
        return pd.DataFrame(columns=output_cols)

    combined_meta: pd.DataFrame | None = None
    prop_series_map: dict[str, pd.Series] = {}

    for prop_name, raw_df in layer_dfs.items():
        if raw_df is None or raw_df.empty:
            continue
        valid = _filter_topsoil_df(raw_df)
        valid = _dedup_profile_layers(valid)
        if valid.empty:
            continue

        thickness = valid["lower_depth"] - valid["upper_depth"]
        weighted_vals = valid["value"] * thickness
        grouped_w = thickness.groupby(valid["profile_id"]).sum()
        grouped_wv = weighted_vals.groupby(valid["profile_id"]).sum()
        prop_series_map[prop_name] = (grouped_wv / grouped_w).rename(prop_name)

        meta_cols_present = [c for c in _META_COLS if c in valid.columns]
        if meta_cols_present:
            layer_meta = valid.groupby("profile_id")[meta_cols_present].first()
        else:
            layer_meta = pd.DataFrame(index=grouped_w.index)
        for col in _META_COLS:
            if col not in layer_meta.columns:
                layer_meta[col] = np.nan
        layer_meta = layer_meta[_META_COLS]

        if combined_meta is None:
            combined_meta = layer_meta
        else:
            combined_meta = combined_meta.combine_first(layer_meta)

    if combined_meta is None or not prop_series_map:
        return pd.DataFrame(columns=output_cols)

    result = combined_meta.copy()
    for prop_name in prop_names:
        if prop_name in prop_series_map:
            result[prop_name] = prop_series_map[prop_name]
        else:
            result[prop_name] = np.nan

    result.index.name = "profile_id"
    result = result.reset_index()
    return result[output_cols]
