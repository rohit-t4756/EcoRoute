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
| Small test areas worldwide | **Overpass API** (`https://overpass-api.de/api/interpreter`, override with `ECOROUTE_OVERPASS_URL`) | Graph builder network tests and the Phase 9 integration network test (`-m network`): one cached global `place=city` list, then one ~1 km box per locale; overpass-api.de returned 502 on 2026-12-19, and the mail.ru instance (row below) served the boxes | HTTP POST | ODbL data; fair-use limits on public instances | Live | in use (tests) |
| Road network over the VED extent | **Overpass API**, instance `https://maps.mail.ru/osm/tools/overpass/api/interpreter` (overpass-api.de returned 502/504 on 2026-12-14) | `scripts/data/fetch_osm_bbox.py --tiles 5`: drivable `highway` ways, their nodes and restriction relations in 25 tiles, merged to `data/osm/ved_extent.osm.pbf` (bbox, query, sha256 and fetch time in the `.json` beside it) → `data/graphs/ved_extent` | HTTP POST | ODbL 1.0 | Snapshot of 2026-12-14; the map is newer than the 2017–18 drives, so roads built or changed since then can cause mismatches | in use |
| Elevation (node elevation, grade, climb/descent) | **Copernicus DEM GLO-30** (ESA / EU Copernicus) | Graph builder (`--dem-cache`), and grade on real traces | Public COG tiles: `https://copernicus-dem-30m.s3.amazonaws.com/<tile>/<tile>.tif`, tile `Copernicus_DSM_COG_10_{N|S}dd_00_{E|W}ddd_00_DEM`; absent (ocean) tiles answer 403/404. Endpoint checked 2026-12-14 by the network tests | Copernicus DEM licence, attribution required (licence text: verify) | ~30 m global, 1°×1° tiles of ~40 MB; a surface model (includes buildings/canopy) | in use |
| Road network, owner pipeline | OpenStreetMap via OSMnx / Overpass | `scripts/database/ingest_map.py` → PostGIS (owner) | Overpass | ODbL | On demand | in use (owner) |
| Base map and place search | **Mapbox** (tiles, geocoder) | Frontend map and search boxes | Mapbox API, token `VITE_MAPBOX_TOKEN` | Mapbox terms of service | — | in use |
| Time zone per location | **timezonefinder** (data from timezone-boundary-builder) | Local time of VED records (DayNum is local wall-clock time) and local hour-of-week features | Python package, offline | MIT (package); ODbL (boundary data) | Per package release | in use |

## Weather

