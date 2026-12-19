# Rewrite progress (handoff state)

Last updated: 2026-12-19 (after Phase 10 docs). Branch `rewrite/eco-energy-router` (pushed once to origin on the user's request, 2026-12-16; default rule: commit locally, don't push).
Phases are as in `plan.md`.

| Phase | State | Commit |
|---|---|---|
| 0 Backup | done | tag `archive/pre-rewrite-2026-12-13` |
| 1 Cleanup (global scope, init.sql replaced, init.sql.bak kept) | done | `0c6fd4f` |
| 2 Graph builder (`services/engine/graph_builder`, `ecoroute_graph`) | done | `7415b76` |
| 3 Profiles + physics (`services/ml`, `ecoroute_energy`) | done | `509063e` |
| 4 Real traces (VED → matched edge traversals) | done | `8a5cfb2` |
| 5 Traffic-state model (`ecoroute_energy.traffic`, LightGBM mean + quantiles) | done | `00205cb` |
| 6 Energy models (`ecoroute_energy.energy`: calibration, surrogate, residual, evaluation, gate) | done | `7a09e80` |
| 7 Energy daemon `run-once` (`ecoroute_energy.daemon`, cold-start table) | done | see git log |
| 8 C++ engine (`services/engine`: turn-expanded CCH, spectrum, constraint mode, uncertainty, `ecoroute_route` CLI) | done | `e37d5f7` |
| 9 Integration test (`tests/integration`: offline + `-m network`) | done | see git log |
| 10a Module docs (`services/engine/docs/`, owner actions, PROJECT_NOTES.md, data sources, energy card) | done | see git log |
| 10b Infrastructure discussion with the user | **next** | |

## Resume here

Phase 10's docs are written: `services/engine/docs/{architecture,data_contracts,cli}.md`, `docs/owner-actions/2026-12-19_owner-actions.md` (infrastructure agenda, API impact, open owner items), PROJECT_NOTES.md, data sources and the energy model card. **Next is the infrastructure discussion:** the user asked to be consulted on every infrastructure step. Bring options and trade-offs for the 8 topics (owner actions, section A) and let the user decide and implement. Ask before each task whether to use the PTDR agent workflow; commit through the `commit` skill.

