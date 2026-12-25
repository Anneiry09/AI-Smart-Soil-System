from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests

from src.soil_data.fetch_mendeley import (
    MENDELEY_DATASETS,
    fetch_mendeley_datasets,
    list_mendeley_files,
)


def _make_entry(filename: str, url: str | None = None, *, nested: bool = True) -> dict:
    download_url = url if url is not None else f"https://data.mendeley.com/files/{filename}"
    if nested:
        return {
            "filename": filename,
            "content_details": {"download_url": download_url},
        }
    return {
        "filename": filename,
        "download_url": download_url,
    }


def test_list_mendeley_files_returns_entries() -> None:
    expected_files = [
        _make_entry("dataset_zone_1.csv"),
        _make_entry("DATA_DICTIONARY.md"),
    ]
    mock_resp = MagicMock()
    mock_resp.raise_for_status.return_value = None
    mock_resp.json.return_value = {"id": "c837v6p8ph", "files": expected_files}

    with patch("src.soil_data.fetch_mendeley.requests.get", return_value=mock_resp) as mock_get:
        files = list_mendeley_files("c837v6p8ph", timeout=10.0)

    mock_get.assert_called_once_with(
        "https://data.mendeley.com/public-api/datasets/c837v6p8ph",
        timeout=10.0,
    )
    mock_resp.raise_for_status.assert_called_once()
    assert files == expected_files


def test_list_mendeley_files_raises_on_http_error_or_invalid_payload() -> None:
    err_resp = MagicMock()
    err_resp.raise_for_status.side_effect = requests.HTTPError("404 Not Found")
    with patch("src.soil_data.fetch_mendeley.requests.get", return_value=err_resp):
        with pytest.raises(requests.HTTPError):
            list_mendeley_files("bad_id")

    bad_resp = MagicMock()
    bad_resp.raise_for_status.return_value = None
    bad_resp.json.return_value = {"id": "c837v6p8ph", "files": "not-a-list"}
    with patch("src.soil_data.fetch_mendeley.requests.get", return_value=bad_resp):
        with pytest.raises(ValueError, match="files"):
            list_mendeley_files("c837v6p8ph")


def test_fetch_mendeley_skips_large_files_by_default(tmp_path: Path) -> None:
    entries = [
        _make_entry("DATA_DICTIONARY.md"),
        _make_entry("dataset_zone_1.csv"),
        _make_entry("dataset_zone_1_preprocessed.csv"),
        _make_entry("MEASUREMENT_ph.csv"),
        _make_entry("MEASUREMENT_ce.csv", nested=False),
        _make_entry("raw_measurements.csv"),
        _make_entry("raw_actuators.csv"),
        _make_entry("unlisted_notes.pdf"),
    ]
    downloaded: list[tuple[str, Path, float, bool]] = []

    def fake_download(url: str, dest: Path, timeout: float = 60.0, overwrite: bool = False, **kwargs) -> Path:
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text("ok", encoding="utf-8")
        downloaded.append((url, dest, timeout, overwrite))
        return dest

    with (
        patch("src.soil_data.fetch_mendeley.list_mendeley_files", return_value=entries) as mock_list,
        patch("src.soil_data.fetch_mendeley.download_file", side_effect=fake_download),
    ):
        result = fetch_mendeley_datasets(
            out_dir=tmp_path,
            include_large=False,
            datasets=("irrigation_iot",),
            timeout=30.0,
        )

    mock_list.assert_called_once_with(MENDELEY_DATASETS["irrigation_iot"])
    assert list(result.keys()) == ["irrigation_iot"]
    saved_names = [p.name for p in result["irrigation_iot"]]
    assert saved_names == [
        "DATA_DICTIONARY.md",
        "dataset_zone_1.csv",
        "dataset_zone_1_preprocessed.csv",
        "MEASUREMENT_ph.csv",
        "MEASUREMENT_ce.csv",
    ]
    assert "raw_measurements.csv" not in saved_names
    assert "raw_actuators.csv" not in saved_names
    assert "unlisted_notes.pdf" not in saved_names
    for path in result["irrigation_iot"]:
        assert path.parent == tmp_path / "irrigation_iot"
    assert all(timeout == 30.0 and overwrite is False for _, _, timeout, overwrite in downloaded)


