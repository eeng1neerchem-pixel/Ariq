"""M4a -- canal network graph.

Builds a directed graph from OSM canal geometry, orients it by traversal from
the headworks rather than by per-edge DEM gradient, classifies reaches by canal
order from topology, assigns conveyance loss per reach, and snaps every field
to the reach that serves it.

Why not DEM gradient: measured on this district, the regional slope is
0.564 m/km while GLO-30's residual scatter is 1.28 m. Over a one-kilometre
reach the noise is 2.3x the signal. Per-edge elevation differencing here
produces close to random directions, so it is not used.
"""
from __future__ import annotations

import json
import math
import pickle

import geopandas as gpd
import networkx as nx
import numpy as np
import rasterio
from rasterio.features import geometry_mask
from rasterio.merge import merge
from rasterio.warp import Resampling, calculate_default_transform, reproject
from shapely.geometry import LineString, MultiLineString, Point
from shapely.ops import unary_union

from common import INTERIM, RAW, load_config, log

CFG = load_config("aoi")
NET = load_config("network")
CRS = CFG["projection"]["working_crs"]
SNAP = 1.0   # coordinate rounding for node identity, metres


def node_of(pt) -> tuple:
    return (round(pt[0], int(-math.log10(SNAP))), round(pt[1], int(-math.log10(SNAP))))


def load_edges(poly) -> gpd.GeoDataFrame:
    """Canal and ditch geometry clipped to the district, noded at intersections."""
    raw = json.loads((RAW / "osm" / "waterways.json").read_text())
    rows = []
    for el in raw["elements"]:
        g = el.get("geometry")
        if not g or len(g) < 2:
            continue
        t = el["tags"].get("waterway")
        if t not in ("canal", "ditch"):
            continue          # drains carry water away, not to fields
        rows.append({"osmid": el["id"], "waterway": t,
                     "name": el["tags"].get("name"),
                     "geometry": LineString([(p["lon"], p["lat"]) for p in g])})
    gdf = gpd.GeoDataFrame(rows, crs="EPSG:4326").to_crs(CRS)
    gdf = gdf[gdf.intersects(poly)].copy()
    gdf["geometry"] = gdf.geometry.intersection(poly)
    gdf = gdf.explode(index_parts=False)
    gdf = gdf[(gdf.geom_type == "LineString") & (gdf.geometry.length > 0)]

    # Node the network: splits every line where it crosses another, which is
    # what turns a pile of ways into a graph. Endpoint-only snapping misses
    # T-junctions and makes the network look ~5x more fragmented than it is.
    noded = unary_union(list(gdf.geometry))
    segs = list(noded.geoms) if isinstance(noded, MultiLineString) else [noded]

    # carry the OSM tag back onto each noded segment
    sindex = gdf.sindex
    out = []
    for s in segs:
        if s.length <= 0:
            continue
        mid = s.interpolate(0.5, normalized=True)
        cand = list(sindex.nearest(mid, return_all=False)[1])
        tag = gdf.iloc[cand[0]].waterway if cand else "ditch"
        nm = gdf.iloc[cand[0]].name if cand else None
        out.append({"geometry": s, "waterway": tag, "name": nm,
                    "length_m": s.length})
    return gpd.GeoDataFrame(out, crs=CRS)


def dem_plane(poly):
    """Fit a plane to the DEM over the district. Returns (gx, gy, residual_std)."""
    srcs = [rasterio.open(p) for p in sorted((RAW / "dem").glob("*.tif"))]
    mos, mt = merge(srcs)
    bounds = rasterio.transform.array_bounds(mos.shape[1], mos.shape[2], mt)
    dst_t, w, h = calculate_default_transform(
        srcs[0].crs, CRS, mos.shape[2], mos.shape[1], *bounds)
    dem = np.zeros((h, w), np.float32)
    reproject(mos[0], dem, src_transform=mt, src_crs=srcs[0].crs,
              dst_transform=dst_t, dst_crs=CRS, resampling=Resampling.bilinear)
    m = geometry_mask([poly], out_shape=dem.shape, transform=dst_t, invert=True)
    rows, cols = np.where(m)
    xs = dst_t.c + cols * dst_t.a
    ys = dst_t.f + rows * dst_t.e
    z = dem[rows, cols]
    ok = np.isfinite(z) & (z > 0)
    A = np.c_[xs[ok], ys[ok], np.ones(ok.sum())]
    coef, *_ = np.linalg.lstsq(A, z[ok], rcond=None)
    resid = z[ok] - A @ coef
    return float(coef[0]), float(coef[1]), float(resid.std()), coef


