# Ariq

Decision support for irrigation water allocation in **Mirzachul district,
Jizzakh, Uzbekistan**. Built for the President AI Award, August 2026.

Satellite agritech tells a farmer *when* to irrigate. In Uzbekistan the farmer
does not control when water arrives — it comes on a rotation set by the Water
Consumers' Association, through largely unmetered earthen canals with heavy
conveyance losses. **Ariq optimizes the schedule and the network, not the
field.** The customer is the WCA and the district water engineer.

## The result

Given the same water the district already withdraws (185.4 Mm³):

| | current practice | Ariq |
|---|---|---|
| worst-served field | 31% of its crop's need | **76%** |
| land below 70% service | 8,892 ha | **0 ha** |
| modelled yield loss (FAO-33) | 22% | **19%** |

Across a 32-sample sweep of every modelled coefficient, the worst-served field
lands between 65% and 94%. Even the pessimistic corner roughly doubles it.

**We do not lead with a water-saving percentage.** Measured over the same sweep
it ranges −5.1% to +20.8% and crosses zero, because it is pinned against a
published-norm baseline and ends up measuring our seepage assumption rather
than the schedule. The dashboard shows it with that caveat attached.

## Honesty

**There is no gate telemetry in this district.** No flow meters, no soil
probes, no discharge records. Every volume here is inferred from satellite
imagery, reanalysis weather, public canal geometry and published coefficients.
Nothing has been validated against a measured flow.

`config/provenance.yaml` classifies every layer as measured, reanalysis,
derived, modeled or synthetic, and the dashboard renders it directly.

## Run it

```bash
pip install -r requirements.txt

python pipeline/01_fetch.py       # ~1.8 GB, 1-2 h, resumable
python pipeline/02_fields.py
python pipeline/03_phenology.py
python pipeline/04_demand.py
python pipeline/05_network.py
python pipeline/06_optimize.py --sensitivity
python pipeline/07_export.py
python pipeline/audit.py          # 27 independent checks, must pass

cd web && npm install && npm run build
```

`audit.py` recomputes every reported quantity by a different route and checks
the optimizer's output against every constraint it claimed to respect. Run it
after any change — it has already caught four bugs that passed their own
sanity checks.

The dashboard makes **zero third-party requests**: no basemap, no tile server,
no font CDN. The demo works with the wifi off.

## Layout

```
config/      every coefficient, with a citation and an uncertainty range
pipeline/    01-07 run in order; each reads the previous stage from disk
web/         static dashboard (Vite + MapLibre), builds to web/dist
docs/        ASSUMPTIONS.md, PROGRESS.md, RUNBOOK.md
```

All data is free and public: Sentinel-2, Open-Meteo, OpenStreetMap,
Copernicus DEM, geoBoundaries. No API keys, no accounts.
