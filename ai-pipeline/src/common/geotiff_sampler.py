from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, TiffImagePlugin, TiffTags

Image.MAX_IMAGE_PIXELS = None

TAG_MODEL_PIXEL_SCALE = 33550
TAG_MODEL_TIEPOINT = 33922
TAG_GDAL_NODATA = 42113
FLOAT32_SENTINEL_THRESHOLD = -1e30


def _parse_nodata(raw: object) -> float | None:
    if raw is None:
        return None
    if isinstance(raw, (tuple, list)):
        if not raw:
            return None
        raw = raw[0]
    if isinstance(raw, bytes):
        raw = raw.decode("ascii", errors="ignore")
    if isinstance(raw, str):
        cleaned = raw.strip().rstrip("\x00").strip()
        if not cleaned:
            return None
        try:
            val = float(cleaned)
        except ValueError:
            return None
    else:
        try:
            val = float(raw)
        except (TypeError, ValueError):
            return None
    return None if np.isnan(val) else val


def _extract_georef(im: Image.Image, path: Path) -> tuple[float, float, float, float, object]:
    tags = getattr(im, "tag_v2", None)
    if tags is None:
        raise ValueError(f"Missing TIFF metadata in {path}")

    scale = tags.get(TAG_MODEL_PIXEL_SCALE)
    tiepoint = tags.get(TAG_MODEL_TIEPOINT)
    if scale is None or len(scale) < 2 or tiepoint is None or len(tiepoint) < 6:
        raise ValueError(
            f"Missing GeoTIFF georeferencing tags (33550/33922) in {path}"
        )

    scale_x = float(scale[0])
    scale_y = float(scale[1])
    if scale_x <= 0.0 or scale_y <= 0.0:
        raise ValueError(f"Non-positive pixel scale ({scale_x}, {scale_y}) in {path}")

    i, j, _k, x0, y0, _z0 = (float(v) for v in tiepoint[:6])
    lon0 = x0 - i * scale_x
    lat0 = y0 + j * scale_y
    raw_nodata = tags.get(TAG_GDAL_NODATA)
    return lon0, lat0, scale_x, scale_y, raw_nodata


@dataclass
class GeoTiffRaster:
    data: np.ndarray
    lon0: float
    lat0: float
    scale_x: float
    scale_y: float
    nodata: float | None = None

    @property
    def shape(self) -> tuple[int, int]:
        return (int(self.data.shape[0]), int(self.data.shape[1]))

    @classmethod
    def from_file(cls, path: Path) -> GeoTiffRaster:
        path = Path(path)
        with Image.open(path) as im:
            lon0, lat0, scale_x, scale_y, raw_nodata = _extract_georef(im, path)
            data = np.asarray(im, dtype=np.float32)

        if data.ndim != 2:
            raise ValueError(f"Expected 2D GeoTIFF raster in {path}, got shape {data.shape}")

        return cls(
            data=data,
            lon0=lon0,
            lat0=lat0,
            scale_x=scale_x,
            scale_y=scale_y,
            nodata=_parse_nodata(raw_nodata),
        )

    def sample(
        self,
        lons: np.ndarray,
        lats: np.ndarray,
        nodata_values: tuple[float, ...] = (),
    ) -> np.ndarray:
        lons_arr = np.asarray(lons, dtype=np.float64).ravel()
        lats_arr = np.asarray(lats, dtype=np.float64).ravel()
        if lons_arr.shape != lats_arr.shape:
            raise ValueError("lons and lats must have the same length")

        out = np.full(lons_arr.shape, np.nan, dtype=np.float32)
        if lons_arr.size == 0:
            return out

        finite = np.isfinite(lons_arr) & np.isfinite(lats_arr)
        cols = np.full(lons_arr.shape, -1, dtype=np.int64)
        rows = np.full(lats_arr.shape, -1, dtype=np.int64)

        cols[finite] = np.floor((lons_arr[finite] - self.lon0) / self.scale_x).astype(np.int64)
        rows[finite] = np.floor((self.lat0 - lats_arr[finite]) / self.scale_y).astype(np.int64)

        height, width = self.shape
        in_bounds = finite & (cols >= 0) & (cols < width) & (rows >= 0) & (rows < height)
        if not np.any(in_bounds):
            return out

        vals = self.data[rows[in_bounds], cols[in_bounds]].astype(np.float32, copy=True)
        vals_f64 = vals.astype(np.float64)
        invalid = (~np.isfinite(vals)) | (vals <= FLOAT32_SENTINEL_THRESHOLD)

        if self.nodata is not None:
            if self.nodata <= FLOAT32_SENTINEL_THRESHOLD:
                invalid |= vals <= FLOAT32_SENTINEL_THRESHOLD
            else:
                invalid |= np.isclose(vals_f64, self.nodata, rtol=1e-5, atol=1e-6)

        for nd in nodata_values:
            if nd <= FLOAT32_SENTINEL_THRESHOLD:
                invalid |= vals <= FLOAT32_SENTINEL_THRESHOLD
            else:
                invalid |= np.isclose(vals_f64, float(nd), rtol=1e-5, atol=1e-6)

        vals[invalid] = np.nan
        out[in_bounds] = vals
        return out


