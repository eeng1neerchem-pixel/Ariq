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

Coefficients in `config/network.yaml`, each with a citation and a range.
**Every value in this section is modeled.** No cross-section has been surveyed,
no discharge measured, no gate instrumented anywhere in this district.

### Flow direction is topological, and the DEM cannot do it

This was measured rather than assumed. Fitting a plane to Copernicus GLO-30
over the district:

| quantity | measured |
|---|---|
| total relief across district | 32.0 m |
| regional gradient | **0.564 m/km** |
| residual scatter about the plane | **1.28 m** (1σ) |
| downhill bearing | 331° (NNW) |

Over a 1 km canal reach the elevation signal is 0.56 m and the DEM noise is
1.28 m — **the noise is 2.3× the signal**. Differencing GLO-30 elevations
across a reach here produces close to random directions.

So the DEM is used only to locate the upstream end of the network at kilometre
scale, and direction is then propagated by graph traversal outward from the
headworks. The result is a DAG.

### Result

Network noded at true intersections (not endpoint-snapped): 180 reaches,
363 km, 25 components, largest 234 km. Only the connected component is
modeled. Canal order is from topology — how much network length lies
downstream of each reach — because only one canal in the district carries a
name tag, so OSM tags give almost no ordering information.

| order | reaches | km | loss %/km | capacity m³/s | max command |
|---|---|---|---|---|---|
| main | 22 | 46.2 | 0.8 | 1.96–19.55 | 19,553 ha |
| distributary | 25 | 60.7 | 2.0 | 0.15–3.07 | 3,069 ha |
| field ditch | 75 | 127.4 | 4.5 | 0.15–1.76 | 1,761 ha |

### Capacity is sized from command area, not guessed per order

`discharge = design duty × commanded area`, at 1.0 l/s/ha (range 0.8–1.2), the
standard design duty for furrow-irrigated cotton and wheat in Central Asia.

An earlier version used one flat capacity per canal order — main 25,
distributary 4.0, field ditch 0.6 m³/s. That was wrong, and the way it was
wrong is instructive. Because OSM under-maps tertiary ditches here, a single
mapped "field ditch" stands in for several real ones and serves roughly ten
fields, but it was given one ditch's capacity. Checked against the baseline —
which represents what the district already does today — the flat figures
produced **18 reach-decades of overload, worst case 1.61× capacity, every one
of them on a field ditch**, while peak flow at the headworks reached only
10.8 m³/s against an assumed 25. The network was being throttled at the wrong
end, and a schedule that the district demonstrably achieves in practice came
out infeasible.

Peak flow under the baseline works out at **0.60 l/s/ha**, comfortably inside
the published 0.8–1.2 design range — an independent sign that the network as
modelled is the right size.

Capacity is sized on the modelled command area only. Real reaches also serve
land excluded for being too far from a mapped canal, so true capacity is likely
higher; this is deliberately the conservative choice, so the headline result
cannot be accused of resting on generous canals.

With capacity properly enforced, **the headworks limit binds in 3 of 24 decades
and reach capacity binds on 17 of 89 reaches.** The network is a real
constraint on the schedule, not decoration.

### The unmapped last mile

The median field centroid sits **1,271 m** from the nearest mapped reach. OSM
does not map tertiary ditches in this district. Water plainly does not travel
that distance for free, so an unmapped earthen ditch is modeled from the
mapped reach to the field at the field-ditch seepage rate. Treating that
distance as lossless would flatter every downstream result, because earthen
tertiary ditches are exactly where conveyance loss is worst.

| conveyance, headworks → field inlet | median |
|---|---|
| mapped network | 0.789 |
| unmapped last mile | 0.963 |
| **combined** | **0.754** |

Combined with furrow application efficiency of 0.60, overall system efficiency
is **0.45** — consistent with published Uzbek figures of roughly 0.45–0.55,
which is a useful independent check on the whole chain.

**Command area: 735 fields, 17,823 ha (71% of derived farmland).** The other
319 fields (7,425 ha) lie more than 2 km from any reach of the connected
network and are excluded rather than served by an invented canal.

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

### Initial soil moisture, and why it changed the answer by 40 points

The root zone is not empty on 1 March. Winter precipitation recharges it, and
leaching irrigation to flush salts is standard practice across Uzbekistan,
which fills the profile close to field capacity before the season opens. It is
modeled at 0.80 of readily available water, range 0.60–1.00.

Omitting it is not a small error. A cumulative service constraint then bites in
the very first decade: any field whose rotation turn falls later scores zero
service for the entire season no matter how well it is irrigated afterwards.
That is an artifact of where the model starts, not a failure of the schedule.
With it omitted the apparent saving was **49.5%**; with it included, **8.6%**.
A 49.5% headline would not have survived one question from a water engineer.

### Why the headline comparison is "same water", not "same service"

The equal-service comparison **cancels algebraically** against a norm-anchored
baseline, and the sensitivity sweep is what exposed it. If the baseline
withdraws a fixed N (it is pinned to the published norm), its service is
approximately N·eff/demand, so matching that service costs
(N·eff/demand)·demand/eff = N. The saving tends to zero by construction.

Measured, over 32 samples: baseline withdrawal had a standard deviation of
**exactly zero** (185.4 Mm³ in every sample) while optimized withdrawal ranged
146.8–194.8 Mm³ purely with the seepage assumption. The resulting "saving" was
8.1% median but ranged **−5.1% to +20.8%**, correlated −0.92 with the seepage
coefficient. That is not a finding about scheduling; it is an artifact of
comparing a pinned quantity against a floating one.