def build_graph(edges: gpd.GeoDataFrame) -> nx.Graph:
    G = nx.Graph()
    for i, row in edges.iterrows():
        c = list(row.geometry.coords)
        a, b = node_of(c[0]), node_of(c[-1])
        if a == b:
            continue
        if G.has_edge(a, b) and G[a][b]["length_m"] >= row.length_m:
            continue
        G.add_edge(a, b, length_m=row.length_m, waterway=row.waterway,
                   name=row.name, geometry=row.geometry, eid=int(i))
    return G


def orient(G: nx.Graph, coef) -> tuple[nx.DiGraph, tuple]:
    """Direct the graph outward from the headworks along the network tree."""
    gx, gy, c0 = coef[0], coef[1], coef[2]

    def elev(n):
        return gx * n[0] + gy * n[1] + c0

    # Headworks: the most upstream node on the regional plane, restricted to
    # the largest connected component so we start on the real network.
    giant = max(nx.connected_components(G), key=lambda c: sum(
        d["length_m"] for *_, d in G.subgraph(c).edges(data=True)))
    head = max(giant, key=elev)

    # Direct every edge away from the headworks: distance from the source along
    # the network defines upstream/downstream. This is topological. The plane
    # only chose where to start.
    D = nx.DiGraph()
    sub = G.subgraph(giant)
    dist = nx.single_source_dijkstra_path_length(sub, head, weight="length_m")
    for a, b, d in sub.edges(data=True):
        u, v = (a, b) if dist.get(a, np.inf) <= dist.get(b, np.inf) else (b, a)
        D.add_edge(u, v, **d)
    for n in D.nodes:
        D.nodes[n]["dist_m"] = dist.get(n, np.inf)
        D.nodes[n]["elev_m"] = elev(n)
    return D, head


def classify(D: nx.DiGraph) -> None:
    """Canal order from how much network length sits downstream of each reach."""
    total = sum(d["length_m"] for *_, d in D.edges(data=True))
    order = list(reversed(list(nx.topological_sort(D)))) \
        if nx.is_directed_acyclic_graph(D) else list(D.nodes)

    below = {n: 0.0 for n in D.nodes}
    for n in order:
        acc = 0.0
        for _, v, d in D.out_edges(n, data=True):
            acc += d["length_m"] + below.get(v, 0.0)
        below[n] = acc

    co = NET["canal_order"]
    for u, v, d in D.edges(data=True):
        frac = (d["length_m"] + below.get(v, 0.0)) / total
        d["downstream_fraction"] = frac
        if frac >= co["main_min_downstream_fraction"]:
            d["order"] = "main"
        elif frac >= co["distributary_min_downstream_fraction"]:
            d["order"] = "distributary"
        else:
            d["order"] = "field_ditch"
        # OSM tag as a prior: an explicitly tagged ditch is never a main canal.
        if d.get("waterway") == "ditch" and d["order"] == "main":
            d["order"] = "distributary"

        loss = NET["conveyance_loss"]["percent_per_km"][d["order"]]["value"]
        d["loss_pct_per_km"] = loss
        d["survival"] = (1.0 - loss / 100.0) ** (d["length_m"] / 1000.0)


