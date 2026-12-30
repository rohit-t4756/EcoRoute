# EcoRoute engine (`services/engine`)

C++17 route engine on [RoutingKit](third_party/RoutingKit)'s customizable contraction hierarchies (CCH). It reads a graph snapshot (`ecoroute.graph/1`, from `graph_builder/`) and an energy snapshot (`ecoroute.energy/1`, from `services/ml` `run-once`). For a trip and a vehicle profile it returns a spectrum of routes, from the lowest-impact one to the fastest, with uncertainty ranges and an eco label. It doesn't depend on any location.

Docs: [architecture](docs/architecture.md) (the three modules and how they hand over), [data contracts](docs/data_contracts.md) (snapshot formats, config, the `--serve` protocol and response schema), [CLI reference](docs/cli.md).

This is a module: a library plus a CLI with file inputs. How a service runs it (process pool, transport, scheduling of prepare/activate) is infrastructure and is decided with the project owner (plan Phase 10).

## Build and test

```sh
cd services/engine
cmake --preset release && cmake --build --preset release && ctest --preset release
cmake --preset debug && cmake --build --preset debug && build/debug/ecoroute_tests   # ASan + UBSan
```

Requirements: CMake ≥ 3.24, a C++17 compiler, OpenMP (parallel customization). The vendored third-party code is described in `third_party/README.md`: doctest 2.4.12, nlohmann/json 3.12.0 and the RoutingKit submodule.

## Layout

| Directory | Contents |
|---|---|
| `src/common` | memory-mapped columns with dtype, size and sha256 checks; SHA-256; JSON |
| `src/graph` | graph snapshot loader and consistency checks; edge and turn order checksums |
| `src/snapshot` | energy snapshot loader; check against the graph (version, order checksums, counts) |
| `src/turns` | turn-expanded graph: nodes are road edges, arcs are *allowed* turns (restrictions enforced) |
| `src/metric` | per-profile metric: time, impact (CO2 g, or MJ when a carrier has no CO2 factor), σ per edge, turn deltas, reference scales |
| `src/objective` | integer level weights for a trade-off p: turn-delta shift, elevation potential, Johnson pass, overflow-checked scaling |
| `src/search` | CCH index (order cached per graph version), customization, multi-source/target queries; Dijkstra and Bellman-Ford references |
| `src/route` | snapping, path evaluation, uncertainty, Pareto / Jaccard / spectrum selection |
| `src/engine` | config, datasets (graph bundle shared between energy versions; LRU of customized levels), engine (prepare/activate/rollback/route) |
| `apps/ecoroute_route.cpp` | the CLI |
| `tests/` | doctest suites; `fixture.h` writes small snapshots in the real on-disk formats |

## CLI

One-shot:

```sh
ecoroute_route --graph G --energy E --from LAT,LON --to LAT,LON --profile car_medium_bev \
  [--p 0.5] [--max-routes 5] [--max-time-increase 0.1] [--no-cold-start] \
  [--config engine.json] [--cache-dir DIR] [--threads N] [--edges] [--no-geometry] [--pretty] [--quiet]
```

Serve mode is `ecoroute_route --serve [--graph G --energy E] [--config C] [--cache-dir D]`. It reads one JSON command per line from stdin and writes one JSON response per line to stdout. Logs go to stderr. An `id` field is echoed back. Commands are handled one at a time, in order.

| Command | Fields | Result |
|---|---|---|
| `health` | | active / previous / prepared versions, validity window, cache stats, config |
| `prepare` | `graph`, `energy` | loads and checks a dataset beside the active one (optionally pre-customizes); `version` |
| `activate` | `version` | atomically switches; the old active dataset becomes `previous` |
| `rollback` | | swaps active and previous |
| `route` | `from` `[lat,lon]`, `to`, `profile`, optional `p`, `max_routes`, `max_time_increase`, `cold_start`, `now_utc` | the route response below |
| `quit` | | `"bye"`, then exit |