**Phase 9 outcome:**
- **Offline test** (`tests/integration/test_pipeline.py`, 11 tests, ~2 s; skips if the engine binary isn't built):
  - synthetic 7 × 7 street grid (`grid_net.py`: 30–100 km/h classes, a hill on the fast side, one-ways, signals, a turn restriction; anchored in the open sea at negative lat/lon) → `ecoroute_graph build` (CLI) → `run_once` twice (two hours, stubbed weather) → `ecoroute_route --serve`;
  - 4 profiles (petrol, BEV, HEV, LPG) × 5 trips × 3 p, plus the constraint mode at x = 0, 0.05, 0.25, 10;
  - all checked against an independent Python reference router on the same snapshots (`pipeline.py`): totals re-evaluated from the edge list, allowed turns only, order + Pareto, every route optimal for each p that produced it, extremes = brute force on time and on impact, constraint mode, eco labels and ranges against the uncertainty rule, `validation_status` and warnings, cold start (totals only), the validity window, prepare / activate / rollback of a second snapshot;
  - spectra have 2–4 routes and eco labels both ways. Two deliberate mutations of the reference (ignore turn energy; allow driving backwards on a one-way) each fail 3–5 tests.
- **Test doubles, not models:** `run_once` runs in process with `TurnAwareTraffic` (free flow + turn / signal penalties) and `PhysicsSurrogate` (the package's direct physics generator on that traffic), so no trained model is needed. That's why the run-once **CLI** isn't in the chain (its own Phase 7 test covers it). Because the doubles aren't the validated surrogate, every status reads `NOT VALIDATED FOR THIS SURROGATE VERSION …` and the engine warns, which the test asserts. Backlog ENG-4: an end-to-end run with the trained models.
- **Network variant** (`test_pipeline_network.py`, `-m network`): the same checks on the graph builder's seeded-random worldwide boxes, with Copernicus DEM and live Open-Meteo weather. 3/3 locales passed on 2026-12-19 (one box near Tahiti with 300 edges; one sparse box in Kazakhstan with 21 edges). overpass-api.de returned 502 that day; set `ECOROUTE_OVERPASS_URL=https://maps.mail.ru/osm/tools/overpass/api/interpreter`.
- **No engine or module code changed in Phase 9:** the engine agreed with the reference everywhere.

**Phase 8 outcome:**
- **Engine:** `services/engine` (C++17, RoutingKit CCH, vendored doctest + nlohmann/json). It has 22 doctest cases: CCH vs Dijkstra on random graphs, potential and Johnson vs Bellman-Ford, every returned route vs a brute-force optimum for its p, turn restrictions, same-edge targets on one-way roads, Pareto/Jaccard/spectrum, constraint mode, the uncertainty maths, cold start, warnings, prepare/activate/rollback and failure isolation, the LRU budget, config, and the CLI. The suites also run clean under ASan + UBSan (`debug` preset), which caught a negative-coordinate shift bug in the snap grid.
- **Formulation changes (D9):**
  - turn-delta shift: an exact reformulation; deltas belong to the in-edge;
  - Johnson pass after the elevation potential;
  - turn energy floor in `run-once`: raw turn credits produced negative-energy loops. About 70 % of non-straight turn deltas are now 0, which makes MOD-1 more important.
- **`run-once` changes:** writes `edge_temp_c` (selects the cold-start value at the origin) and `turns_clipped_negative_delta` per channel.
- **Measured on the VED graph (offline weather, 3 profiles):**
  - 2.0 s order computation, then cached;
  - prepare 0.13–0.17 s;
  - 27 ms per customized level (7.2 MB);
  - warm route median 1.7 ms; first route per profile about 190 ms;
  - 0 clamped arcs for petrol, HEV and BEV.
- **New backlog items:** ENG-1 (concurrency), ENG-2 (level memory at scale), ENG-3 (correlated edge errors in ranges).

**Energy snapshot facts the engine relies on (from Phase 7):**
- **Check before loading:** `graph.graph_version` and `graph.edge_order_sha256` (= sha256 of `edge_from.bin` ‖ `edge_to.bin`) must match the graph.
- **Edge values assume leaving straight on.** Per-arc metric in the turn-expanded graph = head edge + `turn_*_delta` of the turn taken (graph turn-table order).
- **Energy is in channels**, rows of `edge_energy_mj_*` of shape (channels × edges):
  - CO2 = Σ over the profile's channels of MJ × `co2_g_per_mj`;
  - `co2_g_per_mj` may be null: LPG, and grid electricity without `--grid-g-per-kwh`. The router then has no CO2 for that profile and must say so;
  - grid channels can be negative (regeneration), which the planned potential reweighting handles.
- **Uncertainty:** σ_e = (p90 − p10)/2.563 from the per-edge marginals. Per-profile `sigma_sys` and `validation_status` are in `profiles`. Time has `time.sigma_sys_spatial` = 0.10.
- **Cold start:** the `cold_start` table (MJ fuel per trip by ambient temperature) is trip-level: add it to totals, never to weights.

**Phase 7 outcome:**
- **Speed:** a full cycle on the VED graph (62k edges, 58 profiles = 63 channels, live weather) takes 41 s and writes 85 MB. Extrapolated: about 10 min and 1.4 GB per 1 M edges.
- **Cold start:** the table uses the measured VED trip-start excess (`data/cold_start_ved.json`, isotonic). Other combustion profiles are physics-scaled and unvalidated; BEV is 0.
- **Turn energy deltas are understated:** the models have no "turn into the edge" feature. The user decided (D8) to pin the fix as MOD-1 in `docs/ideas_backlog.md` rather than build it now. It doesn't change the snapshot format, so Phase 8 isn't blocked.

**Data rebuild order** (commands in `services/ml/README.md`): reality → calibrate → generator → surrogate / residual → evaluate → coldstart (Phase 7 table, ~3 s). That's about 15 min after the Phase 5 data, and everything lands in gitignored `data/energy/` and `data/models/energy/`.

**Where the local data lives** (gitignored `/data/`; recreate with the commands in `services/ml/README.md`)
- `data/ved/` holds the raw dataset, the CSVs, per-vehicle Parquet and the traversals.
- `data/graphs/ved_extent` is the graph snapshot, `graph_version` be713c6c62873299.
- `data/osm/`, `data/weather/` and `data/dem-cache/` hold the road extract, the Open-Meteo cache and the DEM tiles.
- `data/traffic/` and `data/models/traffic/v2` hold the Phase 5 table and model.
- `data/energy/` and `data/models/energy/{surrogate,residual,evaluation}/v1` hold the Phase 6 tables and models.

**Tests:** `.venv/bin/python -m pytest -q` gives 234 passed and 2 failed (`-m network` adds the live Open-Meteo test, the graph builder's locale tests and the Phase 9 network variant). The 2 failures are the known `tests/test_build_files.py` Dockerfile tests, which wait for the infrastructure discussion.

## Open items for the user

Ideas, deferred work and verifications (including the LPG CO2 factor, which needs the IPCC PDFs saved into `data/ipcc/`) are in `docs/ideas_backlog.md`. Decisions taken after Phase 7 are D8 in `decisions.md`.

- The Dockerfile tests and all infrastructure wait for a discussion with the user (their domain; they asked to be consulted).
- The Phase 6 compute budget (1 M edges × all profiles per 15 min on 8 cores) is provisional. The cycle schedule is infrastructure, so the user decides it.
- The `ecoroute-frontend-1` and `ecoroute-api-1` containers looked like they were in a restart loop on 2026-12-14. They're the user's stack and weren't touched.