| Data | Source | Used for | Access | Licence / terms | Resolution / cadence | Status |
|---|---|---|---|---|---|---|
| Current and forecast weather: temperature, relative humidity, precipitation, snowfall, mean-sea-level pressure, wind speed and direction at 10 m, shortwave radiation | **Open-Meteo Forecast API** (`https://api.open-meteo.com/v1/forecast`); the archive API below for hours older than ~85 days | Energy snapshot (`ecoroute_energy.daemon.weather`, Phase 7): traffic weather features, air density (pressure reduced to edge altitude), headwind, solar load, battery temperature | HTTP GET, comma-separated coordinates, 100 per request (300 worked, 1,000 gave HTTP 414 on 2026-12-16); one point per occupied grid cell (0.1°, doubled until ≤ 400 points); the UTC hour containing the snapshot time; failure → standard conditions, flagged | CC BY 4.0 data; free API for non-commercial use. EcoRoute production is non-commercial, so the free plan is used (user's decision, 2026-12-16, D8) | Hourly; forecast range ~92 days back to 16 days ahead | in use |
| Historical weather for recorded drives | **Open-Meteo Historical (archive) API** (`https://archive-api.open-meteo.com/v1/archive`) | Weather on VED traversals: nearest point of a 0.1° grid, hour containing the traversal midpoint (`ecoroute_energy.traces.weather`, cached in `data/weather/`); energy snapshots for hours older than ~85 days (`ecoroute_energy.daemon.weather`) | HTTP | CC BY 4.0 data | Hourly; wind at 10 m | in use |

## Real driving and energy measurements

| Data | Source | Used for | Access | Licence / terms | Notes | Status |
|---|---|---|---|---|---|---|
| GPS traces, vehicle speed and measured fuel/energy for 384 cars (264 gasoline, 93 HEV, 24 PHEV, 3 EV per the static sheets; the README says 383/92), Nov 2017 – Nov 2018, 22.4 M rows | **VED**: Vehicle Energy Dataset (Oh, LeBlanc, Peng, IEEE T-ITS 2020, doi:10.1109/TITS.2020.3035596) | Real speed traces for the generator; Willans calibration and residual-model training (training split); held-out "vs reality" validation; traffic-state labels. Static sheets: vehicle weight (taken as curb weight, + 300 lb for test weight) and displacement map each vehicle to a profile | https://github.com/gsoh/VED (fetched by `scripts/data/fetch_ved.py`, sha256 in `data/ved/MANIFEST.json`) | Apache-2.0 | Irregular sampling (signals every 1–60 s, see paper Table II), resampled to 1 Hz. GPS trip ends randomly trimmed and data geo-fenced by the authors for privacy. Recorded in one region; the region isn't a product scope | in use |
| VED map-matched to OSM, with speed limits, elevation, signals, crossings | **eVED** (Zhang et al., arXiv 2203.08630) | Easier map-matching and cross-checks | Per the paper's release | verify | — | planned, verify |

## Vehicle parameters and reference values

| Data | Source | Used for | Access | Licence / terms | Status |
|---|---|---|---|---|---|
| Road-load coefficients (A, B, C), equivalent test weight, rated power per tested vehicle → class medians of mass, Crr, CdA, rated power | **US EPA Test Car List data** (model years 2025 and 2026 XLSX: `25-testcar-2026-01-21.xlsx`, `26-testcar-2026-11-24.xlsx`, sha256 in `services/ml/ecoroute_energy/data/epa_light_duty.json`) | Light-duty vehicle classes (`ecoroute_energy.tools.epa_testcar`) | https://www.epa.gov/compliance-and-fuel-economy-data/data-cars-used-testing-fuel-economy | US public data; no licence stated on the page | in use |
| Vehicle model parameters (mass, power, efficiency, battery) | **NREL FASTSim vehicle database** | Cross-checking class defaults | GitHub (NREL/fastsim) | verify | planned, verify (not done in Phase 3) |
| Physical constants and standard formulas: ISA troposphere, saturation vapour pressure (Magnus form, Alduchov & Eskridge 1996), moist-air density | Standard references | `ecoroute_energy.atmosphere`, `constants` | — | — | in use |
| CO2 per unit of fuel: 8,887 g CO2/US gal gasoline, 10,180 g/US gal diesel | **US EPA** "Greenhouse Gas Emissions from a Typical Passenger Vehicle" | Gasoline and diesel CO2 per MJ (÷ AFDC LHV) | https://www.epa.gov/greenvehicles/greenhouse-gas-emissions-typical-passenger-vehicle (read 2026-12-14) | US public | in use |
| Lower heating values: gasoline/E10 112,114–116,090 Btu/gal, diesel 128,488 Btu/gal, propane 84,250 Btu/gal, CNG 20,160 Btu/lb | **US DOE AFDC Fuel Properties Comparison** (cites Argonne GREET 2023 Input Fuel Specifications) | Fuel energy ↔ litres/kg; CO2 per MJ | https://afdc.energy.gov/fuels/properties (read 2026-12-14) | US public | in use |
| Fuel density and carbon fraction (for LPG CO2, and the plan's mass × carbon-fraction route) | Argonne GREET fuel specs or IPCC 2006 Guidelines Vol. 2 (Tables 1.2, 3.2.1) | LPG CO2 factor; cross-checks | greet.anl.gov and ipcc-nggip.iges.or.jp refused automated download (HTTP 403) | — | open: needs a manual download |
| Fuel-consumption estimation from OBD signals: fuel = MAF × (1 + STFT/100 + LTFT/100) / AFR, AFR 14.08 for E10; MAF from absolute load when missing; battery power V × I (current > 0 = charging) | **VED paper** (arXiv:1905.02081), Algorithm 1 and Section II | Measured energy on VED traces (`ecoroute_energy.traces.ved`) | arXiv | arXiv licence | in use |
| Test gasoline SG 0.745, carbon weight fraction 0.868, NHV 18,478 Btu/lb; pure ethanol SG 0.7939, carbon mass fraction 0.5214, NHC 11,530 Btu/lb | **40 CFR Part 600** Appendix II (b)(2) and § 600.113-12 (f)(1), via govinfo.gov | E10 density (0.749 kg/L) and heating value (41.3 MJ/kg) to convert measured fuel to energy; the E10 mass-weighted mixing rule is to be verified against the regulation's equation image | https://www.govinfo.gov (CFR 2025, title 40 vol. 32) | US public | in use |
| Electricity CO2 intensity | **One configurable value** (no per-country data, by design) | BEV/PHEV CO2 accounting: `run-once --grid-g-per-kwh` sets `co2_g_per_mj` of grid channels; without it those profiles' impact is energy (MJ) and the engine says so | Config (per snapshot) | — | in use (the value itself is the operator's choice; none is shipped) |

## Assumptions (no source)

| Value | Where | Used for | Status |
|---|---|---|---|
| Global free-flow speed per OSM highway class (km/h), e.g. motorway 110, residential 30 | `services/engine/graph_builder/ecoroute_graph/tags.py` (`DEFAULT_MAXSPEED_KMH`), overridable with `--maxspeed-defaults` | Edges without a parseable `maxspeed` tag; flagged per edge (`edge_maxspeed_source = default`) | assumption: replace with a sourced or data-derived table |
| Powertrain efficiencies, idle fuel, regeneration, HVAC, thermal and road-surface factors; all parameters of van, two-wheeler, motorcycle, bus and truck classes | `services/ml/ecoroute_energy/data/{classes,powertrains,environment}.yaml` (every value tagged `assumption` in `profile.sources`) | Physics generator | assumption: source them. Exception: the Willans `eta_indicated` and `idle_fuel_kw_per_l` of light-duty petrol and HEV profiles are calibrated on VED (Phase 6, `data/calibration_ved.json`, tagged `calibrated:<id>`) |
| Generator-set weather sampling (temperature −25…42 °C, pressure 70–104 kPa, humidity, wind 0–12 m/s, solar) and profile-parameter jitter (mass ±25 %, CdA ±15 %, …) | `ecoroute_energy.energy.dataset.WEATHER_SAMPLING`, `energy.vehicles.JITTER` | Coverage of the surrogate's training set beyond the recorded region and vehicles | assumption: design ranges, not a climate or fleet distribution |
| Compute budget of the decision gate (1 M edges × all profiles per 15-min cycle on 8 cores) | `ecoroute_energy.energy.evaluate.BUDGET` | Phase 6 serving-path gate | provisional: the schedule is infrastructure, to be set with the user |
| Map-matching parameters: GPS σ 10 m, transition β 20 m, heading σ 45°, search radius 40 m (method: Newson & Krumm 2009) | `ecoroute_energy.traces.matching.MatchParams` | VED map matching | assumption: tuning values |
| Coastdown reference air density 1.1671 kg/m³ (SAE J1263/J2263 standard conditions 20 °C, 98.21 kPa) | `ecoroute_energy.tools.epa_testcar.RHO_REF` | EPA C coefficient → CdA | assumption: verify the standard |

## Software with bundled data

| Component | Use | Licence |
|---|---|---|
| RoutingKit (`services/engine/third_party/RoutingKit`) | CCH ordering, customization, queries | BSD 2-Clause |
| doctest 2.4.12 (`services/engine/third_party/doctest`) | C++ unit tests | MIT |
| nlohmann/json 3.12.0 (`services/engine/third_party/nlohmann`) | JSON in the engine: manifests, config, the `--serve` protocol | MIT |
| LightGBM (Python package, no bundled data) | Traffic-state model (Phase 5); energy surrogate and residual (Phase 6): mean and quantile gradient-boosted trees | MIT |

## Removed with the rewrite (2026-12-13)

- Synthetic congestion labels (the old CSV generated by a hand-written formula): deleted; not a real data source.
- A single fixed weather point for one city: replaced by per-location weather on a grid.