Responses are `{"ok": true, "result": ...}` or `{"ok": false, "error": {"kind": "bad_request" | "snapshot" | "internal", "code": ..., "message": ...}}` (codes in [data contracts](docs/data_contracts.md#the---serve-protocol-json-lines)). A failed `prepare` never touches the active dataset. Datasets that share a graph version share the graph, the turn graph, the CCH and the snap index.

A **route response** holds:
- `routes`, ordered from lowest impact to fastest. Each route has `tags` (`lowest_impact`, `fastest`, `selected`, `constraint`), the `p` levels that produced it, `distance_m`, `time_s` / `impact` / per-channel `energy` as `{mean, lo, hi, sd}` (energy also in sale units: L, kg or kWh), `eco` (label, saving vs the fastest route and its lower bound), `geometry`, and `edges` (optional);
- `constraint` (route index, time limit, extra customizations);
- `cold_start` (temperature, fuel MJ, impact, `affects_ranking: false`);
- `validity` (snapshot window vs `now_utc`), `warnings`, `objective` (T_ref, C_ref), and both snapped points.

Config (JSON; every key optional; unknown keys are rejected): `levels` [1, .9, .75, .5, .25, .1, 0], `default_p` 0.5, `max_routes` 5, `jaccard_max` 0.8, `eco` {`z` 1.2816, `min_saving_frac` 0.03, `min_saving_abs` 0}, `snap_max_m` 250, `metric_cache_mb` 2048, `precustomize_profiles` [] (`["*"]` = all), `cache_dir`, `threads` 0 (= all), `max_extra_customizations` 3, `objective` {`scale` 10000, `min_dz_m` 0.01}, `verify_checksums` true, `include_geometry` true, `include_edges` false, `max_prepared` 2.

## Method

**Objective.** For trade-off p ∈ [0, 1] the cost is o = p·t/T_ref + (1−p)·impact/C_ref, in reference-km equivalents. T_ref and C_ref are the profile's network medians per km. This equals t + λ·CO2 with λ = ((1−p)/p)·T_ref/C_ref. Time and impact stay separate per edge; a weight never contains both fuel and CO2.

**Arc weights** (turn-graph arc = in-edge → out-edge), all exact reformulations of "head edge + turn delta" that keep every shortest path:
1. **Turn-delta shift.** A turn delta belongs to the in-edge (braking for the turn). Pricing it on the arc lets a short head edge go negative. Instead, m(e), the cheapest delta out of e, moves into e's own cost, and arcs carry delta − m(tail) ≥ 0. Along a path this telescopes; the source and target offsets add m(first) and subtract m(last).
2. **Elevation potential.** φ = κ·z(head node), with κ chosen from the data. It cancels most regeneration-negative arcs.
3. **Johnson pass.** Whatever is still negative gets an exact per-node potential: SPFA from a virtual source, seeded only at tails of negative arcs. A negative cycle makes this impossible. It is detected quickly by an amortized parent-graph check; the engine then clamps the remaining negative arcs, counts them and returns a warning.
4. **Integer scaling.** The scale halves until the sum of all weights fits below RoutingKit's `inf_weight`/4.

**Queries.** Each endpoint is snapped to the nearest edge geometry (grid index, `snap_max_m`). Both the snapped edge and its reverse twin are candidates, and partial edges are costed by fraction. A source edge that also holds a target *behind* it starts from its successors, so the result is a loop around the block rather than an illegal backwards piece. Every route found is re-evaluated exactly in floating point from the snapshot.

**Spectrum.**
1. Query every pre-customized level plus the selected p.
2. Drop duplicates.
3. Pareto-filter on (time, impact).
4. Remove near-duplicates by length-weighted Jaccard > `jaccard_max`.
5. Keep at most `max_routes`, ordered from lowest impact to fastest. The fastest, lowest-impact, selected and constraint routes are always kept.

**Constraint mode** (`max_time_increase` = x). Returns the lowest-impact route with t ≤ (1+x)·t_fastest. It brackets p between the cheapest feasible level and the next infeasible one and bisects, with at most `max_extra_customizations` extra customizations.

**Uncertainty.**
- Per-edge σ is (p90 − p10)/2.563; edges are treated as independent.
- A route range is mean ± z·√(Σσ² + (|mean|·σ_sys)²), with z = 1.2816 (p10/p90). Time uses the snapshot's spatial σ_sys; energy and impact use the profile's σ_sys.
- The saving vs the fastest route counts only the edges the two routes don't share: σ_Δ² = Σ_{A△F}σ² + (|Δ|σ_sys)².
- The eco label requires Δ − z·σ_Δ ≥ max(`min_saving_abs`, `min_saving_frac`·impact_fastest).

**Cold start** is trip-level fuel from the snapshot's table, at the origin edge's temperature (`edge_temp_c`). It's added to totals and ranges and never to weights, so it doesn't affect the ranking.

## Measured (VED graph: 62k edges, 159k allowed turns; 3 profiles; this machine)

- **Cold startup without an order cache:** 2.0 s for the nested-dissection order (cached afterwards, 248 KB), then 0.13–0.17 s per prepare.
- **Customization:** about 27 ms per level (16 threads). A level costs 7.2 MB, so 7 levels × 58 profiles would be about 2.9 GB on this graph.
- **Route** (warm, 7 levels + selected p): median 1.7 ms. The first route of a profile, which customizes its 7 levels, takes about 190 ms; constraint bisection adds up to 3 more customizations.
- **Clamped arcs:** 0 for petrol, HEV and BEV, after the turn-credit floor in the energy snapshot (D9). On the earlier snapshot with raw turn credits, the BEV objective had negative cycles for p ≤ 0.44; the engine detected them in milliseconds, clamped, and warned.

## Limits

- **Turn energy:** the snapshot's turn energy deltas understate turn costs, and most are 0 since the credit floor (MOD-1).
- **Edge independence:** the uncertainty assumes independent edges plus one systematic σ per profile. Correlated errors between neighbouring edges aren't modelled.
- **Single-threaded handling:** one command at a time per process. Parallelism comes from running several processes, which is the service layer's decision (INF-9).
- **Memory at scale:** pre-customizing all profiles at all levels doesn't scale to large graphs (ENG-2 in `docs/ideas_backlog.md`).
