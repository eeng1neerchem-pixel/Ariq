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

**Segmentation method: SLIC, not felzenszwalb.** The spec suggested watershed
or felzenszwalb. Felzenszwalb was tried first and measured on 12 representative
blocks; it is bimodal on this imagery and has no usable operating point:

| scale | segments | median segment | block area retained |
|---|---|---|---|
| 500 | 991 | 0.0 ha | 80% |
| 1,500 | 329 | 0.0 ha | 20% |
| ≥4,000 | 12 | 87.8 ha | 4% (no split at all) |

Its `scale` parameter interacts with the normalized NDVI dynamic range, so it
jumps from pixel confetti straight to leaving blocks undivided. SLIC takes the
number of segments directly, so field size is *set* rather than discovered. It
is the same library (scikit-image) and the same superpixel family, so this is a
substitution within the spec's intent rather than a new dependency.

**Target field size is calibrated, not chosen.** The 285 OSM-surveyed parcels
in this district that pass the 0.5–50 ha filter have a **median area of
24.3 ha**. Subdivided blocks are cut to that same size. The alternative — 40 ha
sub-parcels — would have kept the total field count under the spec's 800, but
only by making fields larger than the 75th percentile of the ones actually
surveyed here. Field size is a physical property of the district, not a budget.

SLIC compactness is 0.5, measured: it retains 98.5% of block area against 77%
at 0.12 and 63% at 0.05. Lower compactness follows NDVI edges but produces
ragged shapes that then fail the sliver filter, throwing away irrigated land.

**Result: 1,054 parcels, 25,248 ha, 93.8% of the mapped farmland retained**
(280 surveyed + 774 segmented). Median 23.4 ha, p10 12.1, p90 39.2 — matching
the surveyed distribution. This **exceeds the spec's 200–800 target by ~30%**,
a consequence of calibrating to real field size; flagged rather than tuned away.

## 5b. Crop typing

K-means (k=5) on min-max normalized decadal NDVI curves, so clustering keys on
curve *shape* — when the crop grows — rather than absolute vigour. Clusters are
named afterwards by matching their mean curve to published phenology.

**This is unvalidated and no accuracy figure is computed.** There is no ground
truth for this district. The claim is "these five phenology groups exist and
their shapes match these published descriptions", not "these fields grow these
crops."

| cluster | inferred | parcels | ha | peak |
|---|---|---|---|---|
| 1 | winter wheat then second crop | 255 | 6,571 | May |
| 3 | cotton | 360 | 8,303 | Aug |
| 4 | winter wheat | 173 | 4,054 | Apr |
| 2 | perennial (orchard or lucerne) | 135 | 3,440 | Aug |
| 0 | cotton | 131 | 2,880 | Jul |

Two findings from the curves that change the model downstream:

**Double cropping is present and is detected explicitly.** Cluster 1 peaks at
NDVI 0.94 in May like textbook winter wheat, collapses to 0.25 by early July at
harvest — and then climbs again to 0.83 in September. That is a second crop
planted on the same parcel after the wheat. Applying a wheat Kc curve that ends
in June to those 255 parcels (6,571 ha, a quarter of the irrigated area) would
understate their seasonal water demand by roughly a whole crop. Detection is by
two separated peaks with a trough between; thresholds in `processing.yaml`.

**The perennial cluster is deliberately hedged.** Cluster 2 never drops below
0.48 and holds cover all season, which is orchard-like, but it has a mid-season
dip more typical of lucerne cut for fodder. Orchard and lucerne cannot be told
apart from NDVI shape alone, so the label says so. Both are season-long water
users, which is what matters for the Kc curve.

One decade, **2025-04-D2 (11–20 April)**, has no usable imagery — the only
scenes are 78–100% cloud and one tile is missing entirely. It is interpolated
from 8 and 23 April. Overall 8.7% of parcel-decade cells are interpolated.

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
