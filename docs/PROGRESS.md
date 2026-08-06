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