**The primary comparison therefore holds the water fixed and asks what it
buys.** This does not cancel, and it is the question a WCA is actually judged
on: not the district mean, but whether the tail-end farmer got water.

| on identical water (185.4 Mm³) | baseline | optimized |
|---|---|---|
| worst-served field | 0.310 | **0.762** |
| 10th percentile field | 0.495 | **0.762** |
| mean service | 0.712 | 0.767 |
| yield loss (FAO-33) | 0.271 | **0.222** |
| hectares below 70% service | 8,892 | **0** |

### The two claims under sensitivity, side by side

32-sample Latin hypercube over conveyance loss, canal capacity, application
efficiency, the ET0 multiplier and headworks availability. This is the whole
argument for preferring the first claim:

| claim | median | 10th–90th | full range |
|---|---|---|---|
| **primary** — worst-served field, same water | **0.315 → 0.801** | 0.652–0.937 | — |
| secondary — saving at equal mean service | 8.1% | −0.9% to 14.8% | **−5.1% to +20.8%** |

The primary band never comes near the baseline's 0.315 in any of the 32
samples: even the 10th-percentile outcome (0.652) roughly doubles the
worst-served field. The secondary band **crosses zero**, because it is
measuring an artifact. Median yield loss falls 0.224 → 0.185 across the sweep.

The equal-service saving is retained as a secondary figure, with its structural
weakness stated rather than hidden. Reporting it alone — as a confident 8.1% —
would be the single most attackable number in this project.

**Solver note.** The max-min problem is solved by bisection on the service
level using the minimize-withdrawal LP, not by a direct max-min LP with
service as a decision variable. The direct form is badly degenerate: once the
minimum service reaches its maximum, every feasible allocation is equally
optimal, so CBC returns an arbitrary vertex. In practice it dumped the whole
allocation into decade 0 against the headworks cap, left the other 23 decades
empty, starved the binding field and reported a minimum service of 0.196 while
using 13 of 185 Mm³. Bisection reuses the LP whose objective actually
discriminates between solutions.

Ky (FAO-33) is used to **report** yield loss, not to weight the objective.

## 9. The audit

`pipeline/audit.py` runs 27 independent checks after any pipeline change. It
does not re-run the pipeline and trust it — it recomputes each reported
quantity by a different route, and checks the optimizer's own output against
every constraint the optimizer claimed to respect.

It exists because this project has repeatedly produced results that passed
their own top-line sanity check while being wrong one level down. The checks
cover units and arithmetic, conveyance efficiency, the baseline's anchoring to
the published norm, optimizer feasibility against every constraint, budget
equality between the two schedules, service levels recomputed from the raw
schedules, agreement between the dashboard payload and the model, and the
sensitivity sweep's coverage.

### What the first audit run found

**Canal capacity was never enforced.** The graph node keys are `(x, y)` tuples,
but a column of them written to Parquet comes back as numpy arrays, which are
unhashable. Passing one to `networkx.shortest_path` does *not* raise a type
error: `__contains__` swallows the TypeError and returns `False`, so networkx
raises `NodeNotFound` — and the handler for that quietly produced an empty
path. **All 735 fields had an empty route, so the canal capacity constraint
loop iterated over nothing and no capacity constraint was ever added to the
LP.** The optimizer had been solving a materially weaker problem than claimed.

Worse, the feasibility check written earlier to test the baseline against
capacity used the same broken routing, so it reported zero violations while
checking nothing at all.

Two fixes: node lookups now go through `common.node_key()`, and an empty route
raises loudly instead of silently weakening the problem.

Enforcing capacity then exposed the flat-figure capacity error described in
section 7. After both fixes the headline numbers are unchanged — worst-served
field 0.310 → 0.762 — but they are now produced by a model where capacity is
genuinely enforced and sized defensibly, and where the binding constraints can
be pointed at.

The remaining four audit failures on that run were **tolerance bugs in the
audit itself**: absolute tolerances of 1e-6 m³ against quantities of order
10⁵ m³, well below CBC's own convergence tolerance. Worst true excess was
4.9 × 10⁻³ m³ on a 66,089 m³ root zone, a relative error of 7 × 10⁻⁸. The
tolerances are now relative.

### Why capacity shows zero correlation with the result

The sensitivity sweep reports a Spearman correlation of −0.00 between
`capacity_scale` and the saving, which looks at first like the constraint is
inert. It is not. Tested directly, holding the water budget fixed and varying
capacity alone:

| capacity | guaranteed worst-field service |
|---|---|
| ×0.10 | 0.234 |
| ×0.25 | 0.414 |
| ×0.40 | 0.594 |
| ×0.60 | **0.762** |
| ×1.00 | **0.762** |
| ×1.60 | **0.762** |

The constraint works — it bites hard below about ×0.5. Across the swept range
of ×0.6 to ×1.6 it simply is not the limiting factor, because the **water
budget binds first**. Capacity still binds on 17 of 89 individual reaches at
the optimum, but relaxing or tightening it within the plausible range does not
change what the district can achieve with the water it has.

That is a substantive result rather than a null one: in this district the
constraint is how much water there is, not how fast the canals can move it.
Lining canals to raise capacity would not help; the binding limits are water
availability and conveyance loss.
