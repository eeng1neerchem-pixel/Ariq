"""M4b -- allocation optimizer and baseline, with sensitivity.

Decision variable: volume delivered to field f at its inlet in decade t.

Objective: minimize total headworks withdrawal.

Service level is a HARD CONSTRAINT, not a penalty term. Cumulative delivery to
each field must keep pace with cumulative demand at a stated fraction S, for
every decade. Sweeping S produces a water-versus-service curve. The penalty
formulation was rejected because it needs an exchange rate between cubic metres
and yield loss which does not exist and would have to be invented -- the
headline number would then be a function of a constant we chose.

Ky is still used, but for REPORTING yield loss (FAO-33), not for weighting the
objective.
"""
from __future__ import annotations

import pickle
from itertools import product

import geopandas as gpd
import networkx as nx
import numpy as np
import pandas as pd
import pulp

from common import INTERIM, load_config, log, node_key

CFG = load_config("aoi")
NET = load_config("network")
IRR = load_config("irrigation")
CROPS = load_config("crop_coefficients")
OPT = NET["optimizer"]


# --------------------------------------------------------------------------
# Problem assembly
# --------------------------------------------------------------------------
class Allocation:
    """Everything the LP needs, precomputed once and reused across scenarios."""

    def __init__(self):
        fields = gpd.read_parquet(INTERIM / "fields_networked.parquet")
        with open(INTERIM / "network.pkl", "rb") as fh:
            blob = pickle.load(fh)
        self.D, self.head = blob["graph"], blob["headworks"]

        self.fields = fields[fields.in_command_area].reset_index(drop=True)
        self.decades = pd.read_csv(INTERIM / "decades.csv")
        self.labels = list(self.decades.decade)
        self.T = len(self.labels)
        self.dem_cols = [f"demand_m3_{l}" for l in self.labels]

        # survival from headworks to each node
        self.surv = {self.head: 1.0}
        for n in nx.topological_sort(self.D):
            if n == self.head:
                continue
            best = 0.0
            for u, _, d in self.D.in_edges(n, data=True):
                best = max(best, self.surv.get(u, 0.0) * d["survival"])
            self.surv[n] = best

        # routing: for each field, the reaches its water passes through and the
        # multiplier converting delivered volume into volume entering that reach
        self.routes = []
        unreachable = []
        for _, f in self.fields.iterrows():
            v = node_key(f.served_by[1])
            try:
                path = nx.shortest_path(self.D, self.head, v)
            except (nx.NetworkXNoPath, nx.NodeNotFound):
                path = []
                unreachable.append(f.field_id)
            eff = f.delivery_efficiency
            legs = []
            for a, b in zip(path[:-1], path[1:]):
                # volume entering reach (a,b) per m3 delivered at the field
                legs.append(((a, b), self.surv[a] / eff if eff > 0 else 0.0))
            self.routes.append(legs)

        # An empty route means that field's water passes through no reach, which
        # silently deletes it from every canal capacity constraint. Every field
        # in the command area was snapped to an edge of this very graph, so this
        # can only be a bug -- fail loudly rather than solve a weaker problem.
        if unreachable:
            raise RuntimeError(
                f"{len(unreachable)} of {len(self.fields)} fields have no route "
                f"from the headworks (e.g. {unreachable[:3]}). Canal capacity "
                f"would be unconstrained. Check node key types.")

        self.edges = list(self.D.edges())
        self.eidx = {e: i for i, e in enumerate(self.edges)}
        self.sec = (self.decades.days * 86400).values

    # -- scenario-dependent quantities ------------------------------------
    def demand(self, et0_mult: float, app_eff: float) -> np.ndarray:
        """Gross demand at field inlet, m3. Scales with ET0 and 1/efficiency."""
        base_ae = IRR["application_efficiency"]["value"]
        d = self.fields[self.dem_cols].values * et0_mult * (base_ae / app_eff)
        return d

    def initial_storage_m3(self, app_eff: float) -> np.ndarray:
        """Water already in the root zone on 1 March, as gross-equivalent m3.

        Winter recharge plus leaching irrigation leaves the profile near field
        capacity. Without this the cumulative service constraint bites in
        decade 0 and zeroes any field whose rotation turn falls later.
        """
        frac = IRR["initial_soil_water"]["fraction_of_raw"]
        return self.root_zone_m3(app_eff) * frac

    def root_zone_m3(self, app_eff: float) -> np.ndarray:
        """Max useful application per decade, as gross volume at the inlet."""
        taw = IRR["soil"]["taw_mm_per_m"]
        depth, p = [], []
        for c in self.fields.crop_type_inferred:
            base = c.rsplit("_", 1)[0] if c[-1].isdigit() else c
            key = CROPS["cluster_crop_map"].get(
                base, CROPS["cluster_crop_map"]["other_summer_crop"])[0]
            depth.append(CROPS["crops"][key]["root_depth_m"])
            p.append(CROPS["crops"][key]["depletion_fraction_p"])
        raw_mm = np.array(p) * taw * np.array(depth)
        net_m3 = raw_mm * self.fields.area_ha.values * 10.0
        return net_m3 / app_eff        # gross at the inlet

    def efficiency(self, loss_scale: float) -> np.ndarray:
        """Delivery efficiency per field under a conveyance-loss multiplier."""
        net_eff = self.fields.network_efficiency.values ** loss_scale
        tert = self.fields.tertiary_efficiency.values ** loss_scale
        return net_eff * tert

    def headworks_cap(self, cap_scale: float, avail_mult: float) -> np.ndarray:
        """Offtake limit per decade.

        Taken from the reaches actually leaving the headworks node rather than
        from a separate constant, so the offtake and the canal below it are
        sized consistently and cannot disagree.
        """
        main = sum(d["capacity_m3s"] for _, _, d in
                   self.D.out_edges(self.head, data=True)) * cap_scale
        av = NET["headworks"]["seasonal_availability"]
        mult = np.array([av[int(m)] for m in self.decades.month]) * avail_mult
        return main * mult * self.sec