def test_fetch_mendeley_includes_large_files_when_enabled(tmp_path: Path) -> None:
    entries = [
        _make_entry("dataset_zone_2.csv"),
        _make_entry("raw_measurements.csv"),
        _make_entry("raw_actuators.csv"),
        _make_entry("extra_ignore.zip"),
    ]

    def fake_download(url: str, dest: Path, timeout: float = 60.0, overwrite: bool = False, **kwargs) -> Path:
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text("ok", encoding="utf-8")
        return dest

    with (
        patch("src.soil_data.fetch_mendeley.list_mendeley_files", return_value=entries),
        patch("src.soil_data.fetch_mendeley.download_file", side_effect=fake_download) as mock_dl,
    ):
        result = fetch_mendeley_datasets(
            out_dir=tmp_path,
            include_large=True,
            datasets=("irrigation_iot",),
            overwrite=True,
        )

    saved_names = [p.name for p in result["irrigation_iot"]]
    assert saved_names == [
        "dataset_zone_2.csv",
        "raw_measurements.csv",
        "raw_actuators.csv",
    ]
    assert mock_dl.call_count == 3
    for call in mock_dl.call_args_list:
        assert call.kwargs["overwrite"] is True


def test_fetch_mendeley_rejects_unknown_dataset_key(tmp_path: Path) -> None:
    with patch("src.soil_data.fetch_mendeley.list_mendeley_files") as mock_list:
        with pytest.raises(ValueError, match="Unknown Mendeley dataset"):
            fetch_mendeley_datasets(
                out_dir=tmp_path,
                datasets=("irrigation_iot", "nonexistent_dataset"),
            )
    mock_list.assert_not_called()


def test_fetch_mendeley_sanitizes_filename_matches_case_insensitively_and_validates_url(
    tmp_path: Path,
) -> None:
    entries = [
        _make_entry("../../nested/soil data gr.xlsx"),
    ]

    def fake_download(url: str, dest: Path, timeout: float = 60.0, overwrite: bool = False, **kwargs) -> Path:
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"xlsx")
        return dest

    with (
        patch("src.soil_data.fetch_mendeley.list_mendeley_files", return_value=entries),
        patch("src.soil_data.fetch_mendeley.download_file", side_effect=fake_download),
    ):
        result = fetch_mendeley_datasets(
            out_dir=tmp_path,
            datasets=("grevena_lab",),
        )

    assert result["grevena_lab"] == [tmp_path / "grevena_lab" / "soil data gr.xlsx"]

    missing_url_entries = [{"filename": "SOIL DATA GR.xlsx", "content_details": {}}]
    with patch("src.soil_data.fetch_mendeley.list_mendeley_files", return_value=missing_url_entries):
        with pytest.raises(ValueError, match="download URL"):
            fetch_mendeley_datasets(out_dir=tmp_path, datasets=("grevena_lab",))


def test_fetch_mendeley_supports_lsacroft_7in1_dataset(tmp_path: Path) -> None:
    assert MENDELEY_DATASETS["lsacroft_7in1"] == "3wzp9nz3fh"
    entries = [
        _make_entry("1_Sensor_Details.xlsx"),
        _make_entry("2_Soil_Data.xlsx"),
        _make_entry("3_Farm_Soil_Profile.xlsx"),
        _make_entry("6_Farm_Management.xlsx"),
    ]

    def fake_download(url: str, dest: Path, timeout: float = 60.0, overwrite: bool = False, **kwargs) -> Path:
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"xlsx")
        return dest

    with (
        patch("src.soil_data.fetch_mendeley.list_mendeley_files", return_value=entries) as mock_list,
        patch("src.soil_data.fetch_mendeley.download_file", side_effect=fake_download),
    ):
        result = fetch_mendeley_datasets(out_dir=tmp_path, datasets=("lsacroft_7in1",))

    mock_list.assert_called_once_with("3wzp9nz3fh")
    assert [p.name for p in result["lsacroft_7in1"]] == [
        "1_Sensor_Details.xlsx",
        "2_Soil_Data.xlsx",
        "3_Farm_Soil_Profile.xlsx",
    ]
