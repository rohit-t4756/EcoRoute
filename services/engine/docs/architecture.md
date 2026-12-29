# Architecture: graph builder → energy snapshot → route engine

EcoRoute plans road routes anywhere in the world. For a trip and a vehicle profile it returns a **spectrum** of routes, from the lowest-impact one (CO2, or energy where a carrier has no CO2 factor) to the fastest one, each with uncertainty ranges and an eco label. Nothing in the modules depends on a city or country.

This document covers the three rewritten modules and the files between them. How they run as services (transport, scheduling, gateway, storage, containers, monitoring) is **infrastructure**. That's the project owner's domain and isn't decided here; see [Outside the modules](#outside-the-modules).

## Data flow

```
 OSM extract (.osm/.pbf) ─┐
 DEM (Copernicus GLO-30) ─┴─► ecoroute_graph build ──► graph snapshot  (ecoroute.graph/1)
                                                          │   immutable directory, graph_version
                                                          ▼
 time ─────────────┐                          ecoroute_energy run-once ──► energy snapshot (ecoroute.energy/1)
 weather (Open-Meteo / file / stub) ──────────►   traffic model                immutable directory, energy_version,
 trained models (traffic, energy surrogate) ──►   energy surrogate             valid for one hour
 profiles + validation table + cold-start cal ►   cold-start table                │
                                                                                  ▼
                       graph snapshot + energy snapshot ──► ecoroute_route (--serve: prepare → activate → route)
                                                                 │
                                         trip, profile, p, max_time_increase ──► route spectrum (JSON)
```

| Module | Language | Package / binary | Input | Output |
|---|---|---|---|---|
| Graph builder | Python | `ecoroute_graph` (`services/engine/graph_builder`) | OSM extract, DEM tiles | graph snapshot directory |
| Energy models and daemon core | Python | `ecoroute_energy` (`services/ml`) | graph snapshot, time, weather, trained models | energy snapshot directory |
| Route engine | C++17 on RoutingKit | `ecoroute_route` (`services/engine`) | graph + energy snapshots, JSON requests | JSON responses |

**Rebuild rates differ.** A graph snapshot changes when the map changes (rarely). An energy snapshot is valid for one hour of inputs (local hour of week, weather hour), so a new one is needed every cycle. The engine loads a new energy snapshot beside the active one and switches atomically. Datasets that share a graph version share the graph, the turn graph, the CCH and the snap index.

## Contracts between the modules

All hand-offs are **immutable, checksummed directories**: a JSON metadata/manifest file plus headerless little-endian column files (`.bin`). The formats are in [data_contracts.md](data_contracts.md).

- **Identity:** `graph_version` and `energy_version` are content hashes. Same inputs, same version.
- **Binding:** an energy snapshot names its graph (`graph_version`, edge-order and turn-order sha256). The engine refuses a pair that doesn't match.
- **Atomic writes:** both writers build into a temporary sibling directory and rename it into place. An output directory that exists and isn't empty is an error.
- **Semantics the engine relies on:** edge values assume the vehicle leaves the edge straight on; a route's total is its edges plus the deltas of the turns it takes. Energy comes in (profile, carrier) channels; CO2 is computed per channel, never mixed into a weight with time. Per-edge p10/p90 are marginals. Cold start is a per-trip term, never a weight.

## Engine internals

```
src/common     memory-mapped columns (dtype, size, sha256 checks), JSON
src/graph      graph snapshot loader, consistency checks, order checksums
src/snapshot   energy snapshot loader, check against the graph
src/turns      turn-expanded graph: nodes = road edges, arcs = allowed turns
src/metric     per-profile metric: time, impact, σ per edge, turn deltas, reference scales
src/objective  integer weights for a trade-off p (turn-delta shift, elevation potential, Johnson pass, scaling)
src/search     CCH index (order cached per graph version), customization, multi-source/target queries
src/route      snapping, exact path evaluation, uncertainty, Pareto / Jaccard / spectrum
src/engine     config; datasets (shared graph bundle, LRU of customized levels); prepare/activate/rollback/route
apps/          ecoroute_route CLI (one-shot and --serve)
```