# --------------------------------------------------------------------------
# Baseline: fixed rotation, area proportional, blind to crop stage
# --------------------------------------------------------------------------
def baseline(A: Allocation, eff: np.ndarray, et0_mult: float,
             app_eff: float) -> dict:
    """Current practice: every field served on a fixed cycle, by area.

    Anchored to the published basin norm rather than invented, so the
    comparison is against documented practice rather than a strawman.
    """
    B = NET["baseline"]
    norm = B["published_norm_m3_per_ha"]
    period = B["rotation_period_decades"]
    demand = A.demand(et0_mult, app_eff)

    # Seasonal volume per field is the published norm times area, delivered at
    # the headworks. Convert to what arrives at the inlet.
    season_withdraw = norm * A.fields.area_ha.values
    season_delivered = season_withdraw * eff

    # Fixed calendar: each field is served on its rotation turn, staggered so
    # the district's turns are spread across the cycle. No crop stage is used.
    turn = (np.arange(len(A.fields)) % period)
    sched = np.zeros((len(A.fields), A.T))
    for f in range(len(A.fields)):
        slots = [t for t in range(A.T) if t % period == turn[f]]
        # Availability still limits when water physically exists.
        av = NET["headworks"]["seasonal_availability"]
        w = np.array([av[int(A.decades.month.iloc[t])] for t in slots])
        w = w / w.sum()
        for t, wt in zip(slots, w):
            sched[f, t] = season_delivered[f] * wt

    return summarize(A, sched, demand, eff, "baseline",
                     init=A.initial_storage_m3(app_eff))


