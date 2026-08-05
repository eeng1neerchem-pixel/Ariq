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