**Life of a dataset.**
1. `prepare(graph, energy)`: load and verify the energy snapshot, reuse or load the graph bundle (graph, turn graph, CCH with a cached nested-dissection order, snap index), build per-profile metrics lazily, optionally pre-customize profiles. A failure never touches the active dataset.
2. `activate(version)`: the prepared dataset becomes active; the old active one becomes `previous`.
3. `rollback`: swaps active and previous.
4. At most `max_prepared` datasets wait in the prepared list.

**Life of a request.**
1. Snap both points to the nearest edge geometry (both the edge and its reverse twin are candidates; partial edges are costed by fraction).
2. For each configured level p (and the requested p): get or build the customized CCH for (profile, p), query multi-source/multi-target, re-evaluate the path exactly in floating point.
3. Deduplicate, Pareto-filter on (time, impact), drop near-duplicates by length-weighted Jaccard, keep at most `max_routes`. The fastest, lowest-impact, selected and constraint routes are always kept.
4. Optional constraint mode: bisect p for the lowest-impact route within `(1 + max_time_increase)` × the fastest time.
5. Ranges, savings vs the fastest route, eco labels, cold start, warnings.

The method (objective, the exact weight reformulations, uncertainty maths) is in the [engine README](../README.md#method).

**Concurrency.** One process handles one command at a time, in order. Customization uses OpenMP threads. Parallel request handling means several processes; that choice belongs to the service layer (ENG-1, INF-9 in `docs/ideas_backlog.md`).

**Memory.** A customized level costs about 7.2 MB per 62k-edge graph (VED). 7 levels × 58 profiles would be about 2.9 GB there, so levels sit in an LRU bounded by `metric_cache_mb`; pre-customizing everything doesn't scale to large graphs (ENG-2).

## Validation status travels with the data

The energy snapshot carries each profile's `validation_status` and σ_sys from the Phase 6 gate (`energy_validation.json`). If the surrogate in use isn't the one that was validated, every status says so. The engine copies the status into every response and adds warnings for: unvalidated profiles, a validation/surrogate mismatch, a weather fallback, a snapshot outside its validity window, impact in MJ instead of CO2, and clamped negative weights. Classes without real validation are labelled `physics-only, unvalidated`.

## Verification

| Level | Where | What it shows |
|---|---|---|
| Module unit tests | `services/engine/graph_builder/tests`, `services/ml/tests`, `services/engine/tests` (doctest; also under ASan + UBSan) | each module against its own contract; engine queries vs Dijkstra / Bellman-Ford on random graphs |
| Integration | `tests/integration/test_pipeline.py` (offline) | the three modules in a chain on a synthetic grid, checked against an independent Python reference router: totals, allowed turns, ordered Pareto spectrum, per-p optimality, extremes = brute force, constraint mode, eco labels and ranges, validation status, cold start, prepare/activate/rollback |
| Integration, network | `tests/integration/test_pipeline_network.py` (`-m network`) | the same checks on real OSM boxes at seeded-random worldwide locales, with Copernicus elevation and live weather |
| Model evaluation | `python -m ecoroute_energy.energy evaluate`, model cards in `services/ml/model_cards/` | "vs generator" and "vs reality" reported separately; the serving-path gate |

The integration tests use test doubles for the traffic model and the energy surrogate (free flow with turn penalties; the package's direct physics generator), so they test contracts and routing, not model accuracy. A run with the trained models is ENG-4.

## Outside the modules

The modules stop at files and a JSON-lines process. These questions are open for the infrastructure discussion with the owner (plan Phase 10; owner actions in `docs/owner-actions/`):

1. how energy snapshots move from the daemon to the engine (shared volume, object store, message bus), and whether pub/sub is needed;
2. scheduling `run-once` (loop, cron, task queue);
3. the routing service: gRPC contract (may be redesigned), gateway, worker pool, coordinating prepare/activate across workers;
4. API routes (new profile ids, the spectrum, `max_time_increase`);
5. the role of PostGIS;
6. route caching;
7. Docker images and compose;
8. observability.

## Known limits

- **Turn energy is understated** (the models know only the turn out of an edge); turn deltas are clipped at 0 since Phase 8, so most turns carry no energy cost. Fix pinned as MOD-1.
- **Real validation** covers light-duty petrol, HEV and PHEV (VED, one region); other classes are physics-only.
- **Traffic** is learned from one recorded region; transfer elsewhere is unvalidated (σ_sys spatial 0.10).
- **Route ranges** treat edge errors as independent plus one systematic σ per profile (ENG-3).
