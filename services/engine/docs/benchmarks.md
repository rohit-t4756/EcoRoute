# Benchmark method and executed measurements

Release C++17, GCC 16.2.0 / Windows UCRT64, local RoutingKit revision recorded in
dependencies.md. Seed 20261025. Alternating directed streets, two-way crossings,
and occasional parallel arcs. Both datasets are **synthetic**, not NYC.
Numbers are observed single runs and not latency guarantees; CPU model was not
retrieved due host inventory permissions. Timings use steady_clock. Checksums
and 20 Dijkstra comparisons per dataset guard benchmark query correctness.

| Measurement | 2,500 nodes / 7,494 arcs | 22,500 nodes / 68,364 arcs |
|---|---:|---:|
| Input generation including CSR, ms | 1.802 | 22.838 |
| Separate CSR rebuild, ms | 0.394 | 4.190 |
| Physical metric preparation, ms | 0.659 | 7.518 |
| Weight conversion, ms | 0.473 | 4.308 |
| Nested-dissection order, ms | 38.854 | 481.171 |
| Hierarchy construction, ms | 4.586 | 58.677 |
| Metric customization, ms | 3.470 | 125.445 |
| Fresh raw query mean, us | 29.160 | 302.628 |
| Reused raw query mean, us | 29.138 | 293.058 |
| Validated adapter query mean, us | 28.227 | 265.716 |
| Identical metric update, ms | 0.015 | 0.053 |
| Changed metric update, ms | 4.682 | 103.133 |
| Independent metric prepare, ms | 4.062 | 92.798 |
| Metric pointer publication, us | 54.5 | 40.1 |
| Three uncached preferences, ms | 11.475 | 288.564 |
| Five uncached preferences, ms | 19.300 | 515.593 |
| Shared adapter, 4 callers, queries/s | 24,925 | 3,694 |
| Independent adapters, 4 workers, queries/s | 89,040 | 11,932 |
| Whole benchmark peak resident bytes | 13,987,840 | 98,603,008 |
| Hierarchy vectors lower bound, bytes | 904,744 | 12,728,264 |
| Per metric/query estimate, bytes | 462,513 | 6,454,793 |

Queries per dataset: 1,000 and 2,000 respectively. Memory estimates exclude
allocator overhead and some RoutingKit indexes; peak RSS includes all benchmark
comparison objects at once, not a standalone production engine. Pointer
publication measurement is a prepared CCH metric pointer exchange, not full
SnapshotManager physical-profile preparation. Report names preserve that
distinction. Loaded-snapshot timing is available by adding a snapshot directory
as fourth argument; no real snapshot was supplied.

Reuse gave almost no raw-query benefit on the smaller fixture and about 3% on
the larger one in these runs. Do not infer that query-buffer reuse alone solved
latency. Customization is the dominant cost: bounded objective reuse and shared
topology avoid repeated work. Separate adapters improve concurrent throughput
but consume another metric/query allocation; default engine caps remain small.
Five preferences took substantially longer, so neighbor prefetch remains off.

Public Python worker benchmark, 200 repeated identical requests on the five-node
fixture, includes pipe IO and JSON parsing/serialization. Cache-disabled mean:
0.240ms; enabled mean: 0.239ms. P95: 0.378ms vs 0.364ms. This small difference is
not evidence of a production speedup; the fixture is too small and process/IO
noise dominates. Startup observations (163ms then 43ms) include cold filesystem
effects and must not be attributed to cache configuration. Cold route times
were approximately 0.605ms and 0.578ms.

Raw results: benchmark_results.json. Reproduce using the commands in validation.md.
Real network memory/latency, full profile update costs at NYC scale, repeated
trials and percentile distributions remain deployment work.
## Synthetic 75k-arc graph: traffic update and first query (Linux)

**SYNTHETIC.** Grid side 157: 24,649 nodes, 74,917 arcs (the closest grid to the
75,000 target). Traffic multipliers are synthetic (1.0-1.9). The four vehicle
profiles are the demo values from `config/vehicle_profiles.example.csv`. This is
not Pune or any other real network. Pune's export has 75,996 arcs, so this grid
is only similar in size.

