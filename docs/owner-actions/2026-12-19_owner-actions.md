# Owner actions: 2026-12-19 (branch `rewrite/eco-energy-router`, after Phase 9)

The rewritten modules are done and tested (graph builder, energy models + `run-once`, C++ route engine, integration test). Nothing in your owner files was changed in Phases 2–9. This file lists what needs your permission or your decision, and how the new engine affects the API. It replaces the open items of `2026-12-13_owner-actions.md`, whose section A is resolved.

How the modules fit together: `services/engine/docs/architecture.md`. The formats the service layer will consume: `services/engine/docs/data_contracts.md`.

## A. Infrastructure decisions (yours; you asked to be consulted on every one)

The agenda of the Phase 10 discussion. Nothing here has been implemented.

1. **Snapshot transport:** how energy snapshots (one immutable directory per hour, ~85 MB per 62k edges and 58 profiles) get from `run-once` to the engine processes: shared volume, object store, or a message bus; whether pub/sub is needed to announce a new version.
2. **Scheduling `run-once`:** loop, cron or task queue; how far ahead of the hour; what happens on failure (the engine keeps serving the previous snapshot and warns once it's out of its window). Decided on 2026-12-16 (D8): `run-once` stays a one-shot CLI.
3. **Routing service:** the gRPC contract (may be redesigned, typed proto allowed), the gateway language, a worker pool of `ecoroute_route --serve` processes (one command at a time each), and coordinating `prepare` → `activate` across workers.
4. **API routes:** see B.
5. **PostGIS:** whether it stores graphs or derived features, or only serves the owner ingest path.
6. **Route caching:** the old cache key used `graph_version` + `traffic_version`; the new key would be `graph_version` + `energy_version` + request.
7. **Docker images and compose:** `docker/Dockerfile` targets `api`, `ml`, `routing` and `requirements/{ml,ml-train,routing}.txt` still reference deleted modules (2 known failures in `tests/test_build_files.py`). The engine needs CMake ≥ 3.20, a C++17 compiler and OpenMP; the Python modules install with `pip install -e`.
8. **Observability:** the engine reports cache stats and timings in `health` and in every response (`ms`); `run-once` writes timings into its manifest.

## B. API impact of the new engine (permission needed: these change `app/main.py` / `app/models.py`)

Adding a route is allowed; changing or removing anything needs your permission. Today `POST /api/v1/route` calls a gRPC service that no longer exists, so the API doesn't route until this is settled.

1. **Vehicle → profile id.** `app/main.py` maps `vehicle_type` to `petrol_demo`, `diesel_demo`, `hybrid_demo`, `electric_demo`. Those ids don't exist any more. The engine has 58 explicit profiles named `<class>_<powertrain>` (no aliases): car small / medium / large, SUV, light truck, van, two-wheeler, motorcycle, city bus, rigid and articulated truck, each with its powertrains (petrol, diesel, CNG, LPG, HEV, PHEV-CD / -CS, BEV). Options:
   - keep `VehicleEnum` and map it to medium cars (`petrol` → `car_medium_petrol`, `diesel` → `car_medium_diesel`, `hybrid`/`hev` → `car_medium_hev`, `electric`/`ev` → `car_medium_bev`, `ice` → `car_medium_petrol`): no frontend change;
   - add an optional `profile` field that takes any engine profile id and wins over `vehicle_type`: additive, the frontend can adopt it later;
   - replace `vehicle_type` with `profile`: a breaking change for the frontend.
2. **Preference.** `preference` in [0, 1] already matches the engine's `p` (1 = time only, 0 = impact only), and `optimise_for` maps to it. No change needed.
3. **Time constraint (new).** The engine can return the lowest-impact route at most x slower than the fastest (`max_time_increase`, 0–10 as a fraction). Proposal: an optional `max_time_increase` request field.
4. **Response shape.** The engine returns a spectrum (`routes`, lowest impact → fastest), each route with `tags`, time / impact / per-carrier energy as `{mean, lo, hi}`, an eco label with its saving, geometry, plus the profile's `validation_status`, `warnings`, the snapped points, a cold-start term and the snapshot validity window. The frontend reads `{route: [...]}` today (`services/frontend/src/api/routeApi.js`; the API used to return `{routes: [...]}`). Choose the HTTP shape: pass the engine response through, or a slimmer `{routes: [...]}` with the fields the UI shows. Only `routeApi.js` changes on the frontend side.
5. **Coordinates.** HTTP uses `[lon, lat]`; the engine uses `[lat, lon]`. The adapter in `app/main.py` must swap them (it does so today for the old service).
6. **Validation status in the UI.** Every response carries `profile.validation_status` (validated against real data: light-duty petrol, HEV and PHEV, i.e. cars, SUVs and light trucks; `physics-only, unvalidated`: BEV, diesel, CNG, LPG and the van, two-wheeler, motorcycle, bus and heavy-truck classes) and warnings. Showing them next to emissions values was already on your list (PRD-2).

## C. Still open from before

- `docker-compose.yml` frontend: `build: ./app/frontend` → `./services/frontend`, and pass `VITE_MAPBOX_TOKEN` / `VITE_API_URL`.
- Rotate the Mapbox token; the old one is still in git history.
- `app/main.py` was left as is by your decision (2026-12-14) until the routing service is redesigned (A3).

## D. Configuration choices that are yours

- **Grid CO2 factor** (`run-once --grid-g-per-kwh`): none is shipped, by design (no per-country data). Without it, electric profiles report energy (MJ) instead of CO2 and the engine says so.
- **Engine config** (`data_contracts.md`): the trade-off levels, `max_routes`, the eco-label thresholds (`min_saving_frac` 3 %, z = 1.28), `snap_max_m` 250 m, and the memory budget `metric_cache_mb`, which bounds how many (profile, p) levels stay customized.
- **Compute budget:** the Phase 6 gate assumed 1 M edges × all profiles per 15 minutes on 8 cores (provisional). Measured: `run-once` takes about 41 s per 62k edges × 58 profiles, so about 10 min per 1 M edges.

## E. Branch state

- Phases 1–9 committed locally; the branch was pushed once on your request (2026-12-16). The default stays local-only.
- `.gitignore` is untracked since `7885548` at your request; the file stays on disk, but a clone that pulls this commit loses its copy (swap for `git update-index --skip-worktree` if you prefer).
