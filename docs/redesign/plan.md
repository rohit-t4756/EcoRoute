# EcoRoute rewrite: physics-backed vehicle energy models + eco-spectrum router

## Context

The current ML daemon predicts one congestion multiplier per edge from **synthetic labels** (a hand-written formula, `services/ml/MODEL_CARD.md`). The C++ `CostModel` (`services/engine/src/cost/cost_model.cpp`) computes CO2 as length × flat L/100 km, plus idle-rate × congestion delay, plus a gravity term. There's no speed, drag, acceleration, temperature or wind physics. The project is also tied to Pune throughout:
- the ML code (`Asia/Kolkata`, `PUNE_LATITUDE`);
- the frontend's initial map view (`services/frontend/src/config.js:6`);
- `.env.example`, `README.md`, docs;
- the owner's `ingest_map.py` (boundary R10351626) and the compose `INGEST_ADDRESS` default.

EcoRoute is meant to work **globally**.

**Goal:** save the current state, then rebuild the **ML daemon and C++ engine modules** from scratch:
1. **Energy model family.** A physics backbone with per-class vehicle parameters. Synthetic data comes from **real speed traces**. An ML **residual** is trained on real data. "Vs generator" and "vs reality" accuracy are reported separately. The ML is called a **surrogate** when no real data backs it.
2. **Router.** Per-edge time and energy (CO2 derived) feed a router that returns a **spectrum** of routes, from lowest-impact to fastest, with uncertainty-aware "eco" labels.
3. **Global and country-agnostic.** No city or country-specific code, data or factors.

**Confirmed decisions:** graph from **OSM directly** plus a global DEM; real data from **VED/eVED**; **keep RoutingKit** (all of our own code rewritten); **local-only backup**.

### Working rules (from your review)

- **Infrastructure belongs to you.** That covers databases, message transport (Redis, RabbitMQ, Kafka…), services (gateway, gRPC server, worker pools), scheduling, deployment (Docker, compose) and observability. You approve it, and you implement it partly or fully. This plan builds **modules only**: libraries plus command-line tools with file-based inputs and outputs. **Every infrastructural or architectural step is a mandatory discussion with you before implementing**, and I'll remind you that you asked for that.
- **Owner files** (`app/main.py`, `app/models.py`, `database/`, `scripts/database/ingest_map.py`, `docker-compose.yml`): if a needed change is blocked by them, I ask permission and you decide. API: adding a route needs no permission; removing or changing anything needs permission.
- **The gRPC contract** (`gateway.proto`) isn't yours, so it can be redesigned. That happens in the infrastructure discussion.
- **No profile aliases** (such as `petrol_demo`→…) if they hide information. The API may stay non-functional while modules are built.
- **Every external data source is recorded in `docs/data_sources.md`.** That covers what it's used for, the URL, licence, resolution and update cadence, even if crude.
- **Tests that download data** use **random locales worldwide**, a seeded spread across continents, never one city.

---

## Phase 0: Save everything (local only)

1. Write `docs/redesign/`:
   - `research_energy_prediction.md`: evidence tables with links (VSP/Jiménez-Palacios 1999, MOVES, COPERT, PHEM, CMEM, IVE, RouteE, DEP, Ericsson 2006, Ahn & Rakha 2008, Boriboonsomsin 2009/2012, VED/eVED) and the scrutiny notes;
   - `assessment_old_architecture.md`;
   - `plan.md`: this plan;
   - `decisions.md`: ADR-style, with the decisions and working rules above.
2. Create the archive branch and tag `archive/pre-rewrite-2026-12-13` from `main`. It commits the untracked `docs/EcoRoute_Plan/`, `docs/project_state/` and `docs/redesign/`. PROJECT_NOTES.md stays untracked.
3. Back up to `~/Projects/EcoRoute-backups/2026-12-13/`:
   - `git bundle create ecoroute-all.bundle --all`, then `git bundle verify`;
   - a tarball of the untracked files (PROJECT_NOTES.md, `.ingest_temp.py`, the docs folders);
   - `SUBMODULES.txt` with RoutingKit `54d49bb`;
   - `MANIFEST.txt` with sha256 checksums.
4. Save memory notes:
   - feedback: infrastructure is the user's; discuss every infrastructure step first, and remind them they asked;
   - project: global scope with no city ties; the data-sources doc requirement.

## Phase 1: New branch, delete, file-by-file cleanup

