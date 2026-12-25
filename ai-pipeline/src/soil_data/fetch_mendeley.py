from __future__ import annotations

from pathlib import Path
from typing import Any

import requests

from src.common.http_client import download_file

MENDELEY_PUBLIC_API_URL = "https://data.mendeley.com/public-api/datasets/{dataset_id}"

MENDELEY_DATASETS: dict[str, str] = {
    "irrigation_iot": "c837v6p8ph",
    "soil_sensor_sqi": "7njd2t444k",
    "grevena_lab": "r7tjn68rmw",
    "lsacroft_7in1": "3wzp9nz3fh",
}

_DATASET_ALLOWLISTS: dict[str, tuple[str, ...]] = {
    "irrigation_iot": (
        "DATA_DICTIONARY.md",
        *(f"dataset_zone_{i}.csv" for i in range(1, 6)),
        *(f"dataset_zone_{i}_preprocessed.csv" for i in range(1, 6)),
        "MEASUREMENT_ph.csv",
        "MEASUREMENT_ce.csv",
    ),
    "soil_sensor_sqi": (
        "Raw_Soil_Dataset.xlsx",
        "Soil_Dataset.xlsx",
        "Variable_Dictionary.xlsx",
    ),
    "grevena_lab": (
        "SOIL DATA GR.xlsx",
    ),
    "lsacroft_7in1": (
        "1_Sensor_Details.xlsx",
        "2_Soil_Data.xlsx",
        "3_Farm_Soil_Profile.xlsx",
    ),
}

_DATASET_LARGE_ALLOWLISTS: dict[str, tuple[str, ...]] = {
    "irrigation_iot": (
        "raw_measurements.csv",
        "raw_actuators.csv",
    ),
}


def _safe_filename(raw_name: Any) -> str | None:
    if not isinstance(raw_name, str) or not raw_name.strip():
        return None
    name = Path(raw_name.replace("\\", "/")).name
    if not name or name in {".", ".."}:
        return None
    return name


def _extract_download_url(entry: dict[str, Any]) -> str | None:
    content_details = entry.get("content_details")
    url = content_details.get("download_url") if isinstance(content_details, dict) else None
    url = url or entry.get("download_url")
    if isinstance(url, str) and url.strip():
        return url.strip()
    return None


def list_mendeley_files(dataset_id: str, timeout: float = 15.0) -> list[dict[str, Any]]:
    """Fetch file metadata entries for a public Mendeley Data dataset."""
    url = MENDELEY_PUBLIC_API_URL.format(dataset_id=dataset_id)
    resp = requests.get(url, timeout=timeout)
    resp.raise_for_status()
    data = resp.json()
    if not isinstance(data, dict):
        raise ValueError(f"Expected JSON object from Mendeley API for {dataset_id}, got {type(data).__name__}")
    files = data.get("files", [])
    if not isinstance(files, list):
        raise ValueError(f"Expected 'files' list from Mendeley API for {dataset_id}, got {type(files).__name__}")
    return files


def fetch_mendeley_datasets(
    out_dir: Path,
    include_large: bool = False,
    datasets: tuple[str, ...] = ("irrigation_iot", "soil_sensor_sqi", "grevena_lab"),
    timeout: float = 60.0,
    overwrite: bool = False,
) -> dict[str, list[Path]]:
    """Download allowlisted files from configured Mendeley Data datasets."""
    unknown = [key for key in datasets if key not in MENDELEY_DATASETS]
    if unknown:
        valid = ", ".join(sorted(MENDELEY_DATASETS))
        raise ValueError(f"Unknown Mendeley dataset key(s): {unknown!r}. Valid keys: {valid}")

    out_root = Path(out_dir)
    results: dict[str, list[Path]] = {}

    for dataset_key in datasets:
        allowed = {name.lower() for name in _DATASET_ALLOWLISTS[dataset_key]}
        if include_large:
            allowed |= {name.lower() for name in _DATASET_LARGE_ALLOWLISTS.get(dataset_key, ())}

        entries = list_mendeley_files(MENDELEY_DATASETS[dataset_key])
        saved_paths: list[Path] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            filename = _safe_filename(entry.get("filename"))
            if filename is None or filename.lower() not in allowed:
                continue
            download_url = _extract_download_url(entry)
            if download_url is None:
                raise ValueError(f"Missing download URL for {dataset_key}/{filename}")
            dest = out_root / dataset_key / filename
            saved_paths.append(download_file(download_url, dest, timeout=timeout, overwrite=overwrite))
        results[dataset_key] = saved_paths

    return results
