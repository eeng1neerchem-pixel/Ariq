# Assumptions

Every coefficient, threshold and modelling choice in Ariq, with its source.
Written as the pipeline is built, not reconstructed afterwards.

**The governing limitation:** Ariq has no gate telemetry, no flow meters and no
soil moisture probes. No number in this system has been validated against a
measured flow in this district. Everything below is either a public
observation, a published coefficient, or an inference we are responsible for.

---

## 1. District selection

**Chosen: Mirzachul (Mirzachoʻl) district, Jizzakh region.** 596 km²,
bbox `67.8945, 40.5100, 68.2556, 40.8592`, roughly 31 × 39 km. The Hungry
Steppe — Soviet-era planned irrigation.

Selected by measurement on 2026-08-05, not by reputation. All OSM waterways in
Bukhara, Syrdarya and Jizzakh regions (2,857 ways) were downloaded and
attributed to ADM2 units, then ranked by irrigation-canal density.

| District | Region | canal km | ditch km | km/km² | farmland | giant component |
|---|---|---|---|---|---|---|
| **Mirzachul** | **Jizzakh** | **236** | **104** | **0.547** | **52.8%** | **69%** |
| Vabkent | Bukhara | 97 | 7 | 0.362 | 0.1% | 13% |
| Zafarabad | Jizzakh | 119 | 19 | 0.313 | 16.2% | 21% |
| Bukhara | Bukhara | 238 | 69 | 0.256 | 0.6% | 62% |
| Akaltin | Syrdarya | 82 | 48 | 0.226 | 76.3% | 66% |
| Mirzaabad | Syrdarya | 135 | 58 | 0.193 | 19.9% | 52% |

Region totals are a poor guide because they are diluted by desert: Bukhara has
the most canal (2,720 km) but the lowest density (0.06 km/km²). Mirzachul wins
on density by 1.5× over the next candidate and is the only district that is
simultaneously dense, well mapped for farmland, and topologically connected.

Runner-up was Akaltin (Syrdarya): far better parcel coverage (1,243 polygons,
76% of district) but only 131 km of canal against Mirzachul's 340 km. Since the
network optimizer is the core contribution, canal richness was weighted higher.

**Measurement caveat that changed the answer.** A first connectivity pass that
snapped only OSM way *endpoints* reported Mirzachul as 60 fragments with 12.6%
of length in the largest component — which would have disqualified it. That
figure is an artifact: it misses T-junctions where a ditch branches off the
middle of a canal. After proper noding (`shapely.ops.unary_union`, which splits
lines at true intersections), the real figure is **26 components with 69% of
length in one connected network**. Endpoint-only snapping systematically
overstates fragmentation in canal networks and must not be used to judge one.

Values re-measured from the M1 cache, clipped to the district polygon:
canal 259 km, ditch 104 km, drain 106 km; 25 components, largest 234 km (65%).
The small differences from the table above come from bbox-vs-region querying
and polygon clipping rather than midpoint attribution.

## 2. Season and time unit

Season 2025-03-01 to 2025-10-31, the most recent complete growing season.

The time unit throughout is the **decade (dekada)**: days 1–10, 11–20, and
21–end of each month, giving 24 decades. This is the unit Uzbek water
accounting actually uses. The third decade is 8–11 days long depending on the
month; that irregularity is real and is preserved rather than smoothed into
uniform 10-day bins.

## 3. Data sources and their provenance class

Full classification is in `config/provenance.yaml`, which the dashboard renders
directly. Summary of the non-obvious calls:

**Open-Meteo is reanalysis, not measurement.** The Archive API serves ERA5,
a physical model constrained by assimilated observations. It is not a station
record. Classifying it as "measured" would be wrong, and on a project whose
credibility rests on provenance it is exactly the error worth avoiding. It has
its own class, `reanalysis`.

ERA5's native resolution (~9–25 km) is coarser than the 31 × 39 km district, so
a single point at the district centroid represents the whole AOI. Per-field
weather variation is not resolvable and is not claimed.

Measured season totals at 40.685 N, 68.075 E: **ET0 1,331 mm, rainfall 84 mm.**

**OSM geometry is measured in position, not in completeness.** Canal positions
are volunteer-surveyed and trustworthy. Coverage is not guaranteed — unmapped
ditches exist and are invisible to this tool. Only one canal in the district
carries a name tag, so canal order cannot be read from tags and is derived from
network topology instead.

## 4. Terrain and flow direction

Copernicus DEM GLO-30, ~2–4 m vertical accuracy.

**Flow direction is not taken from per-edge DEM gradient.** Mirzachul is
extremely flat. Canal design slopes are on the order of 10–50 cm/km, which is
an order of magnitude *below* the DEM's vertical noise floor. Differencing
GLO-30 elevations across a single canal reach therefore yields essentially
random directions on the distributary network.

Instead, direction is assigned by **graph traversal outward from the headworks
offtake**, with the DEM used only for a regional gradient fitted over kilometre
scales to identify which end of the network is upstream. This is classified as
`modeled` in the provenance table.

## 5. Field parcels

OSM `landuse=farmland` gives 491 polygons intersecting the district, totalling
26,902 ha (45.1% of district area).

Of these, only **282 fall within the 0.5–50 ha plausibility filter**. The
remaining **186 polygons exceed 50 ha and hold 20,245 ha** — these are
aggregated blocks (former kolkhoz units), not individual fields.

Using OSM alone would therefore discard three quarters of the irrigated area.
The approach is a **hybrid**: OSM farmland provides the crop mask and the
surveyed outer boundaries, and the oversized blocks are subdivided by NDVI
segmentation. Sub-parcel boundaries produced this way are `derived`, not
`measured`, and are tagged as such.

## 6. Water demand

*(M3 — to be completed)*

Sanity anchor: ICWC reports specific water consumption in the Syr Darya basin
at **10.4 thousand m³/ha**. The district total will be checked against this;
a discrepancy beyond ~2× is treated as a bug, not a finding.

## 7. Network and conveyance

*(M4 — to be completed. Coefficients in `config/network.yaml`.)*

## 8. Optimizer formulation

The optimizer minimizes headworks withdrawal subject to a **hard service-level
constraint**: each field must receive at least X% of its ETc requirement in
each crop stage. X is swept to produce a water-versus-service-level curve.

This departs from a formulation that minimizes withdrawal plus a penalty on
unmet demand. That form requires an exchange rate between cubic metres and
yield loss, which does not exist naturally and would have to be invented — the
headline savings figure would then be a function of a constant we chose. Making
service level a constraint and sweeping it removes that free parameter, and
turns the claim into "the same crop outcome for X% less water", which can be
defended without appeal to a weighting we picked.

The baseline is anchored to the published basin norm (10.4 thousand m³/ha)
rather than constructed by us, so that the comparison is against documented
current practice rather than a strawman of our own design.

Savings are reported as a **range** from a sensitivity sweep over both seepage
coefficients and canal capacity. Capacity is included because it is what
actually binds the schedule and is no better constrained than seepage.
