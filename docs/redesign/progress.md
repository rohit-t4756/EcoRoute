# Rewrite progress (handoff state)

Last updated: 2026-12-15. Branch `rewrite/eco-energy-router` (local only, never pushed).
Phases are as in `plan.md`.

| Phase | State | Commit |
|---|---|---|
| 0 Backup | done | tag `archive/pre-rewrite-2026-12-13` |
| 1 Cleanup (global scope, init.sql replaced, init.sql.bak kept) | done | `0c6fd4f` |
| 2 Graph builder (`services/engine/graph_builder`, `ecoroute_graph`) | done | `7415b76` |
| 3 Profiles + physics (`services/ml`, `ecoroute_energy`) | done | `509063e` |
| 4 Real traces (VED → matched edge traversals) | done | `8a5cfb2` |
| 5 Traffic-state model (LightGBM quantiles) | **next, not started** (user said wait) | |
| 6–10 | not started | |

## Resume here

Start Phase 5. Its input is `data/ved/traversals/veh*.parquet`: 3.06 M rows, and `SUMMARY.json` beside them.

**Which rows to train on**
- Train only on `split == "train"`, and call `ecoroute_energy.traces.holdout.assert_no_leakage` on the training frame.
- Filter likely mismatches with `odo_ratio` in [0.8, 1.25]: 97 % of edges over 50 m pass, while short edges are noisier.
- Speed per traversal is `match_length_m / duration_s`. `speed_1hz` is empty for edges crossed in under 1 s.

**Columns**
- Edge and time: edge, entry/exit UTC, duration and lengths.
- Measured energy: `fuel_mj` and `battery_kwh`, NaN unless the signal covers the whole traversal; `fuel_source` records which signal was used.
- Vehicle and calendar: powertrain, month and `local_hour_of_week`.
- Location: the edge midpoint.
- Weather: the `wx_*` columns.

**Where the local data lives** (gitignored `/data/`; recreate with the commands in `services/ml/README.md`)
- `data/ved/` holds the raw dataset, the CSVs, per-vehicle Parquet and the traversals.
- `data/graphs/ved_extent` is the graph snapshot, `graph_version` be713c6c62873299, with 27,171 nodes and 61,934 edges.
- `data/osm/ved_extent.osm.pbf` is the road extract, fetched from Overpass at the mail.ru instance.
- `data/weather/` is the Open-Meteo cache.
- `data/dem-cache/` holds the Copernicus GLO-30 tiles.

**Tests:** `.venv/bin/python -m pytest -q` gives 180 passed and 2 failed. The 2 failures are the known `tests/test_build_files.py` Dockerfile tests, which wait for the infrastructure discussion. The frontend tests pass in a throwaway node:24 container.

## Open items for the user

- The Dockerfile tests and all infrastructure wait for a discussion with the user (their domain; they asked to be consulted).
- Optional: the IPCC 2006 Vol. 2 PDFs (Ch. 1 and Ch. 3), saved manually into `data/ipcc/`, would let the LPG CO2 factor be filled in. Automated download was blocked.
- The `ecoroute-frontend-1` and `ecoroute-api-1` containers looked like they were in a restart loop on 2026-12-14. They're the user's stack and weren't touched.
- The untracked `PROJECT_NOTES.md` in the repo root wasn't created in this rewrite work, so it was left uncommitted.
