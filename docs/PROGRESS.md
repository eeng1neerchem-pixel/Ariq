# Progress

What works, and what is still fake. Updated after each milestone.

## M1 — Data acquisition (2026-08-05)

**Works.** `python pipeline/01_fetch.py` runs end to end from an empty cache and
is resumable at every step. It retrieves the district boundary (geoBoundaries
ADM2), the OSM canal network (259 km canal, 104 km ditch, 106 km drain clipped
to the district), 491 OSM farmland polygons, ERA5 daily ET0 and rainfall for the
full season, both Copernicus DEM tiles, and Sentinel-2 red/NIR/SCL mosaicked
onto a fixed 3094 × 3909 pixel grid at 10 m in UTM 42N. 160 scenes across 45
dates at under 20% cloud, covering every decade of the season.

**Not yet real.** Nothing downstream exists — no parcels, no NDVI, no demand,
no network graph, no optimizer. The district was chosen by measurement rather
than assumption (see ASSUMPTIONS.md §1), including one correction that mattered:
endpoint-only snapping made the canal network look 5× more fragmented than it
is, and would have ruled out the right district.

**Known limitation carried forward.** Some dates have partial tile coverage
(the district sits near a corner of four MGRS tiles), so per-date coverage
ranges below 100%. M2 must mask on coverage, not assume full scenes.

## M2 — Fields and phenology (2026-08-06)

**Works.** `02_fields.py` produces 1,054 parcels covering 25,248 ha, retaining
93.8% of the mapped farmland: 280 kept with their surveyed OSM boundaries and
774 cut out of oversized blocks by SLIC segmentation of a four-date NDVI
composite. Median parcel 23.4 ha, matching the 24.3 ha median of the surveyed
parcels it was calibrated against. `03_phenology.py` extracts a decadal NDVI
series per parcel (rasterize once, reduce with bincount — 45 dates over 1,054
parcels in about a minute) and clusters the normalized curves into five
phenology groups whose mean curves are plotted in `docs/figures/`.

The curves check out against published phenology: a cluster peaking in
April-May and senescent by July (winter wheat), one emerging in May and peaking
in August (cotton), and one holding cover all season.

**Still fake, or at least unproven.** Crop type is inferred from curve shape
alone and is unvalidated — there is no ground truth for this district and no
accuracy figure is computed. The five clusters are phenology groups that match
published descriptions, which is a weaker claim than classification. Nothing
downstream exists yet: no water demand, no canal graph, no optimizer.

**Two things the imagery changed.** Felzenszwalb turned out to have no usable
operating point on this data (either no split or pixel confetti) and was
replaced with SLIC, which takes field size as a parameter. And a quarter of the
irrigated area is **double cropped** — wheat harvested in June, a second crop
peaking in September. That was found in the curves, not assumed, and M3 must
give those parcels a two-crop Kc sequence or it will understate their demand by
close to a full season.

## M3 — Water demand (2026-08-06)

**Works.** `04_demand.py` produces per-field, per-decade gross water
requirement in m³ by FAO-56, with every coefficient in
`config/crop_coefficients.yaml` carrying a citation. Stage transitions are
derived from each field's own NDVI curve, and the 255 double-cropped parcels
are run as a two-crop sequence split at the trough between their peaks.
District total is 25,248 ha, 316 Mm³, **12,513 m³/ha** — 1.20× the published
ICWC Syr Darya basin norm, inside the 2× sanity band.

**Two bugs caught by looking at curves rather than at totals.** Stage detection
originally used the first threshold crossing, which put 225 of 360 cotton
parcels in the ground in March because the bare pre-planting NDVI baseline is
noisy; it is now anchored to each field's peak and walked outward. And harvest
was undetectable by NDVI threshold because October re-greening from next
season's wheat keeps the signal up, so Kc never returned to zero; the late
stage is now bounded by the published FAO-56 stage length. Together those
were worth about 2,100 m³/ha of phantom district demand.

**Still uncertain, deliberately left visible.** Our requirement runs above the
published norm, most visibly for cotton. That is partly a real deficit — this
district probably cannot deliver full ETc, which is the argument for
scheduling — and partly ERA5 overstating ET0 over irrigated land, since the
reanalysis does not model irrigation. Rather than tune a constant to close the
gap, ET0 carries a 0.80–1.00 multiplier that M4 sweeps, so the effect on the
savings number is on screen. Nothing about conveyance, the canal graph, or the
optimizer exists yet.

## M4 — Network and optimizer (2026-08-06)

**Works.** `05_network.py` builds a directed acyclic graph of 180 noded
reaches over 363 km, orients it by traversal from the headworks, classifies
canal order from topology, assigns per-reach seepage, and snaps every field to
its serving reach. `06_optimize.py` runs the LP on 735 fields × 24 decades
(17,640 decision variables) with hard cumulative service constraints, canal
capacity per reach per decade, headworks seasonality, root-zone capacity and a
minimum irrigation interval. `07_export.py` emits static GeoJSON/JSON.

Headline, on identical water: the worst-served field goes from 0.310 to 0.762,
and hectares below 70% service go from 8,892 to zero. Across a 32-sample
sensitivity sweep the worst-served field goes 0.315 → 0.801 (10th–90th
percentile 0.652–0.937), so even the pessimistic corner of the parameter space
roughly doubles it. Median yield loss falls 0.224 → 0.185.

