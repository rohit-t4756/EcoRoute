# EcoRoute

EcoRoute plans road routes anywhere in the world. For each trip it returns a spectrum of routes, from the lowest-emission option to the fastest one, for the user's vehicle.

> **Status (branch `rewrite/eco-energy-router`):** the energy-model daemon and the C++ routing engine are being rebuilt from scratch. The plan is in [docs/redesign/plan.md](docs/redesign/plan.md); the reasoning and research are in [docs/redesign/](docs/redesign/). The previous implementation is preserved at tag `archive/pre-rewrite-2026-12-13`. Until the rebuilt modules are connected, the Docker stack and the HTTP API don't route. Infrastructure (services, messaging, deployment) is being designed separately.

## Repository layout

| Path | What | State |
|---|---|---|
| `services/engine/` | C++17 routing engine built on RoutingKit (submodule `third_party/RoutingKit`), plus a graph builder that reads OpenStreetMap extracts | being rebuilt |
| `services/ml/` | Vehicle energy models (physics backbone, ML residual and surrogate) and the energy daemon's compute core | being rebuilt |
| `services/frontend/` | React + Vite + Mapbox web app. The HTTP contract lives only in `src/api/routeApi.js` | unchanged |
| `app/` | FastAPI API gateway (`main.py`, `models.py`) | owner-maintained |
| `database/`, `scripts/database/` | PostGIS schema, OSM ingest | owner-maintained |
| `docker/Dockerfile`, `docker-compose.yml`, `requirements/` | Build and deployment | awaiting the infrastructure redesign |
| `docs/data_sources.md` | Every external data source the project uses | |
| `docs/archive/` | Documents describing earlier implementations | historical |

## Tests

- `pytest`: repository-level tests; module suites are added to `pytest.ini` as they land.
- `ctest`: C++ engine tests, once the engine is rebuilt.
- `npm test`: in `services/frontend`.
