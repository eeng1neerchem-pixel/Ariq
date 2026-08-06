"""M2b -- decadal NDVI per parcel, and crop typing without labels.

Extraction is done by rasterizing parcels once to a label grid and reducing
each date with bincount, rather than looping polygons over rasters.

Crop typing is K-means on the normalized phenology curve, with clusters named
afterwards by matching their mean curve to published phenology. There is no
ground truth for this district, so this is DERIVED and UNVALIDATED: no
classification accuracy is computed or claimed anywhere.
"""
from __future__ import annotations

import json
from datetime import date

import geopandas as gpd
import matplotlib
import numpy as np
import pandas as pd

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import rasterio  # noqa: E402
from rasterio.features import rasterize  # noqa: E402
from sklearn.cluster import KMeans  # noqa: E402

from common import INTERIM, ROOT, load_config, log, season_decades  # noqa: E402
from rasters import available_dates, grid_profile, read_ndvi  # noqa: E402

CFG = load_config("aoi")
PCFG = load_config("processing")
CT = PCFG["crop_typing"]
MIN_FRAC = PCFG["ndvi"]["min_valid_pixel_fraction"]
CRS = CFG["projection"]["working_crs"]


def extract_series(parcels: gpd.GeoDataFrame) -> pd.DataFrame:
    """Mean NDVI per parcel per date. NaN where too few clear pixels."""
    prof = grid_profile()
    shapes = ((geom, i + 1) for i, geom in enumerate(parcels.geometry))
    labels = rasterize(shapes, out_shape=(prof["height"], prof["width"]),
                       transform=prof["transform"], fill=0, dtype=np.int32)
    n = len(parcels)
    px_total = np.bincount(labels.ravel(), minlength=n + 1)[1:]
    log(f"rasterized {n} parcels, {px_total.sum():,} pixels "
        f"(median {int(np.median(px_total))} px/parcel)", 1)

    flat = labels.ravel()
    dates = available_dates()
    out = {}
    for i, d in enumerate(dates, 1):
        ndvi, valid = read_ndvi(d)
        good = valid & np.isfinite(ndvi)
        w = np.where(good, ndvi, 0.0).ravel().astype(np.float64)
        cnt = np.bincount(flat, weights=good.ravel().astype(np.float64),
                          minlength=n + 1)[1:]
        tot = np.bincount(flat, weights=w, minlength=n + 1)[1:]
        with np.errstate(invalid="ignore", divide="ignore"):
            mean = tot / cnt
        frac = np.divide(cnt, px_total, out=np.zeros_like(cnt),
                         where=px_total > 0)
        out[d] = np.where(frac >= MIN_FRAC, mean, np.nan)
        if i % 10 == 0 or i == len(dates):
            log(f"  {i}/{len(dates)} dates", 1)
    return pd.DataFrame(out, index=parcels.field_id.values)


def to_decades(series: pd.DataFrame) -> pd.DataFrame:
    """Average observations within each decade, then interpolate the gaps."""
    s = CFG["season"]
    y0, m0, d0 = map(int, str(s["start"]).split("-"))
    y1, m1, d1 = map(int, str(s["end"]).split("-"))
    decs = season_decades(date(y0, m0, d0), date(y1, m1, d1))

    cols, empty = [], []
    for label, first, last in decs:
        member = [c for c in series.columns if first <= c <= last]
        if member:
            cols.append(series[member].mean(axis=1).rename(label))
        else:
            cols.append(pd.Series(np.nan, index=series.index, name=label))
            empty.append(label)
    dec = pd.concat(cols, axis=1)

    n_before = int(dec.isna().sum().sum())
    dec = dec.interpolate(axis=1, limit_direction="both")
    log(f"decadal grid {dec.shape[0]} parcels x {dec.shape[1]} decades", 1)
    if empty:
        log(f"  decades with no usable scene, interpolated: "
            f"{', '.join(empty)}", 1)
    log(f"  interpolated {n_before:,} of {dec.size:,} parcel-decade cells "
        f"({n_before / dec.size * 100:.1f}%)", 1)
    return dec


def decade_month(label: str) -> int:
    return int(label.split("-")[1])


