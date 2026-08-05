# Runbook

How to rebuild Ariq from nothing. No API keys, no accounts, no paid services.

## Requirements

Python 3.11+ and Node 20+.

```bash
pip install -r requirements.txt
```

## Rebuild the data

Run the pipeline in order. Every stage caches to disk and is resumable — if a
download fails partway, rerun the same command and it picks up where it stopped.

```bash
python pipeline/01_fetch.py
```

Downloads roughly 1.2 GB into `data/raw/` and takes 1–2 hours on a normal
connection, almost all of it Sentinel-2 imagery. To iterate on the non-imagery
layers without waiting:

```bash
python pipeline/01_fetch.py --skip-s2
```

To verify the canal network and parcel coverage in the cache:

```bash
python pipeline/check_network.py
```

## Notes for anyone re-running this

**Overpass will reject you without a User-Agent.** The `kumi.systems` mirror
returns HTTP 429 for requests without a descriptive one. `config/aoi.yaml`
sets it; don't remove it.

**Overpass region-wide area lookups time out.** Querying
`area["ISO3166-2"="UZ-JI"]` returns HTTP 504. Resolve the region's relation id
first and query `area(36<relid>)`, or use a bbox, as the pipeline does.

**The AOI straddles four Sentinel-2 tiles.** Mirzachul sits near the corner of
42TUK, 42TUL, 42TVK and 42TVL, so each date is mosaicked from up to four tiles
onto a fixed grid. Some dates cover the district only partially; that is
expected and is handled downstream, not treated as an error.

**Sentinel-2 access is anonymous but needs GDAL configured for it.**
`01_fetch.py` sets `AWS_NO_SIGN_REQUEST=YES` and
`GDAL_DISABLE_READDIR_ON_OPEN=EMPTY_DIR` before importing rasterio. Setting
them after the import has no effect.

## Changing the area of interest

Everything AOI-specific lives in `config/aoi.yaml` — district name, bbox,
season, tile list, DEM tiles, weather point. No coordinates are hardcoded in
any `.py` file. Changing district means editing that file and re-running the
pipeline, though the DEM and Sentinel-2 tile lists must be updated to match the
new extent.