# --------------------------------------------------------------------------
# Reporting
# --------------------------------------------------------------------------
def summarize(A: Allocation, sched: np.ndarray, demand: np.ndarray,
              eff: np.ndarray, name: str, init: np.ndarray | None = None) -> dict:
    withdrawal = (sched / eff[:, None]).sum()
    dem_season = demand.sum(axis=1)

    # Service is measured CUMULATIVELY, matching how it is constrained: a
    # field's score is its worst cumulative shortfall across the season.
    #
    # Measuring it per decade as min(delivered, demand) is wrong and was the
    # first thing tried. Furrow irrigation delivers one large pulse that covers
    # several decades of demand, so a per-decade minimum discards most of a
    # legitimate application and reported achieved service far BELOW the level
    # the LP was constrained to meet. It also silently rewards dribbling water
    # every decade, which is not how a rotation works.
    cum_del = np.cumsum(sched, axis=1)
    if init is not None:
        cum_del = cum_del + init[:, None]
    cum_dem = np.cumsum(demand, axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        r = np.where(cum_dem > 0, cum_del / np.where(cum_dem > 0, cum_dem, 1), 1.0)
    ratio = np.clip(r.min(axis=1), 0, 1)

    with np.errstate(invalid="ignore", divide="ignore"):
        season_ratio = np.clip(np.where(dem_season > 0,
                                        sched.sum(axis=1) / dem_season, 1.0), 0, 1)

    # FAO-33 yield loss: 1 - Ya/Ym = Ky (1 - ETa/ETc)
    ky = []
    for c in A.fields.crop_type_inferred:
        base = c.rsplit("_", 1)[0] if c[-1].isdigit() else c
        key = CROPS["cluster_crop_map"].get(
            base, CROPS["cluster_crop_map"]["other_summer_crop"])[0]
        ky.append(CROPS["crops"][key]["ky_season"])
    ky = np.array(ky)
    yield_loss = np.clip(ky * (1 - ratio), 0, 1)

    ha = A.fields.area_ha.values
    return {
        "scenario": name,
        "withdrawal_m3": float(withdrawal),
        "delivered_m3": float(sched.sum()),
        "demand_m3": float(demand.sum()),
        "service_level": float((ratio * ha).sum() / ha.sum()),
        "season_ratio": float((season_ratio * ha).sum() / ha.sum()),
        "stress_index": float(((1 - ratio) * ha).sum() / ha.sum()),
        "yield_loss": float((yield_loss * ha).sum() / ha.sum()),
        "withdrawal_m3_per_ha": float(withdrawal / ha.sum()),
        "schedule": sched,
        "field_ratio": ratio,
    }


# --------------------------------------------------------------------------
# The LP
# --------------------------------------------------------------------------
def optimize(A: Allocation, service: float, eff: np.ndarray, et0_mult: float,
             app_eff: float, cap_scale: float, avail_mult: float,
             verbose: bool = False) -> dict | None:
    F, T = len(A.fields), A.T
    demand = A.demand(et0_mult, app_eff)
    rz = A.root_zone_m3(app_eff)
    init = A.initial_storage_m3(app_eff)
    hw = A.headworks_cap(cap_scale, avail_mult)

    prob = pulp.LpProblem("ariq", pulp.LpMinimize)
    x = [[pulp.LpVariable(f"x_{f}_{t}", lowBound=0) for t in range(T)]
         for f in range(F)]

    # Objective: total headworks withdrawal.
    prob += pulp.lpSum(x[f][t] / eff[f] for f in range(F) for t in range(T)
                       if eff[f] > 0)

    cum_dem = np.cumsum(demand, axis=1)
    for f in range(F):
        if demand[f].sum() <= 0:
            continue
        # Service level, enforced CUMULATIVELY so water cannot be backloaded
        # to the end of the season and still score as "delivered".
        for t in range(T):
            if cum_dem[f, t] > 0:
                prob += pulp.lpSum(x[f][k] for k in range(t + 1)) + init[f] >= \
                    service * cum_dem[f, t]
        for t in range(T):
            # No runoff credit: an application beyond root zone capacity is
            # lost, so it is not allowed to count as delivery.
            prob += x[f][t] <= rz[f]
            # Minimum interval, as a linear surrogate for a binary. Two
            # consecutive decades cannot together exceed one full root zone.
            # Using binaries here would add F*T = ~17k of them and is not worth
            # the CBC time for a constraint that is barely binding at a decade
            # timestep.
            if t + 1 < T:
                prob += x[f][t] + x[f][t + 1] <= rz[f]

    # Canal capacity per reach per decade.
    edge_terms: dict[tuple, list] = {}
    for f, legs in enumerate(A.routes):
        if f >= F:
            break
        for e, mult in legs:
            edge_terms.setdefault(e, []).append((f, mult))
    for e, members in edge_terms.items():
        d = A.D.edges[e]
        cap = d["capacity_m3s"] * cap_scale
        for t in range(T):
            prob += pulp.lpSum(mult * x[f][t] for f, mult in members) <= \
                cap * A.sec[t]

    # Headworks availability per decade.
    for t in range(T):
        prob += pulp.lpSum(x[f][t] / eff[f] for f in range(F) if eff[f] > 0) \
            <= hw[t]

    solver = pulp.PULP_CBC_CMD(msg=1 if verbose else 0,
                               timeLimit=OPT["solver_time_limit_s"],
                               gapRel=OPT["solver_gap"])
    prob.solve(solver)
    if pulp.LpStatus[prob.status] not in ("Optimal",):
        return None

    sched = np.array([[x[f][t].value() or 0.0 for t in range(T)]
                      for f in range(F)])
    out = summarize(A, sched, demand, eff, f"optimized_S{service:.2f}", init=init)
    out["status"] = pulp.LpStatus[prob.status]
    return out


def optimize_equal_budget(A: Allocation, budget: float, eff: np.ndarray,
                          et0_mult: float, app_eff: float, cap_scale: float,
                          avail_mult: float) -> dict | None:
    """Same water as the baseline. Maximize the WORST-served field.

    This is the primary comparison, and the reason is structural. Comparing at
    equal service level against a norm-anchored baseline cancels algebraically:
    if the baseline withdraws a fixed N, its service is about N*eff/demand, so
    matching that service costs (N*eff/demand)*demand/eff = N. The saving tends
    to zero by construction, and the residual is second-order noise -- which is
    exactly what the first sensitivity sweep showed (median 8.1%, range -5.1%
    to +20.8%, driven almost entirely by seepage at Spearman -0.92).

    Holding the water fixed and asking what it buys does not cancel. It is also
    the question a WCA is actually judged on: not the district mean, but
    whether the tail-end farmer got water. Maximizing the minimum is a
    max-min fairness objective and stays a linear program.

    Implementation note: this is solved by BISECTION on the service level using
    the minimize-withdrawal LP, not by a direct max-min LP with the service
    level as a variable. The direct form was tried first and is badly
    degenerate: once z reaches its maximum, every feasible allocation is
    equally optimal, so CBC returns an arbitrary vertex. In practice it dumped
    the entire allocation into decade 0 against the headworks cap, left the
    other 23 decades empty, starved the binding field, and reported z = 0.196
    while using 13 of 185 Mm3. Bisection reuses the well-behaved LP, where the
    objective actually discriminates between solutions.
    """
    lo, hi, best = 0.0, 1.0, None
    for _ in range(12):
        mid = (lo + hi) / 2
        r = optimize(A, mid, eff, et0_mult, app_eff, cap_scale, avail_mult)
        if r is not None and r["withdrawal_m3"] <= budget * (1 + 1e-6):
            best, lo = r, mid
        else:
            hi = mid
        if hi - lo < 5e-3:
            break
    if best is None:
        return None
    best = dict(best)
    best["scenario"] = "equal_budget"
    best["guaranteed_min_service"] = float(lo)
    return best


def service_distribution(res: dict, A: Allocation) -> dict:
    """Where the pain falls. A district mean hides a starved tail."""
    r = res["field_ratio"]
    ha = A.fields.area_ha.values
    order = np.argsort(r)
    cw = np.cumsum(ha[order]) / ha.sum()
    return {
        "mean": float((r * ha).sum() / ha.sum()),
        "min": float(r.min()),
        "p10": float(r[order][np.searchsorted(cw, 0.10)]),
        "p25": float(r[order][np.searchsorted(cw, 0.25)]),
        "ha_below_50pct": float(ha[r < 0.50].sum()),
        "ha_below_70pct": float(ha[r < 0.70].sum()),
    }


def sensitivity(A: Allocation) -> pd.DataFrame:
    """Sweep the modeled coefficients and report savings as a range.

    Every parameter here is MODELED -- none is measured in this district. The
    point of the sweep is that the headline saving should be quoted as a band
    with stated assumptions, not as one confident number.
    """
    S = NET["sensitivity"]
    sw = S["sweep"]
    rng = np.random.default_rng(S["random_state"])
    n = S["n_samples"]

    # Latin hypercube: stratified on each axis, so a modest sample still
    # covers the corners of the parameter space rather than clustering.
    names = list(sw)
    cube = np.empty((n, len(names)))
    for j, k in enumerate(names):
        lo, hi = sw[k]
        strata = (rng.permutation(n) + rng.random(n)) / n
        cube[:, j] = lo + strata * (hi - lo)

    rows = []
    for i in range(n):
        p = dict(zip(names, cube[i]))
        eff = A.efficiency(p["conveyance_loss_scale"])
        ae = p["application_efficiency"]
        base = baseline(A, eff, p["et0_multiplier"], ae)
        bd = service_distribution(base, A)

        # Primary: same water, what does it buy the worst-served field?
        eb = optimize_equal_budget(A, base["withdrawal_m3"], eff,
                                   p["et0_multiplier"], ae, p["capacity_scale"],
                                   p["availability_multiplier"])
        # Secondary: same mean service, how much water is saved? Reported for
        # completeness, but this comparison largely cancels -- see the
        # docstring on optimize_equal_budget.
        r = optimize(A, min(base["service_level"], 1.0), eff,
                     p["et0_multiplier"], ae, p["capacity_scale"],
                     p["availability_multiplier"])
        if eb is None or r is None:
            log(f"  [{i + 1:2d}/{n}] infeasible, skipped", 1)
            continue
        sav = (base["withdrawal_m3"] - r["withdrawal_m3"]) / base["withdrawal_m3"]
        rows.append({**p,
                     "baseline_m3": base["withdrawal_m3"],
                     "optimized_m3": r["withdrawal_m3"],
                     "service": base["service_level"],
                     "saving": sav,
                     "base_min_service": bd["min"],
                     "base_p10_service": bd["p10"],
                     "base_ha_below_70": bd["ha_below_70pct"],
                     "eb_min_service": eb["guaranteed_min_service"],
                     "eb_mean_service": eb["service_level"],
                     "eb_yield_loss": eb["yield_loss"],
                     "base_yield_loss": base["yield_loss"]})
        if (i + 1) % 4 == 0:
            log(f"  [{i + 1:2d}/{n}] worst-field service "
                f"{np.median([x['base_min_service'] for x in rows]):.2f} -> "
                f"{np.median([x['eb_min_service'] for x in rows]):.2f} "
                f"on the same water", 1)
    return pd.DataFrame(rows)


def main() -> None:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--sensitivity", action="store_true")
    args = ap.parse_args()

    log("=" * 68)
    log("Ariq M4b -- allocation optimizer")
    log("=" * 68)

    A = Allocation()
    log(f"\n{len(A.fields)} fields in command area x {A.T} decades")
    log(f"  {len(A.edges)} reaches, headworks {A.head}", 1)
    log(f"  decision variables: {len(A.fields) * A.T:,}", 1)

    ae = IRR["application_efficiency"]["value"]
    eff = A.efficiency(1.0)

    log("\nbaseline: fixed rotation, area proportional, blind to crop stage")
    base = baseline(A, eff, 1.0, ae)
    log(f"  withdrawal      {base['withdrawal_m3'] / 1e6:10.1f} Mm3", 1)
    log(f"  per hectare     {base['withdrawal_m3_per_ha']:10,.0f} m3/ha", 1)
    log(f"  service level   {base['service_level']:10.3f}  (worst cumulative)", 1)
    log(f"  season ratio    {base['season_ratio']:10.3f}  (volume only)", 1)
    log(f"  yield loss      {base['yield_loss']:10.3f}", 1)

    log("\noptimizing across service levels")
    log("-" * 72)
    log(f"{'service':>8} {'withdrawal Mm3':>15} {'m3/ha':>10} {'achieved':>9} "
        f"{'yield loss':>11} {'vs base':>9}")
    rows = []
    for s in OPT["service_levels"]:
        r = optimize(A, s, eff, 1.0, ae, 1.0, 1.0)
        if r is None:
            log(f"{s:8.2f} {'INFEASIBLE':>15}")
            continue
        sav = (base["withdrawal_m3"] - r["withdrawal_m3"]) / base["withdrawal_m3"]
        rows.append({**{k: v for k, v in r.items()
                        if k not in ("schedule", "field_ratio")},
                     "target_service": s, "saving_vs_baseline": sav})
        log(f"{s:8.2f} {r['withdrawal_m3'] / 1e6:15.1f} "
            f"{r['withdrawal_m3_per_ha']:10,.0f} {r['service_level']:9.3f} "
            f"{r['yield_loss']:11.3f} {sav * 100:8.1f}%")

    df = pd.DataFrame(rows)
    df.to_csv(INTERIM / "service_curve.csv", index=False)

    bd = service_distribution(base, A)
    log("\nwhere the baseline's pain falls (service by field)")
    log(f"  mean {bd['mean']:.3f}   10th pct {bd['p10']:.3f}   "
        f"worst {bd['min']:.3f}", 1)
    log(f"  {bd['ha_below_70pct']:,.0f} ha below 70% service, "
        f"{bd['ha_below_50pct']:,.0f} ha below 50%", 1)

    log("\nPRIMARY COMPARISON -- same water, maximize the worst-served field")
    eb = optimize_equal_budget(A, base["withdrawal_m3"], eff, 1.0, ae, 1.0, 1.0)
    if eb:
        ed = service_distribution(eb, A)
        log(f"  budget    {base['withdrawal_m3'] / 1e6:8.1f} Mm3 "
            f"(identical to baseline)", 1)
        log(f"  worst field service  {bd['min']:.3f} -> "
            f"{eb['guaranteed_min_service']:.3f}", 1)
        log(f"  10th pct service     {bd['p10']:.3f} -> {ed['p10']:.3f}", 1)
        log(f"  mean service         {bd['mean']:.3f} -> {ed['mean']:.3f}", 1)
        log(f"  yield loss           {base['yield_loss']:.3f} -> "
            f"{eb['yield_loss']:.3f}", 1)
        log(f"  ha below 70% service {bd['ha_below_70pct']:,.0f} -> "
            f"{ed['ha_below_70pct']:,.0f}", 1)
        np.save(INTERIM / "schedule_equal_budget.npy", eb["schedule"])
        # Export per-field service so the dashboard never recomputes it. The
        # frontend cannot see initial soil storage, and a reimplementation
        # there silently omitted it and reported every field below 70%.
        pd.DataFrame({
            "field_id": A.fields.field_id.values,
            "svc_base": base["field_ratio"],
            "svc_opt": eb["field_ratio"],
        }).to_csv(INTERIM / "field_service.csv", index=False)

    # Secondary: compare at the service level the baseline achieves.
    s_base = base["service_level"]
    log(f"\nlike-for-like comparison at the baseline's own service level "
        f"({s_base:.3f})")
    r = optimize(A, min(s_base, 1.0), eff, 1.0, ae, 1.0, 1.0)
    if r:
        sav = (base["withdrawal_m3"] - r["withdrawal_m3"]) / base["withdrawal_m3"]
        log(f"  baseline  {base['withdrawal_m3'] / 1e6:8.1f} Mm3 at service "
            f"{base['service_level']:.3f}", 1)
        log(f"  optimized {r['withdrawal_m3'] / 1e6:8.1f} Mm3 at service "
            f"{r['service_level']:.3f}", 1)
        log(f"  saving    {sav * 100:8.1f}%  "
            f"({(base['withdrawal_m3'] - r['withdrawal_m3']) / 1e6:.1f} Mm3)", 1)
        np.save(INTERIM / "schedule_optimized.npy", r["schedule"])
    np.save(INTERIM / "schedule_baseline.npy", base["schedule"])
    A.fields[["field_id"]].to_parquet(INTERIM / "schedule_fields.parquet")
    log(f"\nwrote {INTERIM / 'service_curve.csv'}")

    if not args.sensitivity:
        log("\n(run with --sensitivity for the savings range)")
        return

    log("\n" + "=" * 68)
    log("SENSITIVITY -- sweeping every modeled coefficient")
    log("=" * 68)
    sens = sensitivity(A)
    sens.to_csv(INTERIM / "sensitivity.csv", index=False)

    log("\nPRIMARY -- SAME WATER, WORST-SERVED FIELD")
    log("-" * 60)
    log(f"  samples                    {len(sens):>10d}")
    log(f"  baseline worst field       {sens.base_min_service.median():>10.3f}")
    log(f"  optimized worst field      {sens.eb_min_service.median():>10.3f}"
        f"   (10-90 pct {sens.eb_min_service.quantile(.10):.3f}"
        f"-{sens.eb_min_service.quantile(.90):.3f})")
    log(f"  baseline 10th pct field    {sens.base_p10_service.median():>10.3f}")
    log(f"  baseline ha below 70% svc  {sens.base_ha_below_70.median():>10,.0f} ha")
    log(f"  yield loss {sens.base_yield_loss.median():.3f} -> "
        f"{sens.eb_yield_loss.median():.3f}")

    sv = sens.saving * 100
    log("\nSECONDARY -- SAVING AT EQUAL MEAN SERVICE (structurally cancels)")
    log("-" * 60)
    log(f"  median           {sv.median():>9.1f}%")
    log(f"  10th-90th pct    {sv.quantile(.10):>9.1f}% to {sv.quantile(.90):.1f}%")
    log(f"  full range       {sv.min():>9.1f}% to {sv.max():.1f}%")

    log("\n  driver correlations with saving (Spearman):")
    for c in ["conveyance_loss_scale", "capacity_scale",
              "application_efficiency", "et0_multiplier",
              "availability_multiplier"]:
        log(f"    {c:<26} {sens[c].corr(sens.saving, method='spearman'):+.2f}", 1)
    log(f"\nwrote {INTERIM / 'sensitivity.csv'}")


if __name__ == "__main__":
    main()
