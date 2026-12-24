from __future__ import annotations

import io
import re
import shutil
import time
import zipfile
from collections import OrderedDict
from pathlib import Path
from typing import Any

import h5py
import numpy as np
import pandas as pd
import requests
from scipy.io import netcdf_file

CROPGRIDS_ZIP_URL = "https://ndownloader.figshare.com/files/44950942"

_HDF5_MAGIC = b"\x89HDF\r\n\x1a\n"
_NETCDF3_MAGIC = b"CDF"
_VALID_NC_MAGICS = (_HDF5_MAGIC, _NETCDF3_MAGIC)
_CONTENT_RANGE_RE = re.compile(r"bytes\s+\d+-\d+/(\d+)")


def _has_valid_nc_magic(path: Path) -> bool:
    if not path.is_file():
        return False
    with path.open("rb") as fh:
        header = fh.read(len(_HDF5_MAGIC))
    return any(header.startswith(magic) for magic in _VALID_NC_MAGICS)


class HttpRangeFile(io.RawIOBase):
    """Seekable read-only file-like object backed by HTTP Range requests."""

    def __init__(
        self,
        url: str,
        session: requests.Session | None = None,
        block_size: int = 65536,
        timeout: float = 60.0,
        max_cached_blocks: int = 16,
        retries: int = 3,
    ) -> None:
        super().__init__()
        self._owns_session = session is None
        self._session = session if session is not None else requests.Session()
        self.block_size = max(1024, int(block_size))
        self.timeout = float(timeout)
        self._max_cached_blocks = max(2, int(max_cached_blocks))
        self._retries = max(1, int(retries))
        self._source_url = url
        self._pos = 0
        self._cache: OrderedDict[int, bytes] = OrderedDict()

        # Discover total size via tiny Range GET (avoid HEAD; Figshare presigned URLs return 403).
        resp = self._request_range(url, 0, 0)
        resolved_url = getattr(resp, "url", None)
        self.url = resolved_url if isinstance(resolved_url, str) and resolved_url else url

        content_range = resp.headers.get("Content-Range", "")
        match = _CONTENT_RANGE_RE.search(content_range)
        if match is not None:
            self.size = int(match.group(1))
        elif resp.status_code == 200 and "Content-Length" in resp.headers:
            self.size = int(resp.headers["Content-Length"])
        else:
            raise RuntimeError(
                f"Server did not return Content-Range total size for {url} "
                f"(status={resp.status_code}, Content-Range={content_range!r})"
            )

    def _request_range(self, url: str, start: int, end: int) -> requests.Response:
        headers = {"Range": f"bytes={start}-{end}"}
        last_error: Exception | None = None
        target_url = url
        for attempt in range(self._retries):
            try:
                resp = self._session.get(
                    target_url,
                    headers=headers,
                    allow_redirects=True,
                    timeout=self.timeout,
                )
                # Figshare R2 presigned URLs expire after ~10s; refresh via source URL on 403.
                if resp.status_code == 403 and target_url != self._source_url:
                    resp = self._session.get(
                        self._source_url,
                        headers=headers,
                        allow_redirects=True,
                        timeout=self.timeout,
                    )
                    resolved = getattr(resp, "url", None)
                    if isinstance(resolved, str) and resolved:
                        self.url = resolved
                        target_url = resolved
                if resp.status_code >= 500:
                    raise requests.HTTPError(
                        f"Transient HTTP {resp.status_code} for {target_url}",
                        response=resp,
                    )
                resp.raise_for_status()
                return resp
            except requests.RequestException as exc:
                last_error = exc
                if attempt < self._retries - 1:
                    time.sleep(2 ** (attempt + 1))
        assert last_error is not None
        raise last_error

    def _fetch_bytes(self, start: int, end: int) -> bytes:
        resp = self._request_range(self.url, start, end)
        data = resp.content
        if resp.status_code == 200 and len(data) > (end - start + 1):
            return data[start : end + 1]
        return data

    def _get_block(self, block_idx: int) -> bytes:
        if block_idx in self._cache:
            self._cache.move_to_end(block_idx)
            return self._cache[block_idx]

        start = block_idx * self.block_size
        end = min(self.size - 1, start + self.block_size - 1)
        data = self._fetch_bytes(start, end)
        self._cache[block_idx] = data
        if len(self._cache) > self._max_cached_blocks:
            self._cache.popitem(last=False)
        return data

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def writable(self) -> bool:
        return False

    def tell(self) -> int:
        return self._pos

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        if whence == io.SEEK_SET:
            new_pos = offset
        elif whence == io.SEEK_CUR:
            new_pos = self._pos + offset
        elif whence == io.SEEK_END:
            new_pos = self.size + offset
        else:
            raise ValueError(f"Unsupported whence value: {whence}")
        if new_pos < 0:
            raise ValueError(f"Negative seek position: {new_pos}")
        self._pos = new_pos
        return self._pos

    def read(self, size: int = -1) -> bytes:
        if self.closed:
            raise ValueError("I/O operation on closed file")
        if self._pos >= self.size or size == 0:
            return b""
        if size is None or size < 0:
            end = self.size
        else:
            end = min(self.size, self._pos + size)

        cur = self._pos
        # Large contiguous reads fetch directly to avoid evicting central-directory cache blocks.
        if end - cur > self.block_size:
            data = self._fetch_bytes(cur, end - 1)
            self._pos = cur + len(data)
            return data

        out = bytearray()
        while cur < end:
            block_idx = cur // self.block_size
            block = self._get_block(block_idx)
            offset_in_block = cur - block_idx * self.block_size
            take = min(len(block) - offset_in_block, end - cur)
            if take <= 0:
                break
            out.extend(block[offset_in_block : offset_in_block + take])
            cur += take

        self._pos = cur
        return bytes(out)

    def readinto(self, b: bytearray | memoryview) -> int:
        view = memoryview(b).cast("B")
        data = self.read(len(view))
        n = len(data)
        view[:n] = data
        return n

    def close(self) -> None:
        if not self.closed:
            self._cache.clear()
            if self._owns_session:
                self._session.close()
            super().close()


