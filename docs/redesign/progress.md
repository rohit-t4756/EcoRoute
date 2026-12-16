# Rewrite progress (handoff state)

Last updated: 2026-12-16 (after Phase 7). Branch `rewrite/eco-energy-router` (pushed once to origin on the user's request, 2026-12-16; default rule: commit locally, don't push).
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
| 8 C++ engine | **next, not started** | |
| 9–10 | not started | |

## Resume here

Start Phase 8: the C++ engine in `services/engine`. It reads the graph snapshot (`ecoroute.graph/1`) and the energy snapshot (`ecoroute.energy/1`). The format is in `services/ml/README.md`, section "Energy snapshot"; the manifest's `conventions` block restates it.

**What Phase 8 must know about the energy snapshot:**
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

**Tests:** `.venv/bin/python -m pytest -q` gives 223 passed and 2 failed (`-m network` adds the live Open-Meteo test). The 2 failures are the known `tests/test_build_files.py` Dockerfile tests, which wait for the infrastructure discussion.

## Open items for the user

Ideas, deferred work and verifications (including the LPG CO2 factor, which needs the IPCC PDFs saved into `data/ipcc/`) are in `docs/ideas_backlog.md`. Decisions taken after Phase 7 are D8 in `decisions.md`.

- The Dockerfile tests and all infrastructure wait for a discussion with the user (their domain; they asked to be consulted).
- The Phase 6 compute budget (1 M edges × all profiles per 15 min on 8 cores) is provisional. The cycle schedule is infrastructure, so the user decides it.
- The `ecoroute-frontend-1` and `ecoroute-api-1` containers looked like they were in a restart loop on 2026-12-14. They're the user's stack and weren't touched.