1. `git switch -c rewrite/eco-energy-router main` and bring the `docs/redesign/` commit over.
2. `git rm -r services/ml`, and everything in `services/engine` **except** the `third_party/RoutingKit` submodule. Also remove `tests/test_integrated_pipeline.py`, which tests the old engine.
3. **Review every tracked file one at a time** (skipping `node_modules`, `build/`, `third_party/`, `.git`, binary assets). For each: remove old-module references and **every city or locale tie** (Pune, Shivaji Nagar, IST/Asia/Kolkata, hard-coded coordinates), or move historical docs to `docs/archive/2026-12-13/` (`project_state/`, `PROTOTYPE_RUN_GUIDE.md`, `INTEGRATION_REPORT.md`, the old owner-actions file). Then confirm with a grep sweep as a second check. Known hits:
   - `services/frontend/src/config.js` initial view (→ a neutral world view, or the browser's geolocation);
   - `README.md`, `.env.example` (`INGEST_ADDRESS`), `.gitmodules` (stale `routing-engine/` section name), `pytest.ini`.
4. **Permission prompts (owner files):**
   - `ingest_map.py`: remove the Pune boundary relation and area check and the default address;
   - `docker-compose.yml`: the `INGEST_ADDRESS` default;
   - `.env.example`, if it's yours.

   Also ask about `.ingest_temp.py` (Rujul's wrapper): keep, move or delete.
5. **Infrastructure files are left as they are, and I report what breaks**: `docker/Dockerfile` (it copies deleted paths), `requirements/*.txt`, and `tests/test_build_files.py` / `tests/test_owner_actions.py`. Each new module declares its own dependencies in its `pyproject.toml`; the infrastructure discussion settles the images.
6. Create `docs/data_sources.md`; every later phase adds to it.
7. Commit locally: "chore: remove old ML daemon and engine; drop locale ties".

## Phase 2: Graph builder module (`services/engine/graph_builder/ecoroute_graph`, Python)

- **CLI:** `python -m ecoroute_graph build --osm <file.pbf|.osm> --dem-cache <dir> --out <dir>`. Input is any OSM extract (read with `pyosmium`). Elevation comes from Copernicus GLO-30 COG tiles (read with `rasterio`; check the public endpoint during implementation). Output is an **immutable snapshot directory**. Where it lives and how it's published is infrastructure, so it's yours.
- **Format:** `metadata.json` (schema, version, source sha256 and OSM timestamp, DEM source, counts, per-file sha256) plus little-endian raw column files, readable with numpy and plain C++ `fread`.
- **Node features:** lat, lon, elevation, control (signals, stop, give_way, crossing, mini-roundabout).
- **Directed edge features:** way id, length, highway class, maxspeed and its source (tagged, or a **global per-class default table**, configurable), lanes, oneway, surface, climb up_m and down_m, mean grade, grade variance, curvature (min radius, curvature-change rate), start and end bearing, geometry.
- **Turn table:** (in_edge, out_edge, angle, turn class, allowed), from OSM `restriction` relations.
- **Grade:** sampled every 10–20 m along the geometry and smoothed.
- **Tests:**
  - an offline generated `.osm` XML fixture (tags, turns, restrictions, signals, known curve radius) and a synthetic DEM GeoTIFF;
  - checksums;
  - **network tests** (marked): N seeded-random small bounding boxes worldwide via the Overpass API (retried until a box has a road network), with DEM tiles for each. They assert the graph is non-empty, strongly connected, elevation coverage is complete, and grade and curvature are plausible.

## Phase 3: Vehicle profiles + physics generator (`services/ml/ecoroute_energy`)

**Profiles** are YAML: a class template × powertrain, with user overrides.
- **Classes:** two-wheeler, motorcycle, car small/medium/large, SUV, van/LCV, city bus, rigid truck, articulated truck.
- **Powertrains:** petrol SI, diesel CI, CNG SI, LPG SI, HEV (charge-sustaining), PHEV (separate CD and CS profiles), BEV.
- **Parameters:** mass and payload, CdA, Crr0, rotating-mass factor, drivetrain efficiency, rated power, displacement, Willans indicated efficiency and friction, idle fuel, start-stop, model year (mapped to a technology tier), transmission, battery kWh, motor/inverter efficiency, regen efficiency and limit, HVAC capacity, heat pump, base auxiliary load.
- **Sources:** each default has a source in `docs/data_sources.md` (EPA road-load target coefficients for Crr/CdA class medians; FASTSim vehicle DB as a cross-check) or is flagged as an assumption.
- **Profile IDs** are explicit (for example `car_medium_petrol`), with no aliases.

**Fuels:** density, lower heating value and carbon fraction, giving CO2 = fuel mass × C-fraction × 44.01/12.011. Electricity uses **one configurable grid factor**, with no per-country values. Outputs label the accounting boundary.

**Physics** is vectorised at 1 Hz. The core equations are F = m_eff·a + m·g·(Crr·cosθ + sinθ) + ½·ρ·CdA·v_air²·sgn(v_air) and P_wheel = F·v.
- **Geographical:** grade; altitude → pressure → air density; surface → Crr; curvature → speed cap √(a_lat·R).
- **Meteorological:**
  - ρ = p/(R_d·T_v);
  - the headwind component along the edge bearing;
  - wet and snow Crr factors;
  - temperature → tyres, HVAC, cold start, battery;
  - solar radiation → cooling load.
- **Thermodynamic:**
  - Willans-line ICE (fuel power = P_eng/η_i + friction), with fuel cut on deceleration and idle or start-stop;
  - a coolant warm-up ODE giving a per-trip cold-start excess table (profile × ambient temperature);
  - cabin HVAC heat balance (UA·ΔT + solar + ventilation, ÷ COP, heat-pump aware); ICE heating uses waste heat once warm;
  - BEV battery efficiency as a function of temperature.
- **Powertrains:**
  - ICE variants differ by fuel properties and efficiency;
  - HEV: electric launch, regen capture and reuse, SOC-neutral equivalent fuel;
  - BEV: drive and regen efficiency, power and speed limits, auxiliary loads.
- **Trace synthesiser:** builds a 1 Hz profile from traffic descriptors. It's used only by the "direct generator" serving path, never for training.
- **Tests:** closed-form and property checks:
  - flat-road force equals rolling + aero;
  - uphill energy ≥ m·g·Δh/η;
  - fuel rises monotonically with grade;
  - ICE fuel per km is U-shaped in speed;
  - BEV regen never gives a net round-trip gain;
  - HEV ≤ ICE in stop-go;
  - cold-start excess falls as temperature rises;
  - air density falls with altitude and heat;
  - headwind sign;
  - CO2 per litre matches chemistry.

## Phase 4: Real traces (`ecoroute_energy/traces/`)

- `scripts/data/fetch_ved.py` puts VED (and eVED if its licence allows) under the gitignored `data/`, with checksums. Build the graph over the VED trace extent with Phase 2. That area is dictated by where the dataset was recorded, not by any product scope.
- **Map-matching:** nearest edge with heading and continuity, giving **edge traversals**, each with its 1 Hz speed slice, DEM grade, measured energy and weather.
  - **Measured energy:** gasoline from Fuel Rate or from MAF (flagged as derived); BEV/PHEV from ∫V·I dt.
  - **Weather:** hourly from the Open-Meteo archive.
- **Fixed holdout manifest, created first:** held-out vehicles (~20%, stratified by powertrain), held-out months and held-out spatial blocks. A leakage test keeps holdout traces out of all training and generation.
- **Tests:** the matcher on a synthetic trace; traversal splitting conserves distance and time; the leakage guard.

## Phase 5: Traffic-state model (vehicle-independent, real labels)

- **Targets:** LightGBM quantile models (p10/p50/p90) for speed ratio to free-flow, stops, idle seconds, positive kinetic energy per metre, and speed spread. The labels are real VED traversals.
- **Features:** road class, lanes, maxspeed, length, curvature, grade, end-node control, junction degree, local hour-of-week (timezone per location via `timezonefinder`), precipitation, snow, temperature, wind.
- **Baselines:** free-flow; per-class average.
- **Documented limitation:** the labels come from one recorded region, so transfer to other places is unvalidated. A `TrafficProvider` interface is left open for live feeds.

## Phase 6: Energy models, evaluation harness, decision gate

- **Generator set:** every non-holdout real traversal × every profile × sampled weather → physics energy. Real traces only; no idealized cycles.
- **Surrogate (per powertrain family):** LightGBM quantiles on serving-time features, trained only on generator output and labelled "surrogate".
- **Residual (gasoline ICE, HEV, PHEV, BEV, where VED measures):** the target is real/physics − 1, with group splits by vehicle. Only features available at serving time are used.
- **Evaluation:** reports always separate "**vs generator**" and "**vs reality**".
  - **Metrics:** distance-weighted relative error per trip and per traversal, bias, pairwise ranking accuracy and regret, interval coverage, and σ_sys per powertrain.
  - **Baselines:** distance-only, average-speed, physics-only, physics + residual, surrogate.
- **Gate (recorded in the model card):**
  - Use the surrogate **only if** the direct generator misses the per-cycle compute budget and the surrogate is no worse vs reality. Otherwise use the generator.
  - Use the residual only if its bootstrap CI for improvement vs reality excludes 0.
  - Classes without real data (diesel, CNG/LPG, two-wheelers, heavy vehicles) are marked `physics-only, unvalidated`.
- **Not produced (no evidence it's achievable):** engine stress, transmission wear, engine temperature. The only proxy is expected stop count, display-only.

## Phase 7: Energy daemon compute core (module only)

- `python -m ecoroute_energy run-once --graph <dir> --out <dir> [--at <time>]`:
  1. reads the graph snapshot;
  2. fetches weather for a coarse grid over the graph bbox (Open-Meteo; check batching during implementation);
  3. predicts traffic descriptors;
  4. computes time_s (mean, p90) and per-profile energy (mean, p10, p90), the turn-class energy deltas and the cold-start table;
  5. writes an **immutable energy snapshot directory**: `manifest.json` with graph version, edge-order sha256, profiles (unit, CO2 factor, boundary, validation_status, σ_sys), array checksums, validity window, model versions and serving path, weather timestamp and fallback flag; plus float32 arrays.
- **Not built here (yours, discussed first):** the repeating schedule (loop, cron, Celery), Redis or broker publication, the metrics endpoint, container settings. The old Redis contract and compose environment variables aren't carried over automatically.
- **Tests:** a one-cycle run on the fixture graph with stubbed weather; snapshot contents and checksums; weather-failure fallback is flagged.

## Phase 8: C++ engine module from scratch (`services/engine`, C++17, RoutingKit, vendored doctest)

- **Library modules:**
  - `graph/` loader;
  - `turns/` **turn-expanded graph** (restrictions enforced; junction effects modelled);
  - `snapshot/` energy loader;
  - `metric/`;
  - `objective/`;
  - `search/` (CCH plus a Dijkstra reference);
  - `route/` (evaluation, spectrum, uncertainty).
- **Per-arc metrics:** the head edge's traversal plus the turn delta. Junction stops live only in the traversal, so they aren't counted twice. CO2 = energy × the profile factor. Fuel and CO2 never both appear in a weight.
- **Weights:**
  - w = t + λ·CO2, with λ(p) = ((1−p)/p)·T_ref/C_ref, where T_ref and C_ref are per-profile network medians per km, logged;
  - **elevation-potential reweighting** keeps regen-negative arcs non-negative without changing the optimal path (anything still negative is clamped and counted);
  - overflow-checked integer scaling.
- **CCH:** the order is cached per graph version. Pre-customized levels p ∈ {1, .9, .75, .5, .25, .1, 0} per profile, with an LRU cache for others.
- **Spectrum:**
  1. run all levels and sum exact metrics;
  2. dedupe identical paths;
  3. Pareto filter on (time, CO2);
  4. Jaccard dedupe;
  5. order from lowest-CO2 to fastest;
  6. return up to `max_routes` (default 5), always including both extremes and the selected-p route.
- **Constraint mode:** `max_time_increase` = x. Pick the min-CO2 route with t ≤ (1+x)·t_fastest, refining by bisection on p (at most 3 extra customizations).
- **Uncertainty:**
  - σ_e = (p90−p10)/2.563;
  - savings vs fastest: σ_Δ² = Σ_{A△F} σ_e² + (|Δ|·σ_sys)², so shared edges cancel;
  - the **eco label** appears only if the lower bound of the savings interval beats a configured minimum;
  - ranges are reported for time, energy and CO2.
- **Trip-level terms:** cold start is added to totals and flagged as not affecting ranking. HEVs use charge-sustaining averages; PHEVs use CD/CS profiles.
- **Snapping:** to the nearest edge geometry within a configurable distance, costing the partial edge.
- **CLI (the module boundary):** `ecoroute_route` for one-shot queries, and `--serve` JSON lines (`health`, `route`, `prepare <dir>`, `activate <version>`, `quit`) with two-phase swap and rollback. These are the module's own controls. How a service drives them is yours.
- **Tests:**
  - CCH vs Dijkstra on random graphs and random p;
  - turn restrictions;
  - potential reweighting vs Bellman-Ford;
  - Pareto and Jaccard filters;
  - constraint mode;
  - the uncertainty maths;
  - prepare/activate/rollback;
  - snapping.

## Phase 9: Interface the two modules (files only, no infrastructure)

- **Integration test (pytest, offline):** fixture `.osm` → `ecoroute_graph build` → `ecoroute_energy run-once` (stubbed weather) → `ecoroute_route --serve`: `prepare`, `activate`, `route` for several profiles and p values. It asserts:
  - the spectrum is ordered and Pareto-optimal;
  - the extremes match brute-force Dijkstra on time and on CO2;
  - the constraint mode;
  - eco labels respect the uncertainty bound;
  - `validation_status` is present.
- **Network-marked variant:** the same pipeline on seeded-random worldwide locales (Phase 2 bounding boxes) with live weather.

## Phase 10: Docs, then the infrastructure discussion checkpoint, then stop

- Write the module docs: `services/engine/docs/{architecture,data_contracts,cli}.md`, `services/ml/README.md`, model cards, and the completed `docs/data_sources.md`. Update PROJECT_NOTES.md (untracked) to the new architecture. Write a new owner-actions file covering the permissions still pending and the API impact (new profile IDs, spectrum, `max_time_increase`).
- **Infrastructure discussion (mandatory; *you asked me to check with you every time*):** I bring options and trade-offs, and you decide and implement as much as you want:
  1. how snapshots move from daemon to engine (shared volume / object store / Redis / RabbitMQ / Kafka) and whether pub/sub is needed;
  2. daemon scheduling (loop / cron / Celery);
  3. the routing service: gRPC redesign (typed proto now allowed), gateway language, worker pool, two-phase coordination;
  4. API route additions;
  5. the role of PostGIS (store graphs? derived features?);
  6. route caching;
  7. Docker images and compose;
  8. observability (Prometheus).
- Commit after each phase, locally only. **Then ask you what to do next.**

---

## Verification

- **Each phase gates the next:** `pytest` for that module's tests.
- **C++:** `cmake --preset release && cmake --build --preset release && ctest --preset release`.
- **Evaluation:** `python -m ecoroute_energy.evaluation run` writes the "vs generator" and "vs reality" reports and the gate outcomes into the model cards.
- **Phase 9:** the integration test passes offline; the network variant passes on random worldwide locales.
- **Cleanup:** the file-by-file review log is in `docs/redesign/cleanup_log.md`, and the grep sweep for city ties and old-module names comes back empty outside `docs/archive/`.
- **Owner files:** `git diff main -- app database scripts/database docker-compose.yml` is empty, except for edits you approved.

## Known limits

- Real validation covers light-duty petrol, HEV, PHEV and BEV only (VED). The other classes are physics-only and flagged.
- Traffic patterns are learned from one recorded region; transfer elsewhere is unvalidated.
- Driver behaviour is covered only by σ_sys.
- This is a multi-session effort. Each phase ends green and committed.

---

## Answers to your questions

**1. Should the backend move to Java + Spring Boot for better compatibility with C++?**
No. It brings no compatibility gain.
- **Over a process boundary** (gRPC or JSON lines), the language on either side doesn't matter. gRPC is first-class in Java and Python alike, so any contract carries over unchanged.
- **Calling C++ in-process** from Java needs JNI/JNA or the Panama FFM API. That's no easier than Python's pybind11, and Python is the simpler route if we ever want in-process calls.
- **Operational load:** the JVM has a higher memory baseline and slower startup. Spring Boot pays off for large teams and enterprise integrations. Here the heavy compute is in C++ and the ML is Python-native (numpy, LightGBM), so a Java API only adds a third language.
- **The only good reason to switch is learning Spring Boot.** That's legitimate, and the infrastructure discussion can treat the API as replaceable behind the gRPC contract.

**2. How much of what you delegated is really infrastructure?**
In the *previous* version of this plan, about **25–30% of the work and most of the operational decisions** were infrastructure:
- **Fully infrastructure:**
  - the gRPC gateway, worker pool and snapshot consumer (old Phase 9);
  - the Docker rebuild and compose smoke test (old Phase 10);
  - the Redis v2 key layout, pub/sub and polling;
  - the daemon's repeating loop, Prometheus endpoint and environment variables (part of old Phase 7);
  - the `/data` volume layout and `active_graph.json`;
  - editing `docker/Dockerfile` and `requirements/*.txt` (old Phase 1).
- **Pure modules:** graph features, physics, profiles, traces, traffic model, energy models and evaluation, the C++ routing algorithms, and the module CLIs.

This revised plan **removes all of that infrastructure**. It ends at file-based module boundaries, and every infrastructure item is now on the checkpoint agenda for you.

**Earlier infrastructure work you may want to review**, since agents built it in past sessions:
- `docker/Dockerfile` (multi-stage targets);
- `requirements/*.txt`;
- the old gateway, the Redis contract and the `ecoroute_engine_client` transport (being deleted now, but useful as reference designs from the archive tag).
