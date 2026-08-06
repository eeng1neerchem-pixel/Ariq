"""M4c -- emit static GeoJSON/JSON for the frontend.

Everything the dashboard needs, precomputed. The site makes zero network calls
at demo time: assume the venue wifi has failed.
"""
from __future__ import annotations

import json
import pickle

import geopandas as gpd
import numpy as np
import pandas as pd
import yaml
from shapely.geometry import Point

from common import CONFIG, INTERIM, RAW, WEB_DATA, load_config, log

CFG = load_config("aoi")
NET = load_config("network")
CRS = CFG["projection"]["working_crs"]
SIMPLIFY_M = 8.0     # below the 10 m pixel the parcels were derived from


def write(obj, name: str) -> None:
    WEB_DATA.mkdir(parents=True, exist_ok=True)
    p = WEB_DATA / name
    p.write_text(json.dumps(obj, separators=(",", ":")))
    log(f"  {name}  {p.stat().st_size / 1e6:.2f} MB", 1)


def main() -> None:
    log("=" * 68)
    log("Ariq M4c -- export for the dashboard")
    log("=" * 68)

    fields = gpd.read_parquet(INTERIM / "fields_networked.parquet")
    decades = pd.read_csv(INTERIM / "decades.csv")
    labels = list(decades.decade)
    with open(INTERIM / "network.pkl", "rb") as fh:
        blob = pickle.load(fh)
    D, head = blob["graph"], blob["headworks"]

    # written by 06_optimize as a plain frame; it carries no geometry
    sched_ids = pd.read_parquet(INTERIM / "schedule_fields.parquet")
    base = np.load(INTERIM / "schedule_baseline.npy")
    # The equal-BUDGET schedule, not the equal-service one: the comparison view
    # is "same water, spent differently", so the ledger must show the schedule
    # that spends the baseline's own budget.
    opt = np.load(INTERIM / "schedule_equal_budget.npy")
    smap = {fid: i for i, fid in enumerate(sched_ids.field_id)}

    # Per-field service comes from the model, never recomputed in the browser:
    # the frontend cannot see initial soil storage and would understate it.
    svc = pd.read_csv(INTERIM / "field_service.csv").set_index("field_id")

    log("\nfields")
    f = fields.to_crs("EPSG:4326").copy()
    f["geometry"] = f.geometry.simplify(SIMPLIFY_M / 111000, preserve_topology=True)
    feats = []
    for _, r in f.iterrows():
        i = smap.get(r.field_id)
        dem = [round(float(r[f"demand_m3_{l}"])) for l in labels]
        props = {
            "id": r.field_id,
            "crop": r.crop_type_inferred,
            "seq": r.crop_sequence,
            "ha": round(float(r.area_ha), 2),
            "src": r.source,
            "m3_ha": round(float(r.gross_m3_per_ha)),
            "eff": round(float(r.delivery_efficiency), 3),
            "dist": round(float(r.dist_to_canal_m)),
            "cmd": bool(r.in_command_area),
            "demand": dem,
            "base": [round(float(x)) for x in base[i]] if i is not None else None,
            "opt": [round(float(x)) for x in opt[i]] if i is not None else None,
            "svcB": round(float(svc.svc_base[r.field_id]), 4)
            if r.field_id in svc.index else None,
            "svcO": round(float(svc.svc_opt[r.field_id]), 4)
            if r.field_id in svc.index else None,
        }
        feats.append({"type": "Feature", "properties": props,
                      "geometry": json.loads(gpd.GeoSeries([r.geometry]).to_json())
                      ["features"][0]["geometry"]})
    write({"type": "FeatureCollection", "features": feats}, "fields.geojson")

    log("\nnetwork")
    rows = []
    for u, v, d in D.edges(data=True):
        rows.append({"geometry": d["geometry"], "order": d["order"],
                     "km": round(d["length_m"] / 1000, 3),
                     "loss": d["loss_pct_per_km"],
                     "cap": d["capacity_m3s"],
                     "frac": round(d["downstream_fraction"], 4),
                     "name": d.get("name")})
    g = gpd.GeoDataFrame(rows, crs=CRS).to_crs("EPSG:4326")
    write(json.loads(g.to_json()), "network.geojson")

    hw = gpd.GeoSeries([Point(head)], crs=CRS).to_crs("EPSG:4326")
    write(json.loads(hw.to_json()), "headworks.geojson")

    district = gpd.read_file(RAW / "aoi" / "district.geojson")
    write(json.loads(district.to_json()), "district.geojson")

    log("\nresults")
    curve = pd.read_csv(INTERIM / "service_curve.csv")
    sens_path = INTERIM / "sensitivity.csv"
    sens = pd.read_csv(sens_path) if sens_path.exists() else None

    cmd = fields[fields.in_command_area]
    results = {
        "district": CFG["district"]["name"],
        "season": {"start": str(CFG["season"]["start"]),
                   "end": str(CFG["season"]["end"]), "decades": labels},
        "area": {
            "district_ha": round(float(fields.area_ha.sum() / 0.423), 0),
            "farmland_ha": round(float(fields.area_ha.sum())),
            "command_ha": round(float(cmd.area_ha.sum())),
            "fields_total": int(len(fields)),
            "fields_command": int(len(cmd)),
        },
        "network": {
            "km_total": round(sum(d["length_m"] for *_, d in D.edges(data=True)) / 1000, 1),
            "reaches": D.number_of_edges(),
            "by_order": {o: round(sum(d["length_m"] for *_, d in D.edges(data=True)
                                      if d["order"] == o) / 1000, 1)
                         for o in ("main", "distributary", "field_ditch")},
            "median_delivery_efficiency": round(float(cmd.delivery_efficiency.median()), 3),
        },
        "service_curve": curve.to_dict(orient="records"),
        "weather": {"et0_mm": [round(float(x), 1) for x in decades.et0_mm],
                    "rain_mm": [round(float(x), 1) for x in decades.rain_mm],
                    "rain_eff_mm": [round(float(x), 1) for x in decades.rain_eff_mm]},
    }
    if sens is not None:
        sv = sens.saving * 100
        q = lambda s, p: round(float(s.quantile(p)), 3)  # noqa: E731
        results["headline"] = {
            # PRIMARY: same water, what does it buy the worst-served field.
            # Robust across the sweep -- the band never approaches the
            # baseline, unlike the equal-service saving below.
            "primary": {
                "claim": "same water, worst-served field",
                "budget_mm3": round(float(sens.baseline_m3.median() / 1e6), 1),
                "baseline_worst": q(sens.base_min_service, .5),
                "optimized_worst": q(sens.eb_min_service, .5),
                "optimized_worst_p10": q(sens.eb_min_service, .10),
                "optimized_worst_p90": q(sens.eb_min_service, .90),
                "baseline_p10_field": q(sens.base_p10_service, .5),
                "baseline_ha_below_70": round(float(sens.base_ha_below_70.median())),
                "yield_loss_baseline": q(sens.base_yield_loss, .5),
                "yield_loss_optimized": q(sens.eb_yield_loss, .5),
            },
            # SECONDARY: saving at equal mean service. Reported with its
            # weakness stated -- see ASSUMPTIONS.md section 8. The band
            # crosses zero because the comparison structurally cancels.
            "secondary": {
                "claim": "saving at equal mean service (structurally cancels)",
                "saving_median_pct": round(float(sv.median()), 1),
                "saving_p10_pct": round(float(sv.quantile(.10)), 1),
                "saving_p90_pct": round(float(sv.quantile(.90)), 1),
                "saving_min_pct": round(float(sv.min()), 1),
                "saving_max_pct": round(float(sv.max()), 1),
                "caveat": (
                    "Baseline withdrawal is pinned to the published norm and "
                    "does not respond to the seepage assumption, while "
                    "optimized withdrawal does. Measured standard deviation of "
                    "baseline withdrawal across the sweep: exactly zero."),
            },
            "n_samples": int(len(sens)),
            "drivers": {c: round(float(sens[c].corr(sens.saving, method="spearman")), 2)
                        for c in ["conveyance_loss_scale", "capacity_scale",
                                  "application_efficiency", "et0_multiplier",
                                  "availability_multiplier"]},
        }
    write(results, "results.json")

    log("\nprovenance")
    with open(CONFIG / "provenance.yaml") as fh:
        write(yaml.safe_load(fh), "provenance.json")

    total = sum(p.stat().st_size for p in WEB_DATA.glob("*"))
    log(f"\ntotal {total / 1e6:.1f} MB in {WEB_DATA}")


if __name__ == "__main__":
    main()
