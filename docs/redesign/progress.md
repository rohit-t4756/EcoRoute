# Rewrite progress (handoff state)

Last updated: 2026-12-16. Branch `rewrite/eco-energy-router` (local only, never pushed).
Phases are as in `plan.md`.

| Phase | State | Commit |
|---|---|---|
| 0 Backup | done | tag `archive/pre-rewrite-2026-12-13` |
| 1 Cleanup (global scope, init.sql replaced, init.sql.bak kept) | done | `0c6fd4f` |
| 2 Graph builder (`services/engine/graph_builder`, `ecoroute_graph`) | done | `7415b76` |
| 3 Profiles + physics (`services/ml`, `ecoroute_energy`) | done | `509063e` |
| 4 Real traces (VED → matched edge traversals) | done | `8a5cfb2` |
| 5 Traffic-state model (`ecoroute_energy.traffic`, LightGBM mean + quantiles) | done | see git log |
| 6 Energy models, evaluation harness, decision gate | **next, not started** | |
| 7–10 | not started | |

## Resume here

Start Phase 6 (energy surrogate, residual, evaluation, decision gate).

**Inputs:**
- Real traversals with measured energy in `data/ved/traversals/` (Phase 4). For rows to train on, use `split == "train"`, run `assert_no_leakage` and filter on `odo_ratio`.
- The traffic model `data/models/traffic/v2` (Phase 5). Load it with `ecoroute_energy.traffic.model.LearnedTraffic.load`; features come from `traffic.features`. The model card is `services/ml/model_cards/traffic.md`.

**Phase 5 results** (holdout, total-time bias of expected travel time):

| Holdout | Learned | Free-flow |
|---|---|---|
| vehicle | +2.6 % | −24 % |
| month | +2.2 % | −22 % |
| space | +9.5 % | −20 % |

The spatial result means about ±10 % systematic uncertainty on unseen roads, and Phase 7/8 should carry it.

**Data rebuild:**

```
python -m ecoroute_energy.traffic dataset ...   # data/traffic/dataset.parquet, ~30 s
python -m ecoroute_energy.traffic train ...     # data/models/traffic/v2, minutes
python -m ecoroute_energy.traffic evaluate ...  # ~5 min
```

The full commands are in `services/ml/README.md`. `data/models/traffic/v1` is the superseded first run (overfitted), kept only for the record in the card.

**Where the local data lives** (gitignored `/data/`; recreate with the commands in `services/ml/README.md`)
- `data/ved/` holds the raw dataset, the CSVs, per-vehicle Parquet and the traversals.
- `data/graphs/ved_extent` is the graph snapshot, `graph_version` be713c6c62873299, with 27,171 nodes and 61,934 edges.
- `data/osm/ved_extent.osm.pbf` is the road extract, fetched from Overpass at the mail.ru instance.
- `data/weather/` is the Open-Meteo cache.
- `data/dem-cache/` holds the Copernicus GLO-30 tiles.
- `data/traffic/dataset.parquet` is the Phase 5 table; `data/models/traffic/v2` is the traffic model.

**Tests:** `.venv/bin/python -m pytest -q` gives 190 passed and 2 failed. The 2 failures are the known `tests/test_build_files.py` Dockerfile tests, which wait for the infrastructure discussion. The frontend tests pass in a throwaway node:24 container.

## Open items for the user

- The Dockerfile tests and all infrastructure wait for a discussion with the user (their domain; they asked to be consulted).
- Optional: the IPCC 2006 Vol. 2 PDFs (Ch. 1 and Ch. 3), saved manually into `data/ipcc/`, would let the LPG CO2 factor be filled in. Automated download was blocked.
- The `ecoroute-frontend-1` and `ecoroute-api-1` containers looked like they were in a restart loop on 2026-12-14. They're the user's stack and weren't touched.
- The untracked `PROJECT_NOTES.md` in the repo root wasn't created in this rewrite work, so it was left uncommitted.