def _resolve_pil_mode(src_mode: str, cropped: np.ndarray) -> tuple[np.ndarray, str]:
    if src_mode == "F" or cropped.dtype == np.float32:
        return np.ascontiguousarray(cropped, dtype=np.float32), "F"
    if src_mode == "I" or cropped.dtype == np.int32:
        return np.ascontiguousarray(cropped, dtype=np.int32), "I"
    if src_mode == "I;16" or cropped.dtype == np.uint16:
        return np.ascontiguousarray(cropped, dtype=np.uint16), "I;16"
    if src_mode == "L" or cropped.dtype == np.uint8:
        return np.ascontiguousarray(cropped, dtype=np.uint8), "L"
    if np.issubdtype(cropped.dtype, np.integer):
        return np.ascontiguousarray(cropped, dtype=np.int32), "I"
    return np.ascontiguousarray(cropped, dtype=np.float32), "F"


def clip_geotiff(
    src_path: Path,
    dst_path: Path,
    bbox: tuple[float, float, float, float],
) -> Path:
    src_path = Path(src_path)
    dst_path = Path(dst_path)
    min_lon, min_lat, max_lon, max_lat = bbox
    if min_lon >= max_lon or min_lat >= max_lat:
        raise ValueError(f"Invalid bounding box {bbox}")

    with Image.open(src_path) as im:
        lon0, lat0, scale_x, scale_y, raw_nodata = _extract_georef(im, src_path)
        src_mode = im.mode
        arr = np.array(im)

    if arr.ndim != 2:
        raise ValueError(f"Expected 2D GeoTIFF raster in {src_path}, got shape {arr.shape}")

    height, width = arr.shape
    col_start = max(0, min(width, int(np.floor((min_lon - lon0) / scale_x))))
    col_end = max(0, min(width, int(np.ceil((max_lon - lon0) / scale_x))))
    row_start = max(0, min(height, int(np.floor((lat0 - max_lat) / scale_y))))
    row_end = max(0, min(height, int(np.ceil((lat0 - min_lat) / scale_y))))

    if col_end <= col_start or row_end <= row_start:
        raise ValueError(f"Bounding box {bbox} does not intersect raster {src_path}")

    cropped, out_mode = _resolve_pil_mode(src_mode, arr[row_start:row_end, col_start:col_end])
    new_lon0 = lon0 + col_start * scale_x
    new_lat0 = lat0 - row_start * scale_y

    ifd = TiffImagePlugin.ImageFileDirectory_v2()
    ifd[TAG_MODEL_PIXEL_SCALE] = (scale_x, scale_y, 0.0)
    ifd.tagtype[TAG_MODEL_PIXEL_SCALE] = TiffTags.DOUBLE
    ifd[TAG_MODEL_TIEPOINT] = (0.0, 0.0, 0.0, new_lon0, new_lat0, 0.0)
    ifd.tagtype[TAG_MODEL_TIEPOINT] = TiffTags.DOUBLE

    if raw_nodata is not None:
        if isinstance(raw_nodata, (tuple, list)):
            nodata_str = str(raw_nodata[0]) if raw_nodata else ""
        elif isinstance(raw_nodata, bytes):
            nodata_str = raw_nodata.decode("ascii", errors="ignore").rstrip("\x00")
        else:
            nodata_str = str(raw_nodata).rstrip("\x00")
        if nodata_str:
            ifd[TAG_GDAL_NODATA] = nodata_str
            ifd.tagtype[TAG_GDAL_NODATA] = TiffTags.ASCII

    dst_path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(cropped, mode=out_mode).save(dst_path, format="TIFF", tiffinfo=ifd)
    return dst_path
