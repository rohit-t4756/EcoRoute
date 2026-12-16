# Rewrite progress (handoff state)

Last updated: 2026-12-16. Branch `rewrite/eco-energy-router` (pushed once to origin on the user's request, 2026-12-16; default rule: commit locally, don't push).
Phases are as in `plan.md`.

| Phase | State | Commit |
|---|---|---|
| 0 Backup | done | tag `archive/pre-rewrite-2026-12-13` |
| 1 Cleanup (global scope, init.sql replaced, init.sql.bak kept) | done | `0c6fd4f` |
| 2 Graph builder (`services/engine/graph_builder`, `ecoroute_graph`) | done | `7415b76` |
| 3 Profiles + physics (`services/ml`, `ecoroute_energy`) | done | `509063e` |
| 4 Real traces (VED → matched edge traversals) | done | `8a5cfb2` |
| 5 Traffic-state model (`ecoroute_energy.traffic`, LightGBM mean + quantiles) | done | `00205cb` |
| 6 Energy models (`ecoroute_energy.energy`: calibration, surrogate, residual, evaluation, gate) | done | see git log |
| 7 Energy daemon `run-once` | **next, not started** | |
| 8–10 | not started | |

## Resume here

Start Phase 7 (`python -m ecoroute_energy run-once --graph <dir> --out <dir>`: weather, traffic, per-profile energy, immutable energy snapshot).

**Phase 6 outcome** (model card `services/ml/model_cards/energy.md`, per-profile file `ecoroute_energy/data/energy_validation.json`):
- **Serving path:** the surrogate for every family (`data/models/energy/surrogate/v1`, version 7d640298191b1845). The direct generator misses the provisional compute budget and is about 15 % low.
- **Residual:** not adopted for any group; it made petrol and HEV worse. Don't apply `data/models/energy/residual/v1`.
- **Calibration** (`ecoroute_energy/data/calibration_ved.json`, applied automatically by `load_profile` to light-duty petrol and HEV):

  | Powertrain | Engine efficiency | Idle term |
  |---|---|---|
  | Petrol | 0.368 | 5.42 kW/L |
  | HEV | 0.465 | 6.91 kW/L |

- **σ_sys per profile** (in `energy_validation.json`):

  | Profile | σ_sys |
  |---|---|
  | Petrol | 0.175 |
  | HEV | 0.114 |
  | PHEV-CD | 0.181 |
  | PHEV-CS | 0.226 |
  | Unvalidated (incl. BEV) | 0.45, an assumption |

- Serving results on held-out vehicles (petrol): bias −5.5 %, chain nMAE 16.5 %, ranking 68 %. Physics on the recorded trace: −0.1 %, 12.3 %, 84 %.

**Phase 7 must carry:**
- **Cold-start table:** calibrate it to the measured trip-start excess in the card (petrol 0.09–0.52 MJ per trip by temperature). The thermal model's warm-up is too slow.
- **Battery energy:** the models give *net terminal* energy. Convert it to cell or grid energy with the battery and charger efficiencies.
- **Per profile in the manifest:** `validation_status` and σ_sys, read from `energy_validation.json`.
- **Spatial uncertainty:** about ±10 % from Phase 5.

**Data rebuild order** (commands in `services/ml/README.md`): reality → calibrate → generator → surrogate / residual → evaluate. That's about 15 min after the Phase 5 data, and everything lands in gitignored `data/energy/` and `data/models/energy/`.

**Where the local data lives** (gitignored `/data/`; recreate with the commands in `services/ml/README.md`)
- `data/ved/` holds the raw dataset, the CSVs, per-vehicle Parquet and the traversals.
- `data/graphs/ved_extent` is the graph snapshot, `graph_version` be713c6c62873299.
- `data/osm/`, `data/weather/` and `data/dem-cache/` hold the road extract, the Open-Meteo cache and the DEM tiles.
- `data/traffic/` and `data/models/traffic/v2` hold the Phase 5 table and model.
- `data/energy/` and `data/models/energy/{surrogate,residual,evaluation}/v1` hold the Phase 6 tables and models.

**Tests:** `.venv/bin/python -m pytest -q` gives 208 passed and 2 failed. The 2 failures are the known `tests/test_build_files.py` Dockerfile tests, which wait for the infrastructure discussion.

## Open items for the user

- The Dockerfile tests and all infrastructure wait for a discussion with the user (their domain; they asked to be consulted).
- The Phase 6 compute budget (1 M edges × all profiles per 15 min on 8 cores) is provisional. The cycle schedule is infrastructure, so the user decides it.
- Optional: the IPCC 2006 Vol. 2 PDFs (Ch. 1 and Ch. 3), saved manually into `data/ipcc/`, would let the LPG CO2 factor be filled in. Automated download was blocked.
- The `ecoroute-frontend-1` and `ecoroute-api-1` containers looked like they were in a restart loop on 2026-12-14. They're the user's stack and weren't touched.
