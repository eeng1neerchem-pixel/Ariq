"""Sanity check on the fetched OSM data, clipped to the district polygon.

Confirms the canal network that justified choosing Mirzachul is actually
present in the M1 cache, and reports the connectivity the optimizer will see.
"""
import json

import geopandas as gpd
import networkx as nx
from shapely.geometry import LineString, MultiLineString, Polygon
from shapely.ops import unary_union

from common import RAW, load_config, log

CFG = load_config("aoi")
CRS = CFG["projection"]["working_crs"]

district = gpd.read_file(RAW / "aoi" / "district.geojson").to_crs(CRS)
poly = district.geometry.iloc[0]

ways = json.loads((RAW / "osm" / "waterways.json").read_text())
rows = []
for el in ways["elements"]:
    g = el.get("geometry")
    if not g or len(g) < 2:
        continue
    rows.append({"osmid": el["id"],
                 "waterway": el["tags"].get("waterway"),
                 "name": el["tags"].get("name"),
                 "geometry": LineString([(p["lon"], p["lat"]) for p in g])})
w = gpd.GeoDataFrame(rows, crs="EPSG:4326").to_crs(CRS)
w = w[w.geometry.intersects(poly)].copy()
w["geometry"] = w.geometry.intersection(poly)
w = w.explode(index_parts=False)
w = w[(w.geom_type == "LineString") & (w.geometry.length > 0)]
w["km"] = w.geometry.length / 1000

log("waterways clipped to district:")
for t, grp in w.groupby("waterway"):
    log(f"  {t:6s} {grp['km'].sum():7.1f} km  ({len(grp)} segments)", 1)

irr = w[w.waterway.isin(["canal", "ditch"])]
noded = unary_union(list(irr.geometry))
segs = list(noded.geoms) if isinstance(noded, MultiLineString) else [noded]
G = nx.Graph()
for s in segs:
    c = list(s.coords)
    a, b = (round(c[0][0], 1), round(c[0][1], 1)), (round(c[-1][0], 1), round(c[-1][1], 1))
    if a != b:
        G.add_edge(a, b, km=s.length / 1000)
comps = sorted(nx.connected_components(G),
               key=lambda c: sum(d["km"] for *_, d in G.subgraph(c).edges(data=True)),
               reverse=True)
ckm = [sum(d["km"] for *_, d in G.subgraph(c).edges(data=True)) for c in comps]
log(f"\nirrigation network (canal+ditch): {sum(ckm):.0f} km")
log(f"  segments after noding: {len(segs)}, nodes {G.number_of_nodes()}", 1)
log(f"  components: {len(comps)}, largest {ckm[0]:.0f} km "
    f"({ckm[0] / sum(ckm) * 100:.0f}%)", 1)
log(f"  top 5 components: {sum(ckm[:5]) / sum(ckm) * 100:.0f}%", 1)

farm = json.loads((RAW / "osm" / "farmland.json").read_text())
polys = []
for el in farm["elements"]:
    g = el.get("geometry")
    if not g or len(g) < 4:
        continue
    p = Polygon([(q["lon"], q["lat"]) for q in g])
    if p.is_valid and not p.is_empty:
        polys.append(p)
fs = gpd.GeoSeries(polys, crs="EPSG:4326").to_crs(CRS)
fs = fs[fs.intersects(poly)]
fs = fs.intersection(poly)
fs = fs[~fs.is_empty]
ha = fs.area / 1e4
log(f"\nfarmland parcels intersecting district: {len(ha)}")
log(f"  total {ha.sum():.0f} ha = {ha.sum() / (poly.area / 1e4) * 100:.1f}% of district", 1)
log(f"  within 0.5-50 ha: {((ha >= 0.5) & (ha <= 50)).sum()}", 1)
log(f"  oversized >50 ha: {(ha > 50).sum()} blocks, {ha[ha > 50].sum():.0f} ha", 1)
