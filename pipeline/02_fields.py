"""M2a -- derive field parcels.

Hybrid approach. OSM farmland supplies the crop mask and the surveyed outer
boundaries; the oversized blocks inside it are subdivided by segmenting a
multi-temporal NDVI composite. Fields under different crops separate on their
phenology, which a single-date image cannot see.

OSM alone yields only ~282 usable parcels here and discards ~20,000 ha of
irrigated land locked inside 186 aggregated blocks, so subdividing is not
optional. Sub-parcel boundaries are DERIVED, not surveyed, and are tagged so.
"""
from __future__ import annotations

import json
from collections import defaultdict

import geopandas as gpd
import numpy as np
import rasterio
from rasterio.features import geometry_mask, shapes
from shapely.geometry import Polygon, shape
from skimage.segmentation import slic

from common import INTERIM, RAW, load_config, log
from rasters import available_dates, coverage, grid_profile, read_ndvi

CFG = load_config("aoi")
PCFG = load_config("processing")
SEG = PCFG["segmentation"]
PAR = PCFG["parcels"]
CRS = CFG["projection"]["working_crs"]


def pick_composite_dates() -> list:
    """Best-covered date in each configured month."""
    by_month = defaultdict(list)
    for d in available_dates():
        if d.month in SEG["composite_months"]:
            by_month[d.month].append(d)
    chosen = []
    for m in sorted(by_month):
        best = max(by_month[m], key=coverage)
        chosen.append(best)
        log(f"month {m:02d}: {best} (coverage {coverage(best) * 100:.0f}%)", 1)
    return chosen


def build_composite(dates) -> np.ndarray:
    """(H, W, n_dates) NDVI stack, NaN where cloudy or uncovered."""
    bands = []
    for d in dates:
        ndvi, _ = read_ndvi(d)
        bands.append(ndvi)
    return np.stack(bands, axis=-1)


def load_farmland(district) -> gpd.GeoDataFrame:
    raw = json.loads((RAW / "osm" / "farmland.json").read_text())
    rows = []
    for el in raw["elements"]:
        g = el.get("geometry")
        if not g or len(g) < 4:
            continue
        p = Polygon([(q["lon"], q["lat"]) for q in g])
        if p.is_valid and not p.is_empty:
            rows.append({"osm_id": el["id"], "geometry": p})
    gdf = gpd.GeoDataFrame(rows, crs="EPSG:4326").to_crs(CRS)
    gdf = gdf[gdf.intersects(district)].copy()
    gdf["geometry"] = gdf.geometry.intersection(district)
    gdf = gdf.explode(index_parts=False)
    gdf = gdf[(gdf.geom_type == "Polygon") & (~gdf.geometry.is_empty)]
    gdf["area_ha"] = gdf.geometry.area / 1e4
    return gdf.reset_index(drop=True)


def compactness(geom) -> float:
    """Polsby-Popper: 4*pi*A / P^2. 1.0 is a circle, slivers approach 0."""
    p = geom.length
    return float(4 * np.pi * geom.area / (p * p)) if p > 0 else 0.0


def split_block(block, composite, transform, profile) -> list:
    """Segment one oversized block into sub-parcels."""
    minx, miny, maxx, maxy = block.bounds
    r0, c0 = rasterio.transform.rowcol(transform, minx, maxy)
    r1, c1 = rasterio.transform.rowcol(transform, maxx, miny)
    r0, c0 = max(int(r0) - 1, 0), max(int(c0) - 1, 0)
    r1 = min(int(r1) + 1, profile["height"])
    c1 = min(int(c1) + 1, profile["width"])
    if r1 - r0 < 4 or c1 - c0 < 4:
        return [block]

    win = composite[r0:r1, c0:c1, :]
    wt = rasterio.windows.transform(
        rasterio.windows.Window(c0, r0, c1 - c0, r1 - r0), transform)
    inside = geometry_mask([block], out_shape=(r1 - r0, c1 - c0),
                           transform=wt, invert=True)
    block_ha = block.area / 1e4
    n_seg = int(round(block_ha / SEG["target_field_ha"]))
    if n_seg < 2 or inside.sum() < 50:
        return [block]

    # SLIC needs finite input; fill gaps with the block's own median per date
    # so a cloud hole does not read as a field boundary.
    img = win.copy()
    for k in range(img.shape[-1]):
        band = img[..., k]
        med = np.nanmedian(band[inside]) if np.isfinite(band[inside]).any() else 0.0
        band[~np.isfinite(band)] = med
        img[..., k] = band
    lo, hi = np.nanpercentile(img, [2, 98])
    img = np.clip((img - lo) / (hi - lo + 1e-9), 0, 1).astype(np.float64)

    labels = slic(img, n_segments=n_seg, compactness=SEG["slic_compactness"],
                  sigma=SEG["sigma"], channel_axis=-1, mask=inside,
                  start_label=1, enforce_connectivity=True)
    labels = np.where(inside, labels, 0).astype(np.int32)

    out = []
    for geom, val in shapes(labels, mask=labels > 0, transform=wt):
        g = shape(geom)
        if g.is_valid and not g.is_empty:
            g = g.intersection(block)
            if not g.is_empty and g.geom_type == "Polygon":
                out.append(g)
    return out or [block]


