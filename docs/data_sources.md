# Data sources

Every external dataset, API or reference value that EcoRoute uses or plans to use. Update this file whenever a source is added, changed or dropped.

Status values:
- **in use**: the code depends on it now.
- **planned**: named in `docs/redesign/plan.md`, not wired yet.
- **verify**: licence or endpoint details must be confirmed when implemented.

## Geography

| Data | Source | Used for | Access | Licence / terms | Resolution / cadence | Status |
|---|---|---|---|---|---|---|
| Road network (geometry, highway class, maxspeed, lanes, oneway, surface, signals, stop/give-way, crossings, turn restrictions) | **OpenStreetMap** | Graph builder (`services/engine/graph_builder`) | Region extracts (`.osm.pbf`), e.g. Geofabrik, BBBike, planet.openstreetmap.org | ODbL 1.0; attribution "© OpenStreetMap contributors" (recorded in each snapshot's metadata) | Edited continuously; extracts updated daily | in use |
| Small test areas worldwide | **Overpass API** (`https://overpass-api.de/api/interpreter`, override with `ECOROUTE_OVERPASS_URL`) | Graph builder network tests (`-m network`): one cached global `place=city` list, then one ~1 km box per locale | HTTP POST | ODbL data; fair-use limits on public instances | Live | in use (tests only) |
| Elevation (node elevation, grade, climb/descent) | **Copernicus DEM GLO-30** (ESA / EU Copernicus) | Graph builder (`--dem-cache`), and grade on real traces | Public COG tiles: `https://copernicus-dem-30m.s3.amazonaws.com/<tile>/<tile>.tif`, tile `Copernicus_DSM_COG_10_{N|S}dd_00_{E|W}ddd_00_DEM`; absent (ocean) tiles answer 403/404. Endpoint checked 2026-12-14 by the network tests | Copernicus DEM licence, attribution required (licence text: verify) | ~30 m global, 1°×1° tiles of ~40 MB; a surface model (includes buildings/canopy) | in use |
| Road network, owner pipeline | OpenStreetMap via OSMnx / Overpass | `scripts/database/ingest_map.py` → PostGIS (owner) | Overpass | ODbL | On demand | in use (owner) |
| Base map and place search | **Mapbox** (tiles, geocoder) | Frontend map and search boxes | Mapbox API, token `VITE_MAPBOX_TOKEN` | Mapbox terms of service | — | in use |
| Time zone per location | **timezonefinder** (data from timezone-boundary-builder) | Local time-of-day features anywhere | Python package, offline | MIT (package); ODbL (boundary data) | Per package release | planned, verify |

## Weather

| Data | Source | Used for | Access | Licence / terms | Resolution / cadence | Status |
|---|---|---|---|---|---|---|
| Current and forecast weather: temperature, precipitation, snowfall, wind speed and direction, surface pressure, humidity, shortwave radiation | **Open-Meteo Forecast API** | Energy daemon: air density, headwind, wet/snow rolling resistance, HVAC load, cold start | HTTP, batched coordinates on a coarse grid over the graph | CC BY 4.0 data; free API for non-commercial use (check terms for production) | Hourly | planned, verify |
| Historical weather for recorded drives | **Open-Meteo Historical (archive) API** | Attaching weather to VED traces (Nov 2017 – Nov 2018) | HTTP | CC BY 4.0 | Hourly | planned, verify |

## Real driving and energy measurements

| Data | Source | Used for | Access | Licence / terms | Notes | Status |
|---|---|---|---|---|---|---|
| 1 Hz GPS speed traces plus measured fuel/energy for 383 cars (gasoline, HEV, PHEV, BEV) | **VED**: Vehicle Energy Dataset (Oh, LeBlanc, Peng, IEEE T-ITS 2022) | Real speed traces for the generator; residual-model training; held-out "vs reality" validation; traffic-state labels | https://github.com/gsoh/VED | Apache-2.0 | Recorded in one region; the region isn't a product scope | planned |
| VED map-matched to OSM, with speed limits, elevation, signals, crossings | **eVED** (Zhang et al., arXiv 2203.08630) | Easier map-matching and cross-checks | Per the paper's release | verify | — | planned, verify |

## Vehicle parameters and reference values

| Data | Source | Used for | Access | Licence / terms | Status |
|---|---|---|---|---|---|
| Road-load coefficients (A, B, C) per tested vehicle → rolling resistance and CdA class medians | **US EPA "Test Car List" data** | Default vehicle-class parameters | EPA data download | US public data | planned, verify |
| Vehicle model parameters (mass, power, efficiency, battery) | **NREL FASTSim vehicle database** | Cross-checking class defaults | GitHub (NREL/fastsim) | verify | planned, verify |
| CO2 per unit of fuel: 8,887 g CO2/US gal gasoline, 10,180 g/US gal diesel | **US EPA** "Greenhouse Gas Emissions from a Typical Passenger Vehicle" (EPA-420-F-23-014) | Checking the chemistry-derived factors (CO2 = fuel mass × carbon fraction × 44.01/12.011) | Public PDF | US public | planned |
| Fuel properties (density, lower heating value, carbon fraction) for petrol, diesel, CNG, LPG | Standard reference tables (source chosen at implementation, e.g. Argonne GREET) | Fuel → energy and CO2 conversion | — | verify | planned, verify |
| Electricity CO2 intensity | **One configurable value** (no per-country data, by design) | BEV/PHEV CO2 accounting | Config | — | planned |

## Assumptions (no source)

| Value | Where | Used for | Status |
|---|---|---|---|
| Global free-flow speed per OSM highway class (km/h), e.g. motorway 110, residential 30 | `services/engine/graph_builder/ecoroute_graph/tags.py` (`DEFAULT_MAXSPEED_KMH`), overridable with `--maxspeed-defaults` | Edges without a parseable `maxspeed` tag; flagged per edge (`edge_maxspeed_source = default`) | assumption: replace with a sourced or data-derived table |

## Software with bundled data

| Component | Use | Licence |
|---|---|---|
| RoutingKit (`services/engine/third_party/RoutingKit`) | CCH ordering, customization, queries | BSD 2-Clause |

## Removed with the rewrite (2026-12-13)

- Synthetic congestion labels (the old CSV generated by a hand-written formula): deleted; not a real data source.
- A single fixed weather point for one city: replaced by per-location weather on a grid.
