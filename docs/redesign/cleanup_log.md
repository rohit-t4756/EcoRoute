# Phase 1 cleanup log (2026-12-13, branch `rewrite/eco-energy-router`)

Every tracked file was reviewed one at a time. Skipped: `services/engine/third_party/RoutingKit` (third-party), `services/frontend/package-lock.json` (generated lockfile), binary assets (`favicon.svg`).

## Deleted (old modules)
- `services/ml/**`: the old ML worker, the synthetic training data and the ONNX model (27 files).
- `services/engine/**` except the RoutingKit submodule: the old engine, gateway, client, scripts, docs and fixtures (121 files).
- `tests/test_integrated_pipeline.py`: tested the old engine internals.

## Moved to `docs/archive/2026-12-13/` (historical, describes the old system)
- `docs/project_state/`
- `docs/PROTOTYPE_RUN_GUIDE.md`
- `docs/INTEGRATION_REPORT.md`
- `docs/owner-actions/2026-12-10T002255+0530_owner-actions.md` (its open items are carried into the new owner-actions file)
- `scripts/integration/smoke_http.py`: a smoke test for the old stack with hard-coded coordinates from one city's demo graph.

## Edited
| File | Change |
|---|---|
| `.env.example` | Removed the city-specific default `INGEST_ADDRESS` (now empty: any place worldwide) |
| `.gitignore` | Added `data/` (downloaded datasets) and `build/` |
| `.gitmodules` (+ local `.git/config`) | Fixed the stale submodule name `routing-engine/third_party/RoutingKit` |
| `pytest.ini` | Removed the deleted module test paths |
| `README.md` | Rewritten: rewrite status, layout, no city references |
| `services/frontend/src/config.js` | Initial map view: one city → whole world |
| `services/frontend/src/components/AnalyticsCard.jsx`, `src/App.jsx` | Removed the "Money saved" tile with a hard-coded ₹ symbol (currency and fuel price are country-specific). Replaced it with a country-neutral "Time added" tile (placeholder value, as before) |
| `docs/data_sources.md` | New: every external data source |

## Reviewed, no change needed
`.dockerignore`, `app/__init__.py`, `app/api/core/__init__.py`, `app/models.py`, `docs/EcoRoute_Plan/*`, `services/frontend/*` (other than the files above), `tests/test_frontend_layout.py`, `tests/test_owner_actions.py`.

## Owner decisions applied (2026-12-14)
| File | Change |
|---|---|
| `scripts/database/ingest_map.py` | Approved: removed the fixed boundary relation, the area check and the city default. The script geocodes `INGEST_ADDRESS` and exits if it's unset. It writes the OSM `highway` class (the enum mapping was Rujul's code) |
| `docker-compose.yml` | Approved: `INGEST_ADDRESS` default is now empty |
| `database/init.sql` | Owner asked for a full replacement. The old file is kept as `init.sql.bak` (not mounted). The `road_cat` enum is replaced by `edges.highway varchar(32)` (the OSM class) |
| `.ingest_temp.py` | Deleted (Rujul's wrapper, owner's decision) |
| `services/frontend/src/api/routeApi.test.js` | Missed in the first pass: city coordinates → arbitrary synthetic ones. Not run: Node isn't installed |
| `tests/test_global_scope.py` | New: guards against city/locale ties, and checks that the ingest's columns exist in the schema |

## Still left
| File | Residual | Why it's left |
|---|---|---|
| `app/main.py` | Imports the deleted engine client | Owner's decision: wait for the routing-service redesign |
| `docker/Dockerfile` | `api`, `ml` and `routing` targets copy and run deleted paths (`tests/test_build_files.py`: 2 failures) | Infrastructure: your decision |
| `requirements/{ml,ml-train,routing}.txt`, `requirements.txt` | Dependencies of the deleted modules | Infrastructure: images are settled in the discussion |

## Historical mentions kept deliberately
`docs/archive/**` and `docs/redesign/**` describe the old system, including its single-city coupling. They're records, not functional ties.
