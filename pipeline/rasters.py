"""Reading the cached Sentinel-2 stack and turning it into NDVI.

Shared by 02_fields.py (segmentation composite) and 03_phenology.py (full
decadal series), so the reflectance handling lives in exactly one place.
"""
from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import numpy as np
import rasterio

from common import RAW, load_config

PCFG = load_config("processing")
_SCL_VALID = np.array(PCFG["scl"]["valid_classes"], dtype=np.uint8)
_SCALE = PCFG["ndvi"]["reflectance_scale"]
_OFFSET = PCFG["ndvi"]["reflectance_offset"]
_OFFSET_FROM = datetime.strptime(str(PCFG["ndvi"]["offset_applies_from"]),
                                 "%Y-%m-%d").date()
_CLIP_LO, _CLIP_HI = PCFG["ndvi"]["clip_range"]

S2 = RAW / "s2"


def available_dates() -> list[date]:
    """Cached dates that have all three bands on disk."""
    out = []
    for d in sorted(S2.iterdir()):
        if not d.is_dir():
            continue
        if all((d / f"{b}.tif").exists() for b in ("red", "nir", "scl")):
            out.append(datetime.strptime(d.name, "%Y-%m-%d").date())
    return out


def grid_profile() -> dict:
    """Transform/CRS/shape of the common grid. All dates share it by construction."""
    d = available_dates()[0]
    with rasterio.open(S2 / d.isoformat() / "red.tif") as src:
        return {"transform": src.transform, "crs": src.crs,
                "width": src.width, "height": src.height}


def _to_reflectance(raw: np.ndarray, when: date) -> np.ndarray:
    """Scale DN to reflectance, applying the baseline-04.00 offset when due."""
    x = raw.astype(np.float32)
    if when >= _OFFSET_FROM:
        x += _OFFSET
    return x / _SCALE


def read_ndvi(when: date, window=None) -> tuple[np.ndarray, np.ndarray]:
    """Return (ndvi, valid) for one date. Invalid pixels are NaN in ndvi.

    valid combines the SCL cloud mask with the tile-coverage mask -- dates
    where the district is only partly covered are normal here, because the
    AOI straddles four MGRS tiles.
    """
    day = S2 / when.isoformat()
    kw = {"window": window} if window is not None else {}
    with rasterio.open(day / "red.tif") as src:
        red_raw = src.read(1, **kw)
    with rasterio.open(day / "nir.tif") as src:
        nir_raw = src.read(1, **kw)
    with rasterio.open(day / "scl.tif") as src:
        scl = src.read(1, **kw)

    covered = (red_raw > 0) & (nir_raw > 0)
    clear = np.isin(scl, _SCL_VALID)
    valid = covered & clear

    red = _to_reflectance(red_raw, when)
    nir = _to_reflectance(nir_raw, when)
    denom = nir + red
    with np.errstate(invalid="ignore", divide="ignore"):
        ndvi = (nir - red) / denom
    ndvi = np.where(valid & (denom > 0), ndvi, np.nan)
    ndvi = np.clip(ndvi, _CLIP_LO, _CLIP_HI)
    return ndvi.astype(np.float32), valid


def coverage(when: date) -> float:
    """Fraction of the grid with usable pixels on this date."""
    _, valid = read_ndvi(when)
    return float(valid.mean())