def assign_capacity(D: nx.DiGraph, fields: gpd.GeoDataFrame) -> None:
    """Size each reach from the area it commands: discharge = duty x area.

    Must run after fields are snapped, because a reach's capacity depends on
    how much land sits below it. A flat figure per canal order is wrong here:
    OSM under-maps tertiary ditches, so one mapped ditch stands in for several
    real ones and feeds roughly ten fields.
    """
    cap = NET["capacity"]
    duty = cap["design_duty_l_per_s_per_ha"]["value"]
    floor = cap["min_m3_per_s"]

    # Area attached directly to each reach, counting only fields the optimizer
    # actually schedules. Reaches in reality also serve land we excluded for
    # being too far from a mapped canal, so true capacity is likely higher than
    # this. Sizing on the modelled command area only is therefore the
    # conservative choice: the capacity constraint is a lower bound, and the
    # headline result cannot be accused of being flattered by generous canals.
    served = fields[fields.in_command_area] if "in_command_area" in fields \
        else fields
    direct: dict = {}
    for e, ha in zip(served.served_by, served.area_ha):
        direct[tuple(e)] = direct.get(tuple(e), 0.0) + ha

    # accumulate area downstream, walking up from the tails
    below = {n: 0.0 for n in D.nodes}
    for n in reversed(list(nx.topological_sort(D))):
        acc = 0.0
        for u, v, d in D.out_edges(n, data=True):
            acc += direct.get((u, v), 0.0) + below.get(v, 0.0)
        below[n] = acc

    for u, v, d in D.edges(data=True):
        commanded = direct.get((u, v), 0.0) + below.get(v, 0.0)
        d["command_ha"] = commanded
        d["capacity_m3s"] = max(commanded * duty / 1000.0, floor)