def main() -> None:
    log("=" * 68)
    log("Ariq M2a -- field parcels")
    log("=" * 68)

    district = gpd.read_file(RAW / "aoi" / "district.geojson").to_crs(CRS)
    poly = district.geometry.iloc[0]

    log("\nselecting composite dates")
    dates = pick_composite_dates()
    log(f"\nbuilding {len(dates)}-date NDVI composite")
    profile = grid_profile()
    composite = build_composite(dates)
    log(f"  {composite.shape[0]} x {composite.shape[1]} px, "
        f"{composite.shape[2]} dates", 1)

    log("\nloading OSM farmland")
    farm = load_farmland(poly)
    small = farm[farm.area_ha <= SEG["oversize_threshold_ha"]]
    big = farm[farm.area_ha > SEG["oversize_threshold_ha"]]
    log(f"  {len(farm)} polygons, {farm.area_ha.sum():.0f} ha", 1)
    log(f"  {len(small)} at or under {SEG['oversize_threshold_ha']:.0f} ha "
        f"-> kept as surveyed", 1)
    log(f"  {len(big)} oversized blocks, {big.area_ha.sum():.0f} ha "
        f"-> subdividing", 1)

    records = []
    for _, row in small.iterrows():
        records.append({"geometry": row.geometry, "source": "osm",
                        "parent_osm_id": row.osm_id})

    log("\nsegmenting blocks")
    for i, (_, row) in enumerate(big.iterrows(), 1):
        for g in split_block(row.geometry, composite, profile["transform"],
                             profile):
            records.append({"geometry": g, "source": "segmented",
                            "parent_osm_id": row.osm_id})
        if i % 25 == 0 or i == len(big):
            log(f"  {i}/{len(big)} blocks -> {len(records)} parcels so far", 1)

    gdf = gpd.GeoDataFrame(records, crs=CRS)
    gdf["area_ha"] = gdf.geometry.area / 1e4
    gdf["compactness"] = gdf.geometry.map(compactness)

    before = len(gdf)
    keep = ((gdf.area_ha >= PAR["min_area_ha"]) &
            (gdf.area_ha <= PAR["max_area_ha"]) &
            (gdf.compactness >= PAR["min_compactness"]))
    dropped = gdf[~keep]
    gdf = gdf[keep].reset_index(drop=True)
    gdf["field_id"] = [f"F{i:05d}" for i in range(len(gdf))]

    log(f"\nfiltering: {before} -> {len(gdf)} parcels")
    log(f"  dropped {(dropped.area_ha < PAR['min_area_ha']).sum()} under "
        f"{PAR['min_area_ha']} ha", 1)
    log(f"  dropped {(dropped.area_ha > PAR['max_area_ha']).sum()} over "
        f"{PAR['max_area_ha']} ha", 1)
    log(f"  dropped {(dropped.compactness < PAR['min_compactness']).sum()} "
        f"as slivers (compactness < {PAR['min_compactness']})", 1)

    INTERIM.mkdir(parents=True, exist_ok=True)
    out = INTERIM / "parcels.parquet"
    gdf.to_parquet(out)

    by_src = gdf.groupby("source").agg(n=("field_id", "size"),
                                       ha=("area_ha", "sum"))
    log("\nRESULT")
    log("-" * 52)
    for src, r in by_src.iterrows():
        log(f"  {src:10s} {int(r.n):5d} parcels  {r.ha:9.0f} ha")
    log(f"  {'TOTAL':10s} {len(gdf):5d} parcels  {gdf.area_ha.sum():9.0f} ha")
    log(f"  irrigated share of district: "
        f"{gdf.area_ha.sum() / (poly.area / 1e4) * 100:.1f}%")
    q = gdf.area_ha.quantile([.1, .5, .9])
    log(f"  parcel size ha: p10 {q[.1]:.1f}  median {q[.5]:.1f}  "
        f"p90 {q[.9]:.1f}")
    log(f"\nwrote {out}")


if __name__ == "__main__":
    main()