**Three corrections, each of which would have shipped a wrong number.**
Initial soil moisture was missing, which made a cumulative service constraint
bite in decade 0 and zero out any field whose rotation turn fell later; that
alone moved the apparent saving from 49.5% to 8.6%. The service metric was
measuring per-decade min(delivered, demand), which discards most of a furrow
application and reported achieved service below the level the LP was
constrained to meet. And the direct max-min LP was degenerate — CBC dumped
everything into decade 0 and reported 0.196 while using 13 of 185 Mm³ — so it
is now solved by bisection on the well-behaved minimize-withdrawal LP.

**The comparison itself had to be reframed, and the sensitivity sweep is what
caught it.** Comparing at equal service level against a norm-anchored baseline
cancels algebraically: baseline withdrawal is pinned by the published norm
(standard deviation exactly zero across 32 samples) while optimized withdrawal
floats with the seepage assumption. The resulting "saving" ranged −5.1% to
+20.8% and correlated −0.92 with seepage — an artifact, not a finding. The
primary claim now holds water fixed and asks what it buys.

**Still fake.** Every network coefficient is modeled: no cross-section
surveyed, no discharge measured, no gate instrumented. The last mile is
literally invented geometry — OSM maps no tertiary ditches, so the median
1,271 m from reach to field is modeled as earthen ditch. 29% of derived
farmland lies outside the connected network and is excluded entirely. No
dashboard yet.

## M5 — Dashboard (2026-08-06)

**Works.** A static Vite + vanilla TypeScript site with MapLibre, four views —
plan water demand, trace the network, compare schedules, check the sources —
building to `web/dist/` at about 3 MB for GitHub Pages. Typecheck is clean.

**It is genuinely offline.** No basemap, no tile server, no font CDN, no
analytics: every request is same-origin for a file the pipeline emitted. There
is deliberately no background map, because a raster tile source would be a
network call at demo time; only measured canal geometry and derived parcels are
drawn, which also keeps the map honest about what is real.

**The ledger is the centre of it.** The season is 24 decade columns and every
field is a row, baseline beside optimized in the same ink at the same scale.
The argument is in the pattern rather than in any number: the baseline prints as
regular diagonal banding because a fixed rotation ignores what is growing, while
the optimized panel bends to phenology — wheat rows fill early and stop by July,
cotton rows fill through July and August. The one saturated colour in the whole
interface is reserved for the service column, where it shows what each field
gains.

**One bug worth recording.** The service level was first recomputed in
TypeScript for the KPI cards. The browser cannot see initial soil storage, so
that reimplementation reported land below 70% service going from 6,958 ha to
17,823 ha — an increase, and visibly wrong on screen. Per-field service is now
exported from the optimizer and the frontend only displays it. Model arithmetic
does not belong in the view layer.

**Still fake.** Everything M4 flagged still stands: no coefficient in the
network model has been measured in this district. The dashboard now states that
on every view rather than only in the docs.

## Audit and deploy prep (2026-08-06)

**Works.** `pipeline/audit.py` runs 27 independent checks and all pass. It
recomputes every reported quantity by a different route and tests the
optimizer's output against every constraint the optimizer claimed to respect,
rather than re-running the pipeline and believing it. The production build was
verified genuinely offline: every network request on the built site is
same-origin, with no third-party host of any kind.

**The audit found a serious bug on its first run: canal capacity was never
enforced.** Graph nodes are `(x, y)` tuples, but a column of them written to
Parquet returns numpy arrays, which are unhashable. `networkx` does not raise a
type error for that — `__contains__` swallows the TypeError and returns False,
so it raises `NodeNotFound`, and the handler for that quietly produced an empty
path. All 735 fields had an empty route, so the capacity constraint loop
iterated over nothing. The optimizer had been solving a materially weaker
problem than claimed for the whole of M4. The earlier feasibility check written
to catch exactly this used the same broken routing, so it reported zero
violations while checking nothing.

**Enforcing capacity then exposed a second error.** The flat per-order
capacities were wrong: a single mapped field ditch stands in for several
unmapped ones and serves ~10 fields, but carried one ditch's 0.6 m³/s. That
made the baseline itself infeasible in 18 reach-decades while the headworks ran
at 10.8 of an assumed 25 m³/s. Capacity is now sized as design duty × commanded
area, which is how canals are actually designed, and the district's peak duty
of 0.60 l/s/ha sits inside the published 0.8–1.2 range.

**Headline numbers are unchanged** — worst-served field 0.310 → 0.762, land
below 70% service 8,892 → 0 ha — but they now come from a model where capacity
is genuinely enforced and defensibly sized. Capacity is not inert: the
headworks limit binds in 3 of 24 decades and reach capacity on 17 of 89 reaches.

**Also caught before it cost anything:** `web/public/data/` was gitignored, so
a GitHub Pages build from a clean checkout would have deployed an empty
dashboard.

**Still blocked on the user.** Deployment needs GitHub authentication, which is
theirs to do. The workflow, README and repo are ready to push.
