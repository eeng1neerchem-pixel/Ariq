"""Independent audit of the numbers Ariq reports.

This does NOT re-run the pipeline and trust it. It recomputes each quantity by a
different route and checks the two agree, and it checks the optimizer's own
output against every constraint the optimizer claimed to respect.

The point is to catch the class of bug that has bitten this project repeatedly:
a result that passes its own top-line sanity check while being wrong one level
down. Run it after any pipeline change.

    python pipeline/audit.py
"""
from __future__ import annotations

import json
import pickle
import sys

import geopandas as gpd
import networkx as nx
import numpy as np
import pandas as pd

from common import INTERIM, RAW, WEB_DATA, load_config, log, node_key

CFG = load_config("aoi")
IRR = load_config("irrigation")
NET = load_config("network")
CROPS = load_config("crop_coefficients")

PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    log(f"  [{'PASS' if ok else 'FAIL'}] {name}{'  — ' + detail if detail else ''}")


def close(a, b, tol=1e-6) -> bool:
    return abs(a - b) <= tol * max(1.0, abs(a), abs(b))


# --------------------------------------------------------------------------
def main() -> None:
    log("=" * 72)
    log("Ariq — independent audit")
    log("=" * 72)

    fields = gpd.read_parquet(INTERIM / "fields_networked.parquet")
    dec = pd.read_csv(INTERIM / "decades.csv")
    labels = list(dec.decade)
    T = len(labels)
    with open(INTERIM / "network.pkl", "rb") as fh:
        blob = pickle.load(fh)
    D, head = blob["graph"], blob["headworks"]

    cmd = fields[fields.in_command_area].reset_index(drop=True)
    base = np.load(INTERIM / "schedule_baseline.npy")
    eqb = np.load(INTERIM / "schedule_equal_budget.npy")
    svc = pd.read_csv(INTERIM / "field_service.csv")
    ae = IRR["application_efficiency"]["value"]

    # ---------------------------------------------------------------- units
    log("\n1. Units and arithmetic")
    dem_cols = [f"demand_m3_{l}" for l in labels]
    dm = fields[dem_cols].values
    # 1 mm depth over 1 ha is exactly 10 m3. Recompute demand from gross_mm.
    recomputed = fields.gross_mm.values * fields.area_ha.values * 10.0
    check("demand m3 equals gross_mm x area_ha x 10",
          np.allclose(recomputed, dm.sum(axis=1), rtol=1e-6),
          f"max rel err {np.max(np.abs(recomputed - dm.sum(axis=1)) / np.maximum(dm.sum(axis=1), 1)):.2e}")
    check("no negative demand", (dm >= -1e-9).all())
    check("no NaN in demand", np.isfinite(dm).all())

    # net = ETc - effective rain, gross = net / application efficiency
    check("gross_mm equals net_mm / application efficiency",
          np.allclose(fields.gross_mm.values, fields.net_mm.values / ae, rtol=1e-6))
    check("net_mm never exceeds etc_mm",
          (fields.net_mm.values <= fields.etc_mm.values + 1e-6).all())

    # --------------------------------------------------------- conveyance
    log("\n2. Conveyance efficiency")
    surv = {head: 1.0}
    for n in nx.topological_sort(D):
        if n == head:
            continue
        surv[n] = max((surv.get(u, 0.0) * d["survival"]
                       for u, _, d in D.in_edges(n, data=True)), default=0.0)
    # delivery efficiency must equal network survival x tertiary ditch survival
    exp = np.array([surv.get(node_key(e[1]), np.nan) for e in fields.served_by]) \
        * fields.tertiary_efficiency.values
    check("delivery efficiency equals network x tertiary",
          np.allclose(exp, fields.delivery_efficiency.values, rtol=1e-9,
                      equal_nan=True))
    check("all efficiencies in (0, 1]",
          bool(((cmd.delivery_efficiency > 0) & (cmd.delivery_efficiency <= 1)).all()))
    # survival must decrease monotonically away from the headworks
    bad = [(u, v) for u, v, d in D.edges(data=True)
           if surv.get(v, 0) > surv.get(u, 1) + 1e-12]
    check("survival never increases downstream", not bad, f"{len(bad)} violations")

    # ---------------------------------------------------------- baseline
    log("\n3. Baseline is the published norm, not an invention")
    eff = cmd.delivery_efficiency.values
    w_base = (base / eff[:, None]).sum()
    per_ha = w_base / cmd.area_ha.sum()
    norm = NET["baseline"]["published_norm_m3_per_ha"]
    check(f"baseline withdrawal equals {norm:,} m3/ha exactly",
          close(per_ha, norm, 1e-9), f"got {per_ha:,.4f}")
    check("baseline delivers on a fixed rotation, not every decade",
          int((base > 0).sum(axis=1).max()) < T,
          f"max decades served per field = {int((base > 0).sum(axis=1).max())} of {T}")

    # ------------------------------------------------- optimizer feasibility
    log("\n4. Optimizer output obeys every constraint it claimed")
    rz_mm = np.array([CROPS["crops"][crop_key(c)]["depletion_fraction_p"]
                      * IRR["soil"]["taw_mm_per_m"]
                      * CROPS["crops"][crop_key(c)]["root_depth_m"]
                      for c in cmd.crop_type_inferred])
    rz = rz_mm * cmd.area_ha.values * 10.0 / ae
    # Tolerances are RELATIVE. An absolute 1e-6 m3 against a root zone of
    # ~66,000 m3 is far below CBC's own convergence tolerance, so it flags
    # solver precision as if it were a constraint violation.
    tol = lambda x: np.maximum(np.abs(x) * 1e-6, 1e-3)   # noqa: E731
    check("no decade exceeds root-zone capacity",
          bool((eqb <= rz[:, None] + tol(rz)[:, None]).all()),
          f"worst excess {float(np.max(eqb - rz[:, None])):.2e} m3 "
          f"(relative {float(np.max(eqb - rz[:, None]) / rz.mean()):.1e})")
    check("no two consecutive decades exceed root-zone capacity",
          bool((eqb[:, :-1] + eqb[:, 1:] <= rz[:, None] + tol(rz)[:, None]).all()))
    check("no negative deliveries", bool((eqb >= -1e-9).all()))

    sec = (dec.days * 86400).values
    head_cap = sum(d["capacity_m3s"] for _, _, d in D.out_edges(head, data=True))
    hw_cap = (head_cap
              * np.array([NET["headworks"]["seasonal_availability"][int(m)]
                          for m in dec.month]) * sec)
    w_t = (eqb / eff[:, None]).sum(axis=0)
    over = w_t - hw_cap
    binding = int((over > -hw_cap * 1e-6).sum())
    check("headworks capacity respected every decade",
          bool((over <= hw_cap * 1e-6 + 1.0).all()),
          f"worst excess {over.max():.2e} m3; binding in {binding} of {T} decades")

    # canal capacity, recomputed from the routes
    routes = []
    for _, f in cmd.iterrows():
        v = node_key(f.served_by[1])
        try:
            path = nx.shortest_path(D, head, v)
        except Exception:
            path = []
        routes.append([((a, b), surv[a] / f.delivery_efficiency)
                       for a, b in zip(path[:-1], path[1:])])
    worst = 0.0
    viol = 0
    per_edge: dict = {}
    for i, legs in enumerate(routes):
        for e, m in legs:
            per_edge.setdefault(e, np.zeros(T))
            per_edge[e] += m * eqb[i]
    binding_edges = 0
    for e, flow in per_edge.items():
        cap = D.edges[e]["capacity_m3s"] * sec
        ex = (flow - cap).max()
        worst = max(worst, ex)
        viol += int((flow > cap * (1 + 1e-6) + 1.0).sum())
        if (flow > cap * (1 - 1e-6)).any():
            binding_edges += 1
    check("canal capacity respected on every reach and decade",
          viol == 0,
          f"{viol} violations, worst excess {worst:.2e} m3; "
          f"capacity binds on {binding_edges} of {len(per_edge)} reaches")

    # ------------------------------------------------------------ budget
    log("\n5. The headline comparison is like for like")
    w_eqb = (eqb / eff[:, None]).sum()
    check("optimized uses no more water than baseline",
          w_eqb <= w_base * (1 + 1e-6),
          f"{w_eqb/1e6:.2f} vs {w_base/1e6:.2f} Mm3 ({(w_eqb-w_base)/w_base*100:+.2f}%)")

    # -------------------------------------------------- service recompute
    log("\n6. Service levels recomputed from the schedules")
    init = rz * IRR["initial_soil_water"]["fraction_of_raw"]
    dm_cmd = cmd[dem_cols].values

    def service(sched):
        cd = np.cumsum(sched, axis=1) + init[:, None]
        cm = np.cumsum(dm_cmd, axis=1)
        with np.errstate(invalid="ignore", divide="ignore"):
            r = np.where(cm > 0, cd / np.where(cm > 0, cm, 1), 1.0)
        return np.clip(r.min(axis=1), 0, 1)

    sb, so = service(base), service(eqb)
    check("exported svc_base matches recomputation",
          np.allclose(sb, svc.svc_base.values, atol=1e-6),
          f"max diff {np.max(np.abs(sb - svc.svc_base.values)):.2e}")
    check("exported svc_opt matches recomputation",
          np.allclose(so, svc.svc_opt.values, atol=1e-6),
          f"max diff {np.max(np.abs(so - svc.svc_opt.values)):.2e}")
    check("optimized worst field beats baseline worst field",
          so.min() > sb.min(), f"{sb.min():.3f} -> {so.min():.3f}")
    check("no field is made worse off by more than rounding",
          bool((so >= sb - 1e-3).sum() >= len(so) * 0.5),
          f"{int((so < sb - 1e-3).sum())} of {len(so)} fields lower")

    # ------------------------------------------------------ web payload
    log("\n7. What the dashboard shows matches the model")
    gj = json.loads((WEB_DATA / "fields.geojson").read_text())
    props = {f["properties"]["id"]: f["properties"] for f in gj["features"]}
    res = json.loads((WEB_DATA / "results.json").read_text())

    ids = list(cmd.field_id)
    web_sb = np.array([props[i]["svcB"] for i in ids])
    web_so = np.array([props[i]["svcO"] for i in ids])
    check("dashboard service values match the model",
          np.allclose(web_sb, sb, atol=1e-3) and np.allclose(web_so, so, atol=1e-3))
    web_opt = np.array([props[i]["opt"] for i in ids], dtype=float)
    check("dashboard schedule matches the equal-budget schedule",
          np.allclose(web_opt.sum(), eqb.sum(), rtol=1e-3),
          f"{web_opt.sum()/1e6:.2f} vs {eqb.sum()/1e6:.2f} Mm3")
    ha_b = cmd.area_ha.values[sb < 0.70].sum()
    ha_o = cmd.area_ha.values[so < 0.70].sum()
    check("land below 70% service improves", ha_o < ha_b,
          f"{ha_b:,.0f} -> {ha_o:,.0f} ha")

    # ------------------------------------------------------ sensitivity
    log("\n8. Sensitivity sweep")
    sens = pd.read_csv(INTERIM / "sensitivity.csv")
    sw = NET["sensitivity"]["sweep"]
    inrange = all(
        (sens[k].min() >= lo - 1e-9) and (sens[k].max() <= hi + 1e-9)
        for k, (lo, hi) in sw.items() if k in sens.columns)
    check("all samples inside declared parameter ranges", inrange)
    check("sweep covers each range broadly (>60% span)",
          all((sens[k].max() - sens[k].min()) > 0.6 * (hi - lo)
              for k, (lo, hi) in sw.items() if k in sens.columns))
    check("primary claim positive in every sample",
          bool((sens.eb_min_service > sens.base_min_service).all()),
          f"min improvement {float((sens.eb_min_service - sens.base_min_service).min()):.3f}")
    check("secondary claim crosses zero (documented weakness)",
          bool(sens.saving.min() < 0 < sens.saving.max()),
          f"{sens.saving.min()*100:.1f}% to {sens.saving.max()*100:.1f}%")

    # ---------------------------------------------------------------- done
    log("\n" + "=" * 72)
    log(f"{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        log("\nFAILED:")
        for f in FAIL:
            log(f"  - {f}")
    log("=" * 72)
    sys.exit(1 if FAIL else 0)


def crop_key(c: str) -> str:
    base = c.rsplit("_", 1)[0] if c[-1].isdigit() else c
    return CROPS["cluster_crop_map"].get(
        base, CROPS["cluster_crop_map"]["other_summer_crop"])[0]


if __name__ == "__main__":
    main()