def _detect_is_lon_lat(
    shape: tuple[int, ...],
    n_lat: int,
    n_lon: int,
    dims: tuple[str, ...] | None = None,
) -> bool:
    if len(shape) != 2:
        raise ValueError(f"Expected 2D crop grid, got shape {shape}")
    if dims is not None and len(dims) == 2:
        d0, d1 = dims[0].lower(), dims[1].lower()
        if d0.startswith("lon") and d1.startswith("lat"):
            return True
        if d0.startswith("lat") and d1.startswith("lon"):
            return False
    if shape == (n_lon, n_lat) and n_lon != n_lat:
        return True
    if shape == (n_lat, n_lon):
        return False
    raise ValueError(
        f"Data shape {shape} does not match (lat={n_lat}, lon={n_lon}) or (lon={n_lon}, lat={n_lat})"
    )


def _slice_and_normalize(
    lons_raw: np.ndarray,
    lats_raw: np.ndarray,
    data_ds: Any,
    bbox: tuple[float, float, float, float],
    dims: tuple[str, ...] | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    min_lon, min_lat, max_lon, max_lat = bbox
    lons_all = np.round(np.asarray(lons_raw, dtype=np.float64), 6)
    lats_all = np.round(np.asarray(lats_raw, dtype=np.float64), 6)

    is_lon_lat = _detect_is_lon_lat(tuple(data_ds.shape), len(lats_all), len(lons_all), dims=dims)

    lon_idx = np.flatnonzero((lons_all >= min_lon) & (lons_all <= max_lon))
    lat_idx = np.flatnonzero((lats_all >= min_lat) & (lats_all <= max_lat))
    if len(lon_idx) == 0 or len(lat_idx) == 0:
        return (
            np.array([], dtype=np.float64),
            np.array([], dtype=np.float64),
            np.empty((0, 0), dtype=np.float32),
        )

    lon_slice = slice(int(lon_idx[0]), int(lon_idx[-1]) + 1)
    lat_slice = slice(int(lat_idx[0]), int(lat_idx[-1]) + 1)

    if is_lon_lat:
        arr = np.asarray(data_ds[lon_slice, lat_slice], dtype=np.float32).T.copy()
    else:
        arr = np.asarray(data_ds[lat_slice, lon_slice], dtype=np.float32).copy()

    lons = lons_all[lon_slice]
    lats = lats_all[lat_slice]

    if len(lats) > 1 and lats[0] > lats[-1]:
        lats = lats[::-1].copy()
        arr = arr[::-1, :].copy()
    if len(lons) > 1 and lons[0] > lons[-1]:
        lons = lons[::-1].copy()
        arr = arr[:, ::-1].copy()

    invalid = (~np.isfinite(arr)) | (arr < 0.0)
    arr = np.where(invalid, np.nan, arr).astype(np.float32, copy=False)

    return np.round(lons, 4), np.round(lats, 4), arr


def read_cropgrids_nc(
    nc_path: Path,
    bbox: tuple[float, float, float, float],
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Read a CROPGRIDS .nc file (HDF5/NetCDF4 or NetCDF3) sliced to bbox.

    Returns (lons_1d, lats_1d, harvarea_2d) with ascending lons and lats,
    shape (len(lats_1d), len(lons_1d)), and negative/non-finite sentinels masked to NaN.
    """
    nc_path = Path(nc_path)
    with nc_path.open("rb") as fh:
        header = fh.read(len(_HDF5_MAGIC))

    if header.startswith(_HDF5_MAGIC):
        with h5py.File(nc_path, "r") as hf:
            lon_key = "lon" if "lon" in hf else "longitude"
            lat_key = "lat" if "lat" in hf else "latitude"
            val_key = "harvarea" if "harvarea" in hf else "croparea"
            if val_key not in hf:
                raise KeyError(f"Neither 'harvarea' nor 'croparea' found in {nc_path}")
            ds = hf[val_key]
            dims = None
            if "DIMENSION_LIST" in ds.attrs and len(ds.attrs["DIMENSION_LIST"]) == 2:
                try:
                    dim_names = []
                    for refs in ds.attrs["DIMENSION_LIST"]:
                        if len(refs) > 0:
                            dim_names.append(hf[refs[0]].name.rsplit("/", 1)[-1])
                    if len(dim_names) == 2:
                        dims = (dim_names[0], dim_names[1])
                except Exception:
                    dims = None
            return _slice_and_normalize(hf[lon_key][:], hf[lat_key][:], ds, bbox, dims=dims)

    if header.startswith(_NETCDF3_MAGIC):
        with netcdf_file(nc_path, "r", mmap=False) as nc:
            lon_key = "lon" if "lon" in nc.variables else "longitude"
            lat_key = "lat" if "lat" in nc.variables else "latitude"
            val_key = "harvarea" if "harvarea" in nc.variables else "croparea"
            if val_key not in nc.variables:
                raise KeyError(f"Neither 'harvarea' nor 'croparea' found in {nc_path}")
            var = nc.variables[val_key]
            dims = tuple(var.dimensions) if len(var.dimensions) == 2 else None
            return _slice_and_normalize(
                nc.variables[lon_key].data,
                nc.variables[lat_key].data,
                var.data,
                bbox,
                dims=dims,
            )

    raise ValueError(f"Unsupported NetCDF/HDF5 magic {header!r} for {nc_path}")


def _extract_missing_nc_files(
    missing: list[tuple[str, Path]],
    zip_url: str = CROPGRIDS_ZIP_URL,
) -> None:
    if not missing:
        return

    with HttpRangeFile(zip_url, block_size=2 * 1024 * 1024) as rf, zipfile.ZipFile(rf, "r") as zf:
        members = [info for info in zf.infolist() if not info.is_dir()]
        for cg_name, dst_path in missing:
            suffix = f"_{cg_name.lower()}.nc"
            matched = next(
                (info for info in members if Path(info.filename).name.lower().endswith(suffix)),
                None,
            )
            if matched is None:
                raise FileNotFoundError(
                    f"Could not find CROPGRIDS member ending with {suffix!r} in {zip_url}"
                )

            part_path = dst_path.with_suffix(dst_path.suffix + ".part")
            try:
                with zf.open(matched, "r") as src_fh, part_path.open("wb") as dst_fh:
                    shutil.copyfileobj(src_fh, dst_fh, length=65536)
                if not _has_valid_nc_magic(part_path):
                    raise ValueError(f"Extracted CROPGRIDS file failed magic validation: {dst_path}")
                part_path.replace(dst_path)
            except Exception:
                part_path.unlink(missing_ok=True)
                raise


def _align_to_reference_grid(
    lons: np.ndarray,
    lats: np.ndarray,
    arr: np.ndarray,
    ref_lons: np.ndarray,
    ref_lats: np.ndarray,
) -> np.ndarray:
    if (
        len(lons) == len(ref_lons)
        and len(lats) == len(ref_lats)
        and np.allclose(lons, ref_lons, atol=1e-4)
        and np.allclose(lats, ref_lats, atol=1e-4)
    ):
        return arr

    aligned = np.full((len(ref_lats), len(ref_lons)), np.nan, dtype=np.float32)
    lon_map = {round(float(v), 4): idx for idx, v in enumerate(ref_lons)}
    lat_map = {round(float(v), 4): idx for idx, v in enumerate(ref_lats)}
    src_rows, dst_rows = [], []
    for r, lat_v in enumerate(lats):
        dst_r = lat_map.get(round(float(lat_v), 4))
        if dst_r is not None:
            src_rows.append(r)
            dst_rows.append(dst_r)
    src_cols, dst_cols = [], []
    for c, lon_v in enumerate(lons):
        dst_c = lon_map.get(round(float(lon_v), 4))
        if dst_c is not None:
            src_cols.append(c)
            dst_cols.append(dst_c)
    if src_rows and src_cols:
        aligned[np.ix_(dst_rows, dst_cols)] = arr[np.ix_(src_rows, src_cols)]
    return aligned


def fetch_cropgrids_sea(
    crops_cfg: list[dict[str, Any]],
    bbox: tuple[float, float, float, float],
    raw_dir: Path,
    min_harv_area_ha: float = 5.0,
    overwrite: bool = False,
    adaptive_p90_cap: bool = True,
) -> pd.DataFrame:
    """Selectively fetch CROPGRIDS v1.08 NetCDF files and assemble active cropland labels in bbox."""
    cg_crops = [entry for entry in crops_cfg if entry.get("cropgrids_name")]
    if not cg_crops:
        return pd.DataFrame(columns=["cell_lon", "cell_lat", "total_cropland_ha"])

    raw_dir = Path(raw_dir)
    raw_dir.mkdir(parents=True, exist_ok=True)

    crop_paths: list[tuple[str, str, Path]] = []
    missing: list[tuple[str, Path]] = []
    for entry in cg_crops:
        crop_id = str(entry["crop_id"])
        cg_name = str(entry["cropgrids_name"])
        nc_path = raw_dir / f"CROPGRIDSv1.08_{cg_name}.nc"
        crop_paths.append((crop_id, cg_name, nc_path))
        if overwrite or not _has_valid_nc_magic(nc_path):
            missing.append((cg_name, nc_path))

    if missing:
        _extract_missing_nc_files(missing)

    ref_lons: np.ndarray | None = None
    ref_lats: np.ndarray | None = None
    crop_arrays: dict[str, np.ndarray] = {}

    for crop_id, _cg_name, nc_path in crop_paths:
        lons, lats, arr = read_cropgrids_nc(nc_path, bbox)
        if ref_lons is None or ref_lats is None:
            ref_lons = lons
            ref_lats = lats
            aligned = arr
        else:
            aligned = _align_to_reference_grid(lons, lats, arr, ref_lons, ref_lats)
        crop_arrays[crop_id] = np.where(
            np.isfinite(aligned) & (aligned > 0.0), aligned, 0.0
        ).astype(np.float32)

    assert ref_lons is not None and ref_lats is not None
    if len(ref_lons) == 0 or len(ref_lats) == 0:
        cols = ["cell_lon", "cell_lat", "total_cropland_ha"]
        for crop_id, _, _ in crop_paths:
            cols.extend([crop_id, f"harv_{crop_id}"])
        return pd.DataFrame(columns=cols)

    total_cropland = np.zeros((len(ref_lats), len(ref_lons)), dtype=np.float32)
    for arr in crop_arrays.values():
        total_cropland += arr

    active_mask = total_cropland > 0.0
    lon_grid, lat_grid = np.meshgrid(ref_lons, ref_lats)

    data: dict[str, Any] = {
        "cell_lon": np.round(lon_grid[active_mask], 4),
        "cell_lat": np.round(lat_grid[active_mask], 4),
        "total_cropland_ha": total_cropland[active_mask].astype(np.float32),
    }
    base_thr = float(min_harv_area_ha)
    for crop_id, _, _ in crop_paths:
        harv_vals = crop_arrays[crop_id][active_mask].astype(np.float32)
        if adaptive_p90_cap and base_thr > 5.0:
            nz = harv_vals[harv_vals > 0.0]
            p90 = float(np.percentile(nz, 90)) if nz.size > 0 else 5.0
            eff_thr = max(5.0, min(base_thr, p90))
        else:
            eff_thr = base_thr
        data[crop_id] = (harv_vals >= eff_thr).astype(np.int8)
        data[f"harv_{crop_id}"] = harv_vals

    return pd.DataFrame(data)
