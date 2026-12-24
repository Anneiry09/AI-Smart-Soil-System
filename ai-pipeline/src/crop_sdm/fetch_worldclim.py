from __future__ import annotations

import re
import shutil
import tempfile
import zipfile
from pathlib import Path

from src.common.geotiff_sampler import clip_geotiff
from src.common.http_client import download_file

WORLDCLIM_BASE_URL = "https://geodata.ucdavis.edu/climate/worldclim/2_1/base"
WORLDCLIM_BIO_IDS = [1, 4, 5, 6, 12, 14, 15, 18, 19]

_VALID_RESOLUTIONS = {"10m", "5m", "2.5m"}
_ZIP_MAGIC = b"PK\x03\x04"
_BIO_FILENAME_RE = re.compile(r"_bio_(\d+)\.tif$", re.IGNORECASE)
_ELEV_FILENAME_RE = re.compile(r"_elev\.tif$", re.IGNORECASE)


def _extract_zip_member(zf: zipfile.ZipFile, member: str, dst_path: Path) -> Path:
    with zf.open(member) as src_fh, dst_path.open("wb") as dst_fh:
        shutil.copyfileobj(src_fh, dst_fh)
    return dst_path


def fetch_worldclim_sea(
    raw_dir: Path,
    clipped_dir: Path,
    bbox: tuple[float, float, float, float],
    resolution: str = "5m",
    overwrite: bool = False,
    region_tag: str = "sea",
) -> dict[str, Path]:
    if resolution not in _VALID_RESOLUTIONS:
        raise ValueError(
            f"Unsupported WorldClim resolution {resolution!r}; expected one of {sorted(_VALID_RESOLUTIONS)}"
        )

    raw_dir = Path(raw_dir)
    clipped_dir = Path(clipped_dir)

    target_paths: dict[str, Path] = {
        f"bio{bio_id}": clipped_dir / f"bio{bio_id}_{resolution}_{region_tag}.tif"
        for bio_id in WORLDCLIM_BIO_IDS
    }
    target_paths["elev_m"] = clipped_dir / f"elev_m_{resolution}_{region_tag}.tif"

    if not overwrite and all(path.exists() for path in target_paths.values()):
        return target_paths

    raw_dir.mkdir(parents=True, exist_ok=True)
    clipped_dir.mkdir(parents=True, exist_ok=True)

    bio_zip_name = f"wc2.1_{resolution}_bio.zip"
    elev_zip_name = f"wc2.1_{resolution}_elev.zip"

    bio_zip = download_file(
        f"{WORLDCLIM_BASE_URL}/{bio_zip_name}",
        raw_dir / bio_zip_name,
        expected_magic=_ZIP_MAGIC,
        overwrite=overwrite,
    )
    elev_zip = download_file(
        f"{WORLDCLIM_BASE_URL}/{elev_zip_name}",
        raw_dir / elev_zip_name,
        expected_magic=_ZIP_MAGIC,
        overwrite=overwrite,
    )

    wanted_bio_ids = set(WORLDCLIM_BIO_IDS)

    with tempfile.TemporaryDirectory(dir=raw_dir, prefix="wc_extract_") as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)

        with zipfile.ZipFile(bio_zip, "r") as zf:
            matched_bio: dict[int, str] = {}
            for member in zf.namelist():
                if member.endswith("/"):
                    continue
                match = _BIO_FILENAME_RE.search(Path(member).name)
                if match is not None:
                    bio_id = int(match.group(1))
                    if bio_id in wanted_bio_ids:
                        matched_bio[bio_id] = member

            missing_bios = [k for k in WORLDCLIM_BIO_IDS if k not in matched_bio]
            if missing_bios:
                raise FileNotFoundError(
                    f"Missing WorldClim bio layers {missing_bios} in {bio_zip}"
                )

            for bio_id in WORLDCLIM_BIO_IDS:
                key = f"bio{bio_id}"
                dst = target_paths[key]
                if overwrite or not dst.exists():
                    tmp_tif = _extract_zip_member(
                        zf, matched_bio[bio_id], tmp_dir / f"{key}.tif"
                    )
                    try:
                        clip_geotiff(tmp_tif, dst, bbox)
                    finally:
                        tmp_tif.unlink(missing_ok=True)

        with zipfile.ZipFile(elev_zip, "r") as zf:
            elev_member = next(
                (
                    member
                    for member in zf.namelist()
                    if not member.endswith("/")
                    and _ELEV_FILENAME_RE.search(Path(member).name) is not None
                ),
                None,
            )
            if elev_member is None:
                raise FileNotFoundError(f"Missing WorldClim elev layer in {elev_zip}")

            elev_dst = target_paths["elev_m"]
            if overwrite or not elev_dst.exists():
                tmp_tif = _extract_zip_member(zf, elev_member, tmp_dir / "elev_m.tif")
                try:
                    clip_geotiff(tmp_tif, elev_dst, bbox)
                finally:
                    tmp_tif.unlink(missing_ok=True)

    return target_paths
