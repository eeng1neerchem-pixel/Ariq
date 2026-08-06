"""Tune the felzenszwalb scale/min_size against what we actually want:
sub-parcels the size of real fields, with most of the block's area retained.

Reports, per setting: segments produced, median segment size, and the share of
block area that survives the parcel filter. Area retention is the number that
matters -- a setting that produces pretty segments but throws away half the
irrigated land is useless to a water allocation model.
"""
from __future__ import annotations

import warnings

import geopandas as gpd
import numpy as np

warnings.filterwarnings("ignore")

import importlib.util  # noqa: E402
from pathlib import Path  # noqa: E402

from common import RAW, load_config, log  # noqa: E402
from rasters import grid_profile  # noqa: E402

spec = importlib.util.spec_from_file_location(
    "fields", Path(__file__).parent / "02_fields.py")
fields = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fields)

CFG = load_config("aoi")
PCFG = load_config("processing")
PAR = PCFG["parcels"]
CRS = CFG["projection"]["working_crs"]

district = gpd.read_file(RAW / "aoi" / "district.geojson").to_crs(CRS)
poly = district.geometry.iloc[0]
farm = fields.load_farmland(poly)
big = farm[farm.area_ha > PCFG["segmentation"]["oversize_threshold_ha"]]

# a spread of block sizes, not just the biggest
sample = big.sort_values("area_ha").iloc[::max(len(big) // 12, 1)].head(12)
log(f"tuning on {len(sample)} blocks, {sample.area_ha.sum():.0f} ha "
    f"(median block {sample.area_ha.median():.0f} ha)\n")

dates = fields.pick_composite_dates()
profile = grid_profile()
composite = fields.build_composite(dates)

log(f"{'target':>7} {'compact':>8} {'segs':>6} {'med_ha':>7} {'kept':>6} "
    f"{'area_kept':>10} {'retain%':>8}")
log("-" * 62)

for target_ha in [10.0, 18.0, 30.0]:
    for compact in [0.05, 0.12, 0.5]:
        PCFG["segmentation"]["target_field_ha"] = target_ha
        PCFG["segmentation"]["slic_compactness"] = compact
        fields.SEG = PCFG["segmentation"]

        segs = []
        for _, row in sample.iterrows():
            segs += fields.split_block(row.geometry, composite,
                                       profile["transform"], profile)
        gs = gpd.GeoSeries(segs, crs=CRS)
        ha = gs.area / 1e4
        comp = gs.map(fields.compactness)
        keep = ((ha >= PAR["min_area_ha"]) & (ha <= PAR["max_area_ha"]) &
                (comp >= PAR["min_compactness"]))
        retain = ha[keep].sum() / sample.area_ha.sum() * 100
        log(f"{target_ha:7.0f} {compact:8.2f} {len(gs):6d} {ha.median():7.1f} "
            f"{keep.sum():6d} {ha[keep].sum():10.0f} {retain:7.1f}%")
