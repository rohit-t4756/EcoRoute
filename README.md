# EcoRoute

EcoRoute plans road routes anywhere in the world. For each trip it returns a spectrum of routes, from the lowest-emission option to the fastest one, for the chosen vehicle.

> **Status:** the graph builder, the energy models and the C++ routing engine are finished and tested, and run from the command line. The backend that serves them over HTTP is being rebuilt, so the API and the Docker stack don't return routes yet.

## How it works

```text
OpenStreetMap extract + elevation ──► graph builder ──► graph snapshot
                                                             │
weather + traffic and energy models ──► run-once ──► energy snapshot (one per hour)
                                                             │
trip + vehicle ─────────────────────► route engine ──► routes, lowest-emission to fastest
```

Each step writes an immutable, checksummed directory that the next one reads. The design is described in [architecture](services/engine/docs/architecture.md), the file formats and the engine protocol in [data contracts](services/engine/docs/data_contracts.md).

## Repository layout

| Path | What | State |
|---|---|---|
| [`services/engine/`](services/engine/README.md) | C++17 routing engine on RoutingKit | done |
| [`services/engine/graph_builder/`](services/engine/graph_builder/README.md) | Builds the road graph from an OpenStreetMap extract and elevation data | done |
| [`services/ml/`](services/ml/README.md) | Vehicle profiles, physics, traffic and energy models, and the hourly `run-once` | done |
| [`services/frontend/`](services/frontend/README.md) | React + Vite + Mapbox web app | waiting for the new API |
| `app/` | FastAPI backend | being rebuilt |
| `database/`, `scripts/database/` | PostGIS schema and OpenStreetMap import; not used for routing | from the previous version |
| `docker/`, `docker-compose.yml`, `requirements/` | Images and deployment | being rebuilt |
| `scripts/data/` | Download scripts for map and driving data | done |
| `tests/` | Repository checks and the full-pipeline integration test | |

## Getting started

You need Python 3.11 or newer, CMake 3.24 or newer, and a C++17 compiler with OpenMP.

```sh
git clone --recurse-submodules https://github.com/rohit-t4756/EcoRoute.git
cd EcoRoute

python -m venv .venv
.venv/bin/python -m pip install -e "services/engine/graph_builder[test]" -e "services/ml[test]"

cd services/engine
cmake --preset release && cmake --build --preset release
cd ../..
```

If you cloned without submodules, run `git submodule update --init` before building.

To build a graph, compute an energy snapshot and request a route, follow the [end-to-end example](services/engine/docs/cli.md#end-to-end). Map extracts and trained models aren't in the repository; the [energy models README](services/ml/README.md) explains how to rebuild the models.

## Tests

| Command | Covers |
|---|---|
| `.venv/bin/python -m pytest` | Python modules, repository checks, integration test |
| `cd services/engine && ctest --preset release` | C++ engine |
| `cd services/frontend && npm ci && npm test` | Frontend |

- The integration test is skipped if the engine hasn't been built.
- Two tests in `tests/test_build_files.py` fail for now, because `docker/Dockerfile` still refers to modules that were removed.

## Accuracy

Energy estimates are checked against real driving data only for petrol, hybrid and plug-in hybrid cars, SUVs and light trucks. All other vehicles, including electric and diesel, use physics alone and are labelled `physics-only, unvalidated`. The [energy model card](services/ml/model_cards/energy.md) has the results and limits.

## Data and attribution

Road data © OpenStreetMap contributors, under the ODbL. Weather data by [Open-Meteo](https://open-meteo.com/), CC BY 4.0. Elevation from the Copernicus DEM.

## Previous version

The first implementation was replaced in December 2026. Its last state is commit [`2f837be`](https://github.com/rohit-t4756/EcoRoute/tree/2f837be).
