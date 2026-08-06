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

FAO-56 single crop coefficient: `ETc = Kc × ET0`, `net = ETc − P_eff`,
`gross = net / application efficiency`. Coefficients and citations in
`config/crop_coefficients.yaml`; efficiency and soil in `config/irrigation.yaml`.

Effective rainfall by the USDA SCS method (FAO-25), applied monthly then split
across decades in proportion to measured rainfall. Season rainfall is 84 mm
against 1,331 mm ET0, of which 80 mm is effective — a small correction, but
applied because most of it falls in March–April while wheat is growing.

Application efficiency 0.60 (furrow), range 0.55–0.65, swept in sensitivity.

### Stage transitions are derived per field, not from a calendar

This is the part worth defending in the deck. Each field's FAO-56 stage
boundaries come from its own NDVI curve, so a late-planted field gets a late
development stage. Two corrections were needed to make it work, both found by
inspecting curves rather than by assumption:

**Stage search is anchored to each field's NDVI peak, not to the first
threshold crossing.** On a bare pre-planting baseline NDVI is flat and noisy,
so a single speckly decade trips a first-crossing test. Measured: that put
**225 of 360 cotton parcels "in the ground" in March**, months before cotton is
planted, and inflated cotton ETc by roughly 150 mm. Walking outward from the
peak finds the last sustained rise, which is the real emergence. Planting is
then back-dated from emergence by the published initial-stage length, which
places cotton planting in late April without any calendar being hardcoded.

**Harvest is bounded by the published late-stage length, not by an NDVI
threshold.** After harvest the signal here does not return to bare soil —
next season's winter wheat is sown in October, so NDVI climbs again. Measured:
cotton ends the season at 0.56 normalized against a 0.25 harvest threshold, so
a threshold test never fires and Kc stays switched on all autumn. Onset of
senescence is still taken from NDVI; only the end is bounded by FAO-56 Table 11.

### Result and the sanity check

| crop | parcels | ha | ETc mm | net mm | gross m³/ha |
|---|---|---|---|---|---|
| cotton | 491 | 11,183 | 915–963 | 893–926 | 14,891–15,437 |
| perennial | 135 | 3,440 | 1,094 | 1,024 | 17,069 |
| winter wheat | 173 | 4,054 | 356 | 286 | 4,762 |
| wheat + second crop | 255 | 6,571 | 742 | 668 | 11,132 |

**District total: 25,248 ha, 316 Mm³ gross at the field, 12,513 m³/ha.**

Against the ICWC Syr Darya basin figure of **10.4 thousand m³/ha**, this is
**1.20×** — inside the 2× band the spec sets as the debugging trigger.

But the comparison deserves more care than a ratio. The ICWC figure is
*specific water consumption*: what is actually withdrawn per irrigated
hectare, including conveyance loss. Our figure is *full crop water
requirement* at the field, before conveyance. Those are not the same quantity,
and ours being higher is a substantive claim, not just a rounding difference.

Two things could produce it, and both are probably true in part:

1. **The district runs a deficit.** After conveyance losses, actual field
   delivery in the basin is likely 6,500–7,300 m³/ha against our 12,513 m³/ha
   requirement. Deficit irrigation is well documented in Uzbekistan and shows
   up in below-potential cotton yields. If so, fields here are *already*
   water-stressed, which is the reason scheduling matters rather than an
   embarrassment for the model.
2. **ERA5 overstates ET0 over irrigated land.** ERA5 does not model
   irrigation, so it simulates a drier, hotter surface than exists, raising
   vapour pressure deficit and inflating reference ET — a documented bias of
   order 10–25% for irrigated semi-arid regions.

Cotton is where the gap is widest: our net 8,900–9,300 m³/ha against published
Uzbek net cotton norms of roughly 5,000–7,000 m³/ha.

**We do not correct for this silently.** ET0 carries a multiplier with range
0.80–1.00 that is swept in the M4 sensitivity analysis, so its effect on the
savings figure is visible on screen rather than buried in a tuned constant.
This also makes the service-level sweep more informative, not less: the real
district plausibly operates at 50–60% of full ETc, and the sweep shows exactly
that curve.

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