Host: Linux 7.3.7 (Arch), Intel Core i7-13620H (16 logical CPUs), GCC 16.2.1,
release preset. Single process, 10 traffic updates, seed 20261025.

```
cmake --preset release -DECOROUTE_BUILD_BENCHMARKS=ON && cmake --build --preset release
./build/release/ecoroute_bench_engine 75000 10 0.5
./build/release/ecoroute_bench 157 2000 4
```

`ecoroute_bench_engine` drives the public `Engine` API. After each
`updateTraffic`, it times the first `routeNodes` call for each profile at p=0.5,
then a second call with a different node pair (objectives cached, route cache
miss). Raw output:
`docs/benchmarks/synthetic-75k-engine-*.json` and `synthetic-75k-cch-*.json`.

| Measurement (median of 10 updates) | Baseline (before warm-up, C1) |
|---|---:|
| `updateTraffic`, ms | 59.2 |
| First query after update, ms | 308.8 |
| Warm query (objectives cached), ms | 1.1 |

### Two-phase swap (after C3)

Same graph and host, 10 further snapshots, `synthetic-75k-engine-c3-swap.json`:
`prepareTraffic` median 59.0 ms, `activateTraffic` median 0.004 ms (max
2.3 ms), `updateTraffic` median 59.6 ms. With `update`, the version flips at
the end of a ~60 ms call on each worker in turn. With prepare/activate, that
work happens before the barrier, and the flip itself is the activate call.

### Objective warm-up (after C4)

Same graph and host. Same binary run with `warm_up=none` (the pre-C4
behaviour) and with the default `warm_up_preferences=0,0.5,1`, 4 profiles,
10 updates. Files: `synthetic-75k-engine-c4-warmup-{off,on}.json`.

| Measurement (median of 10) | Warm-up off | Warm-up on |
|---|---:|---:|
| First query after update, ms | 309.9 | 1.17 |
| First query per profile after update, ms | 309.8 | 1.10 |
| Warm query, ms | 1.10 | 1.15 |
| `updateTraffic`, ms | 59.2 | 238.6 |
| `prepareTraffic`, ms | 58.6 | 239.7 |
| Engine create, ms | 782 | 955 |
| Peak RSS, MB | 135.7 | 272.9 |

Trade-off: warm-up customizes 4 profiles x 3 preferences = 12 objectives in
parallel (16 logical CPUs here), so updates take ~180 ms longer. A
single-threaded serve worker answers no queries during that time. Warmed
objectives are pinned. During an update, the pinned objectives of the old and
new snapshot exist together, which roughly doubles peak memory on this graph.
Fewer CPUs mean a longer warm-up. Shrink `warm_up_preferences` to trade
first-query latency for update time and memory.

### Adaptive preference sampling (after C5)

Same graph and host, warm-up on, p=0.5. After the update rounds, 200 seeded
node pairs are routed for the first demo profile.
`synthetic-75k-engine-c5-{fixed,adaptive}.json`, `adaptive_samples=5`,
`alternative_max_jaccard=0.8` (untuned placeholders).

| Measurement | fixed | adaptive |
|---|---:|---:|
| Responses with 3 distinct routes (of 200) | 112 | 143 |
| Routes per response, mean | 2.51 | 2.66 |
| Sample query, median ms | 1.02 | 1.45 |
| Sample query, max ms | 1.50 | 207.4 |
| First query after update, median ms | 1.20 | 208.2 |

Adaptive mode queries up to two more preferences per request. Which ones it
queries depends on the routes found, so they are usually not among the warmed
0/0.5/1. The first query for a new preference pays CCH customization (about
100 ms each here), which accounts for the 208 ms. Warming 0.25 and 0.75 as
well would probably reduce that at more update time and memory; this has not
been measured. On a synthetic grid, "more distinct routes" says nothing about
route quality on real roads. That would need evaluation on the Pune graph,
which has not been done. Adaptive stays off by default.

The first query pays for three CCH customizations (p = 1, 0.5, 0), about 100 ms
each on this graph (`metric_customization_ms` 99.6 in the CCH bench). These are
measurements from one machine, not latency guarantees.