def snap_fields(D: nx.DiGraph, fields: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Attach each field to the nearest reach in the connected network."""
    eids, geoms = [], []
    for u, v, d in D.edges(data=True):
        eids.append((u, v))
        geoms.append(d["geometry"])
    lines = gpd.GeoSeries(geoms, crs=CRS)
    sidx = lines.sindex

    rows = []
    for _, f in fields.iterrows():
        c = f.geometry.centroid
        j = int(sidx.nearest(c, return_all=False)[1][0])
        rows.append({"edge": eids[j], "dist_m": lines.iloc[j].distance(c)})
    fields = fields.copy()
    fields["served_by"] = [r["edge"] for r in rows]
    fields["dist_to_canal_m"] = [r["dist_m"] for r in rows]
    return fields


def main() -> None:
    log("=" * 68)
    log("Ariq M4a -- canal network graph")
    log("=" * 68)

    district = gpd.read_file(RAW / "aoi" / "district.geojson").to_crs(CRS)
    poly = district.geometry.iloc[0]

    log("\nnoding canal geometry")
    edges = load_edges(poly)
    log(f"  {len(edges)} reaches, {edges.length_m.sum() / 1000:.0f} km", 1)

    log("\nfitting regional plane to DEM")
    gx, gy, resid, coef = dem_plane(poly)
    grad = math.hypot(gx, gy) * 1000
    log(f"  gradient {grad:.3f} m/km, residual std {resid:.2f} m", 1)
    log(f"  noise/signal over a 1 km reach: {resid / grad:.1f}x "
        f"-> per-edge DEM direction not usable", 1)

    log("\nbuilding and orienting graph")
    G = build_graph(edges)
    comps = sorted(nx.connected_components(G), key=lambda c: sum(
        d["length_m"] for *_, d in G.subgraph(c).edges(data=True)), reverse=True)
    tot_km = sum(d["length_m"] for *_, d in G.edges(data=True)) / 1000
    giant_km = sum(d["length_m"] for *_, d in G.subgraph(comps[0]).edges(data=True)) / 1000
    log(f"  {G.number_of_nodes()} nodes, {G.number_of_edges()} edges, "
        f"{tot_km:.0f} km", 1)
    log(f"  {len(comps)} components; largest {giant_km:.0f} km "
        f"({giant_km / tot_km * 100:.0f}%)", 1)

    D, head = orient(G, coef)
    log(f"  headworks at {head}, elevation {D.nodes[head]['elev_m']:.1f} m", 1)
    log(f"  oriented {D.number_of_edges()} reaches, "
        f"{'DAG' if nx.is_directed_acyclic_graph(D) else 'CONTAINS CYCLES'}", 1)

    classify(D)

    log("\nsnapping fields to reaches")
    fields = gpd.read_parquet(INTERIM / "demand.parquet")
    fields = snap_fields(D, fields)
    ut = NET["unmapped_tertiary"]
    fields["in_command_area"] = fields.dist_to_canal_m <= ut["max_field_to_canal_m"]
    assign_capacity(D, fields)

    log("\ncanal order, conveyance and capacity")
    log("-" * 72)
    log(f"{'order':<14} {'reaches':>8} {'km':>8} {'loss %/km':>10} "
        f"{'cap m3/s':>18} {'command ha':>11}")
    for o in ("main", "distributary", "field_ditch"):
        sel = [d for *_, d in D.edges(data=True) if d["order"] == o]
        if not sel:
            continue
        caps = [d["capacity_m3s"] for d in sel]
        log(f"{o:<14} {len(sel):8d} {sum(d['length_m'] for d in sel) / 1000:8.1f} "
            f"{sel[0]['loss_pct_per_km']:10.1f} "
            f"{min(caps):7.2f}-{max(caps):<10.2f} "
            f"{max(d['command_ha'] for d in sel):11,.0f}")
    served = fields[fields.dist_to_canal_m <= 2000]
    log(f"  {len(fields)} fields, {len(served)} within 2 km of a mapped reach", 1)
    log(f"  median distance to serving reach: "
        f"{fields.dist_to_canal_m.median():.0f} m", 1)
    log(f"  served area {served.area_ha.sum():,.0f} ha of "
        f"{fields.area_ha.sum():,.0f} ha "
        f"({served.area_ha.sum() / fields.area_ha.sum() * 100:.0f}%)", 1)

    # cumulative conveyance loss from headworks to each field's reach
    surv = {}
    for n in nx.topological_sort(D):
        if n == head:
            surv[n] = 1.0
            continue
        best = 0.0
        for u, _, d in D.in_edges(n, data=True):
            best = max(best, surv.get(u, 0.0) * d["survival"])
        surv[n] = best
    fields["network_efficiency"] = [surv.get(e[1], np.nan)
                                    for e in fields.served_by]

    # Last mile: OSM does not map tertiary ditches here, so the distance from
    # the mapped reach to the field is modeled as an unmapped earthen ditch at
    # the field-ditch seepage rate. Treating it as lossless would flatter every
    # downstream result by hiding the leakiest part of the system.
    ut = NET["unmapped_tertiary"]
    ditch_loss = NET["conveyance_loss"]["percent_per_km"]["field_ditch"]["value"]
    if ut["enabled"]:
        last = (1.0 - ditch_loss / 100.0) ** (fields.dist_to_canal_m / 1000.0)
    else:
        last = 1.0
    fields["tertiary_efficiency"] = last
    fields["delivery_efficiency"] = fields.network_efficiency * last

    fields["in_command_area"] = fields.dist_to_canal_m <= ut["max_field_to_canal_m"]
    ok = fields.delivery_efficiency.notna() & fields.in_command_area
    log(f"\nconveyance efficiency headworks -> field inlet")
    log(f"  mapped network only : median "
        f"{fields.loc[ok, 'network_efficiency'].median():.3f}", 1)
    log(f"  unmapped last mile  : median "
        f"{fields.loc[ok, 'tertiary_efficiency'].median():.3f} "
        f"(median {fields.loc[ok, 'dist_to_canal_m'].median():.0f} m of ditch)", 1)
    log(f"  combined            : median "
        f"{fields.loc[ok, 'delivery_efficiency'].median():.3f}, "
        f"range {fields.loc[ok, 'delivery_efficiency'].min():.3f}"
        f"-{fields.loc[ok, 'delivery_efficiency'].max():.3f}", 1)
    log(f"\ncommand area (within {ut['max_field_to_canal_m']} m of the "
        f"connected network)")
    log(f"  {int(ok.sum())} fields, {fields.loc[ok, 'area_ha'].sum():,.0f} ha "
        f"({fields.loc[ok, 'area_ha'].sum() / fields.area_ha.sum() * 100:.0f}% "
        f"of derived farmland)", 1)
    log(f"  excluded: {int((~ok).sum())} fields, "
        f"{fields.loc[~ok, 'area_ha'].sum():,.0f} ha beyond the mapped network", 1)

    fields.to_parquet(INTERIM / "fields_networked.parquet")
    with open(INTERIM / "network.pkl", "wb") as fh:
        pickle.dump({"graph": D, "headworks": head}, fh)
    log(f"\nwrote {INTERIM / 'fields_networked.parquet'}")
    log(f"wrote {INTERIM / 'network.pkl'}")


if __name__ == "__main__":
    main()
