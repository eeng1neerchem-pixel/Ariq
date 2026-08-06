"""M1 -- data acquisition. Fetch and cache everything the pipeline needs.

Runs end to end from an empty cache and prints a summary of what was retrieved.
Every step is resumable: rerunning skips anything already on disk.

    python pipeline/01_fetch.py            # everything
    python pipeline/01_fetch.py --skip-s2  # everything except the imagery
"""
from __future__ import annotations

import argparse
import json
import os
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime

# Dates are fetched in parallel; the work is network-bound, not CPU-bound.
# Kept modest to stay well inside anonymous rate limits on the public bucket.
S2_WORKERS = 6

# Anonymous access to the public Sentinel-2 COG bucket, and stop GDAL from
# listing the whole bucket directory on every open.
os.environ.setdefault("AWS_NO_SIGN_REQUEST", "YES")
os.environ.setdefault("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
os.environ.setdefault("CPL_VSIL_CURL_ALLOWED_EXTENSIONS", ".tif,.TIF")
os.environ.setdefault("GDAL_HTTP_MAX_RETRY", "5")
os.environ.setdefault("GDAL_HTTP_RETRY_DELAY", "3")

import geopandas as gpd  # noqa: E402
import numpy as np  # noqa: E402
import rasterio  # noqa: E402
from rasterio.transform import from_origin  # noqa: E402
from rasterio.warp import Resampling, reproject, transform_bounds  # noqa: E402

from common import (RAW, http_get, load_config, log, overpass,  # noqa: E402
                    season_decades)

CFG = load_config("aoi")
BBOX = CFG["district"]["bbox"]
WORK_CRS = CFG["projection"]["working_crs"]
RES = CFG["projection"]["grid_resolution_m"]

GB_ADM2_URL = ("https://github.com/wmgeolab/geoBoundaries/raw/9469f09/"
               "releaseData/gbOpen/UZB/ADM2/geoBoundaries-UZB-ADM2.geojson")

SUMMARY: list[tuple[str, str, str]] = []


def record(layer: str, detail: str, extent: str) -> None:
    SUMMARY.append((layer, detail, extent))


# --------------------------------------------------------------------------
# 1. Admin boundary
# --------------------------------------------------------------------------
def fetch_aoi() -> gpd.GeoDataFrame:
    log("\n[1/5] Admin boundary (geoBoundaries ADM2)")
    src = RAW / "aoi" / "gb_uzb_adm2.geojson"
    http_get(GB_ADM2_URL, src, desc="geoBoundaries UZB ADM2")

    adm = gpd.read_file(src)[["shapeName", "geometry"]]
    name = CFG["district"]["geoboundaries_shapename"]
    sel = adm[adm.shapeName == name].to_crs(WORK_CRS)
    if sel.empty:
        raise RuntimeError(f"district {name!r} not found in geoBoundaries ADM2")
    # geoBoundaries repeats some shapeNames across regions; take the largest.
    sel = sel[sel.geometry.area == sel.geometry.area.max()]

    out = RAW / "aoi" / "district.geojson"
    sel.to_crs("EPSG:4326").to_file(out, driver="GeoJSON")
    km2 = sel.geometry.area.iloc[0] / 1e6
    log(f"  {name}: {km2:.0f} km2", 0)
    record("Admin boundary", f"{name} district (ADM2)", f"{km2:.0f} km2")
    return sel


# --------------------------------------------------------------------------
# 2. OSM canal network and farmland
# --------------------------------------------------------------------------
def fetch_osm() -> None:
    log("\n[2/5] OSM canal network and farmland (Overpass)")
    w, s, e, n = BBOX
    bbox_q = f"{s},{w},{n},{e}"
    types = "|".join(CFG["osm"]["waterway_types"])

    ways = overpass(
        f'[out:json][timeout:900];\nway["waterway"~"^({types})$"]({bbox_q});\nout geom;\n',
        RAW / "osm" / "waterways.json", CFG)
    by_type: dict[str, int] = defaultdict(int)
    for el in ways["elements"]:
        by_type[el.get("tags", {}).get("waterway", "?")] += 1
    detail = ", ".join(f"{k} {v}" for k, v in sorted(by_type.items()))
    log(f"  waterways: {len(ways['elements'])} ways ({detail})")
    record("Canal network", f"OSM waterways: {detail}",
           f"{len(ways['elements'])} ways")

    farm = overpass(
        f'[out:json][timeout:900];\nway["landuse"="farmland"]({bbox_q});\nout geom;\n',
        RAW / "osm" / "farmland.json", CFG)
    log(f"  farmland: {len(farm['elements'])} polygons")
    record("Field parcels", "OSM landuse=farmland",
           f"{len(farm['elements'])} polygons")


# --------------------------------------------------------------------------
# 3. Weather (ERA5 reanalysis via Open-Meteo)
# --------------------------------------------------------------------------
def fetch_weather() -> None:
    log("\n[3/5] Reference ET and rainfall (Open-Meteo / ERA5 reanalysis)")
    wc = CFG["weather"]
    url = (f"{wc['endpoint']}?latitude={wc['latitude']}&longitude={wc['longitude']}"
           f"&start_date={CFG['season']['start']}&end_date={CFG['season']['end']}"
           f"&daily={','.join(wc['daily_variables'])}&timezone={wc['timezone']}")
    dest = RAW / "weather" / "openmeteo_daily.json"
    http_get(url, dest, desc="Open-Meteo archive")

    d = json.loads(dest.read_text())["daily"]
    et0 = [x for x in d["et0_fao_evapotranspiration"] if x is not None]
    rain = [x for x in d["precipitation_sum"] if x is not None]
    log(f"  {len(d['time'])} days, {d['time'][0]} -> {d['time'][-1]}")
    log(f"  season ET0 {sum(et0):.0f} mm, rainfall {sum(rain):.0f} mm")
    record("Weather (ERA5)", f"ET0 {sum(et0):.0f} mm, rain {sum(rain):.0f} mm",
           f"{len(d['time'])} days")


# --------------------------------------------------------------------------
# 4. Terrain
# --------------------------------------------------------------------------
def fetch_dem() -> None:
    log("\n[4/5] Terrain (Copernicus DEM GLO-30)")
    base = CFG["dem"]["bucket_url"]
    for tile in CFG["dem"]["tiles"]:
        stem = f"Copernicus_DSM_COG_10_{tile}_DEM"
        http_get(f"{base}/{stem}/{stem}.tif", RAW / "dem" / f"{stem}.tif",
                 desc=stem)
        log(f"  {stem}.tif")
    record("Terrain", "Copernicus DEM GLO-30, 30 m",
           f"{len(CFG['dem']['tiles'])} tiles")


# --------------------------------------------------------------------------
# 5. Sentinel-2
# --------------------------------------------------------------------------
def target_grid():
    """Fixed 10 m grid in UTM 42N covering the district, snapped to the resolution."""
    w, s, e, n = transform_bounds("EPSG:4326", WORK_CRS, *BBOX, densify_pts=21)
    w, s = np.floor(w / RES) * RES, np.floor(s / RES) * RES
    e, n = np.ceil(e / RES) * RES, np.ceil(n / RES) * RES
    width, height = int((e - w) / RES), int((n - s) / RES)
    return from_origin(w, n, RES, RES), width, height


def search_scenes():
    from pystac_client import Client

    sc = CFG["sentinel2"]
    client = Client.open(sc["stac_endpoint"])
    items = list(client.search(
        collections=[sc["collection"]], bbox=BBOX,
        datetime=f"{CFG['season']['start']}/{CFG['season']['end']}",
        query={"eo:cloud_cover": {"lt": sc["max_cloud_cover"]}},
    ).items())

    by_date: dict[str, list] = defaultdict(list)
    for it in items:
        by_date[it.datetime.strftime("%Y-%m-%d")].append(it)
    return by_date


def mosaic_band(items, asset: str, transform, width, height, dtype, resampling):
    """Read one band from every overlapping tile and paste onto the target grid."""
    out = np.zeros((height, width), dtype=dtype)
    filled = np.zeros((height, width), dtype=bool)
    for it in items:
        if asset not in it.assets:
            continue
        with rasterio.open(it.assets[asset].href) as src:
            buf = np.zeros((height, width), dtype=dtype)
            reproject(
                source=rasterio.band(src, 1), destination=buf,
                src_transform=src.transform, src_crs=src.crs,
                dst_transform=transform, dst_crs=WORK_CRS,
                resampling=resampling, src_nodata=0, dst_nodata=0,
            )
            take = (~filled) & (buf > 0)
            out[take] = buf[take]
            filled |= take
    return out, filled


def fetch_s2() -> None:
    log("\n[5/5] Sentinel-2 L2A (red, nir, scl)")
    sc = CFG["sentinel2"]
    transform, width, height = target_grid()
    log(f"  target grid {width} x {height} px @ {RES} m ({WORK_CRS})")

    by_date = search_scenes()
    log(f"  {sum(len(v) for v in by_date.values())} scenes on "
        f"{len(by_date)} dates at <{sc['max_cloud_cover']}% cloud")

    profile = dict(driver="GTiff", width=width, height=height, crs=WORK_CRS,
                   transform=transform, compress="LZW", tiled=True,
                   blockxsize=512, blockysize=512)
    specs = [("red", "uint16", Resampling.bilinear),
             ("nir", "uint16", Resampling.bilinear),
             ("scl", "uint8", Resampling.nearest)]

    outdir = RAW / "s2"
    dates = sorted(by_date)

    def build_date(dstr: str):
        """Mosaic one date. Returns (dstr, status, coverage%)."""
        items = by_date[dstr]
        paths = {b: outdir / dstr / f"{b}.tif" for b, _, _ in specs}
        if all(p.exists() and p.stat().st_size > 0 for p in paths.values()):
            return dstr, "cached", None
        (outdir / dstr).mkdir(parents=True, exist_ok=True)
        cov = 0.0
        for band, dtype, rs in specs:
            arr, filled = mosaic_band(items, band, transform, width, height,
                                      dtype, rs)
            if band == "red":
                cov = filled.mean() * 100
            tmp = paths[band].with_suffix(".part")
            with rasterio.open(tmp, "w", count=1, dtype=dtype, nodata=0,
                               **profile) as dst:
                dst.write(arr, 1)
            tmp.replace(paths[band])
        return dstr, "wrote", cov

    # Each date is independent and the work is network-bound, so a thread pool
    # cuts wall-clock roughly linearly. GDAL dataset handles are opened inside
    # each worker, which is the thread-safe usage.
    done = skipped = failed = 0
    with ThreadPoolExecutor(max_workers=S2_WORKERS) as pool:
        futures = {pool.submit(build_date, d): d for d in dates}
        for i, fut in enumerate(as_completed(futures), 1):
            dstr = futures[fut]
            try:
                _, status, cov = fut.result()
            except Exception as e:  # noqa: BLE001 - one bad date must not stop the run
                failed += 1
                log(f"  [{i:3d}/{len(dates)}] {dstr}  FAILED: {e}", 1)
                continue
            if status == "cached":
                skipped += 1
                continue
            done += 1
            log(f"  [{i:3d}/{len(dates)}] {dstr}  {len(by_date[dstr])} tiles  "
                f"coverage {cov:5.1f}%", 1)

    log(f"  wrote {done} dates, {skipped} already cached"
        + (f", {failed} FAILED (rerun to retry)" if failed else ""))

    # Decadal coverage: the optimizer needs at least one usable scene per decade.
    y0, m0, d0 = map(int, str(CFG["season"]["start"]).split("-"))
    y1, m1, d1 = map(int, str(CFG["season"]["end"]).split("-"))
    decs = season_decades(date(y0, m0, d0), date(y1, m1, d1))
    have = {dstr: True for dstr in by_date}
    empty = []
    for label, first, last in decs:
        if not any(first <= datetime.strptime(k, "%Y-%m-%d").date() <= last
                   for k in have):
            empty.append(label)
    log(f"  decades covered: {len(decs) - len(empty)}/{len(decs)}"
        + (f"  EMPTY: {', '.join(empty)}" if empty else ""))
    record("Sentinel-2 L2A", f"{len(dates)} dates, <{sc['max_cloud_cover']}% cloud",
           f"{len(decs) - len(empty)}/{len(decs)} decades")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-s2", action="store_true",
                    help="skip imagery (the slow part)")
    args = ap.parse_args()

    log("=" * 68)
    log(f"Ariq M1 -- fetching {CFG['district']['name']} district, "
        f"{CFG['district']['region']} region")
    log(f"season {CFG['season']['start']} to {CFG['season']['end']}")
    log("=" * 68)

    fetch_aoi()
    fetch_osm()
    fetch_weather()
    fetch_dem()
    if args.skip_s2:
        log("\n[5/5] Sentinel-2 SKIPPED (--skip-s2)")
    else:
        fetch_s2()

    log("\n" + "=" * 68)
    log("RETRIEVED")
    log("=" * 68)
    log(f"{'layer':<18} {'detail':<40} {'extent':<22}")
    log("-" * 82)
    for layer, detail, extent in SUMMARY:
        log(f"{layer:<18} {detail:<40} {extent:<22}")
    log("-" * 82)

    total = sum(f.stat().st_size for f in RAW.rglob("*") if f.is_file())
    log(f"cache: {total / 1e9:.2f} GB in {RAW}")


if __name__ == "__main__":
    main()