def name_clusters(centers: pd.DataFrame) -> dict:
    """Match each cluster's mean curve to published phenology.

    Winter wheat peaks Apr-May and is harvested by late June; cotton is planted
    late April and peaks Jul-Aug; orchards hold high NDVI all season.
    """
    months = np.array([decade_month(c) for c in centers.columns])
    early = np.isin(months, CT["early_window_months"])
    late = np.isin(months, CT["late_window_months"])
    sig = CT["signatures"]

    dc = CT["double_crop"]
    first_w = np.isin(months, dc["first_peak_months"])
    second_w = np.isin(months, dc["second_peak_months"])
    trough_w = np.isin(months, dc["trough_months"])
    per = CT["perennial"]

    names = {}
    scored = []
    for cid, row in centers.iterrows():
        v = row.values
        scored.append({
            "cid": cid, "mean": float(v.mean()), "peak": float(v.max()),
            "floor": float(v.min()),
            "peak_month": int(months[int(np.argmax(v))]),
            "early": float(v[early].mean()), "late": float(v[late].mean()),
            "p1": float(v[first_w].max()), "p2": float(v[second_w].max()),
            "trough": float(v[trough_w].min()),
        })

    for s in sorted(scored, key=lambda x: -x["mean"]):
        cid = s["cid"]
        if s["mean"] < CT["fallow_max_season_mean_ndvi"]:
            names[cid] = "fallow_bare"
            continue

        # Two separated peaks on one parcel = two crops in one season.
        lower_peak = min(s["p1"], s["p2"])
        is_double = (s["trough"] <= lower_peak * dc["max_trough_fraction"]
                     and s["p2"] >= s["p1"] * dc["min_second_peak_fraction"]
                     and s["p1"] >= s["peak"] * CT["senescence_fraction"])
        # Never senesces -> perennial cover. Orchard and lucerne are
        # indistinguishable from NDVI shape, so the label stays hedged.
        is_perennial = s["floor"] >= s["peak"] * per["min_floor_fraction"]
        is_wheat = (s["peak_month"] in sig["winter_wheat"]["peak_months"]
                    and s["late"] < s["peak"] * CT["senescence_fraction"])
        is_cotton = (s["peak_month"] in sig["cotton"]["peak_months"]
                     and s["early"] < s["late"])

        if is_double:
            names[cid] = "winter_wheat_then_second_crop"
        elif is_perennial:
            names[cid] = "perennial_orchard_or_lucerne"
        elif is_wheat:
            names[cid] = "winter_wheat"
        elif is_cotton:
            names[cid] = "cotton"
        else:
            names[cid] = "other_summer_crop"

    # Disambiguate repeats so field counts stay per-cluster traceable.
    seen: dict[str, int] = {}
    for cid in sorted(names):
        base = names[cid]
        seen[base] = seen.get(base, 0) + 1
        if seen[base] > 1:
            names[cid] = f"{base}_{seen[base]}"
    return names


def plot_curves(centers, names, counts, out_path):
    fig, ax = plt.subplots(figsize=(11, 5.5))
    x = np.arange(centers.shape[1])
    for cid, row in centers.iterrows():
        ax.plot(x, row.values, lw=2,
                label=f"{names[cid]}  (n={counts.get(cid, 0)})")
    ax.set_xticks(x[::3])
    ax.set_xticklabels([c[:7] for c in centers.columns][::3], rotation=45,
                       ha="right", fontsize=8)
    ax.set_ylabel("mean NDVI")
    ax.set_title("Mean phenology per cluster, Mirzachul district, 2025 season\n"
                 "inferred from NDVI only - no ground truth, unvalidated",
                 fontsize=10)
    ax.grid(alpha=.3, lw=.5)
    ax.legend(fontsize=8, frameon=False)
    fig.tight_layout()
    fig.savefig(out_path, dpi=140)
    log(f"wrote {out_path}", 1)


def main() -> None:
    log("=" * 68)
    log("Ariq M2b -- decadal NDVI and crop typing")
    log("=" * 68)

    parcels = gpd.read_parquet(INTERIM / "parcels.parquet")
    log(f"\n{len(parcels)} parcels from 02_fields")

    log("\nextracting NDVI per parcel per date")
    series = extract_series(parcels)

    log("\nbuilding decadal series")
    dec = to_decades(series)

    log("\nclustering phenology")
    # Normalize each curve to its own range so clustering keys on SHAPE
    # (when the crop grows) rather than on absolute vigour.
    arr = dec.values
    lo = np.nanmin(arr, axis=1, keepdims=True)
    hi = np.nanmax(arr, axis=1, keepdims=True)
    norm = (arr - lo) / np.where(hi - lo < 1e-6, 1.0, hi - lo)
    norm = np.nan_to_num(norm, nan=0.0)

    km = KMeans(n_clusters=CT["n_clusters"], random_state=CT["random_state"],
                n_init=10).fit(norm)
    parcels["cluster"] = km.labels_

    centers = pd.DataFrame(
        [dec.values[km.labels_ == k].mean(axis=0) for k in range(CT["n_clusters"])],
        columns=dec.columns)
    names = name_clusters(centers)
    counts = pd.Series(km.labels_).value_counts().to_dict()
    parcels["crop_type_inferred"] = parcels.cluster.map(names)

    log("\nCLUSTERS (unvalidated - matched to published phenology by curve shape)")
    log("-" * 72)
    log(f"{'cluster':>7}  {'inferred crop':<20} {'n':>6} {'ha':>9} "
        f"{'peak':<9} {'mean':>6}")
    months = np.array([decade_month(c) for c in centers.columns])
    for cid, row in centers.iterrows():
        pm = int(months[int(np.argmax(row.values))])
        sub = parcels[parcels.cluster == cid]
        log(f"{cid:>7}  {names[cid]:<20} {len(sub):6d} {sub.area_ha.sum():9.0f} "
            f"{'month ' + str(pm):<9} {row.values.mean():6.2f}")

    outdir = ROOT / "docs" / "figures"
    outdir.mkdir(parents=True, exist_ok=True)
    plot_curves(centers, names, counts, outdir / "phenology_clusters.png")

    dec.columns = [f"ndvi_{c}" for c in dec.columns]
    out = parcels.join(dec, on="field_id") if "field_id" in parcels.index.names \
        else parcels.merge(dec, left_on="field_id", right_index=True)
    out.to_parquet(INTERIM / "parcels_ndvi.parquet")
    centers.to_csv(INTERIM / "cluster_centers.csv")
    log(f"\nwrote {INTERIM / 'parcels_ndvi.parquet'}")

    log("\nby inferred crop:")
    for crop, sub in out.groupby("crop_type_inferred"):
        log(f"  {crop:<22} {len(sub):5d} parcels  {sub.area_ha.sum():8.0f} ha", 1)


if __name__ == "__main__":
    main()
