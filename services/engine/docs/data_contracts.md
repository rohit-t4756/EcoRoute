# Data contracts

The files and messages between the three modules: the graph snapshot, the energy snapshot, the engine configuration and the `--serve` protocol. The [architecture](architecture.md) explains how they fit together; the [CLI reference](cli.md) shows how to produce and use them.

## Shared conventions (both snapshots)

- **A snapshot is a directory**: one JSON file (`metadata.json` for graphs, `manifest.json` for energy) plus one headerless little-endian `.bin` file per array. Read a column with `numpy.fromfile(path, dtype)` or a memory map.
- **Every array is listed** in the JSON file's `arrays` map as `{file, dtype, shape, sha256}`. Readers check dtype, byte size and sha256. The engine's checksum pass can be switched off with `verify_checksums: false`.
- **Immutable.** Writers build into a temporary sibling directory and rename it into place. Writing into a non-empty directory is an error. A changed snapshot is a new directory with a new version.
- **Versions are content hashes** (16 hex characters): same inputs, same version.
- **Order is part of the contract.** Edge arrays follow the graph's edge order, turn arrays its turn-table order. The energy snapshot pins both with sha256 hashes (below).

## Graph snapshot (`ecoroute.graph/1`)

Written by `ecoroute_graph build`. The full array table, the enum vocabularies and the build method are in the [graph builder README](../graph_builder/README.md#snapshot-format-ecoroutegraph1).

**What the engine reads:** `node_lat`, `node_lon`, `node_elevation_m`, `edge_from`, `edge_to`, `edge_reverse`, `edge_length_m`, `edge_geom_offset`, `geom_lat`, `geom_lon`, `turn_in_edge`, `turn_out_edge`, `turn_class`, `turn_allowed`, plus `schema`, `graph_version` and `enums` from `metadata.json`. The energy models read the other per-edge attributes (class, maxspeed, lanes, surface, grade, curvature, bearings, controls).

**What the engine checks on load:** the schema; consistent array lengths; valid node indices; at least 2 geometry points per edge and offsets that end at the geometry length; every turn joins its in-edge's head to its out-edge's tail.

**Meaning that matters downstream:**
- The turn table lists every (in, out) pair at every node, U-turns included. `turn_allowed = 0` marks turns banned by an OSM restriction; the engine's turn graph leaves them out.
- `edge_reverse` is the opposite-direction twin, −1 on one-way edges. Snapping uses it to offer both directions of a two-way road.
- Edge geometry runs in travel direction, so a point's fraction along it is a fraction of the edge.

## Energy snapshot (`ecoroute.energy/1`)

Written by `ecoroute_energy run-once` (or `ecoroute_energy.daemon.run.run_once`). Arrays are float32.

| Array | Shape | Unit / meaning |
|---|---|---|
| `edge_time_s_mean`, `_p10`, `_p90` | edges | s, leaving the edge straight on |
| `edge_stops_mean` | edges | expected stops; display only, never a weight |
| `edge_temp_c` | edges | °C, the ambient temperature the models used; picks the cold-start value at the trip origin |
| `turn_time_delta_s` | turns | s, leaving through this turn minus leaving straight on (0 for straight turns) |
| `edge_energy_mj_mean`, `_p10`, `_p90` | channels × edges, C order | MJ per channel (below); grid channels can be negative (regeneration) |
| `turn_energy_delta_mj` | channels × turns | MJ, ≥ 0 (clipped; a turn is never a net energy credit) |

**Route totals:** sum of the route's edges (partial first and last edge by fraction) plus the deltas of the turns it takes. p10/p90 are per-edge marginals: they aren't additive along a route. The engine derives σ = (p90 − p10)/2.563 per edge.

**Manifest fields** (★ = read by the engine):

| Field | Content |
|---|---|
| `schema` ★, `energy_version` ★ | `ecoroute.energy/1`; content hash |
| `graph` ★ | `graph_version`, `edge_order_sha256` (sha256 of `edge_from.bin` ‖ `edge_to.bin`), `turn_order_sha256` (of `turn_in_edge.bin` ‖ `turn_out_edge.bin`), counts, turn-class enum |
| `valid_from_utc` ★, `valid_until_utc` ★ | the hour the inputs describe (ISO 8601, `Z`); `requested_time_utc`, `computed_at_utc` |
| `weather` ★ | source, hour, `fallback` flag and reason, grid spacing |
| `time` ★ | `sigma_sys_spatial` (0.10: transfer of the traffic model to unseen places) and its source |
| `channels` ★ | per row: `profile`, `carrier` (`fuel` or `grid`), `boundary`, `fuel`, `co2_g_per_mj` (null: no factor, e.g. LPG, or grid without a configured factor), `co2_basis`, `sale_unit` and `lhv_mj_per_sale_unit` (fuel), `kwh_per_mj` (grid), clipping counts |
| `profiles` ★ | per id: `channels` (rows), `validation_status`, `sigma_sys` and source, `serving_path`, `co2_available`, `charge_sustaining`, class, powertrain |
| `cold_start` ★ | `temps_c` and per profile `fuel_mj` per trip at those temperatures, with its source; a trip-level term, never a weight |
| `validation` ★ | whether the validation table was measured on the surrogate in use (`matches`) |
| `models` | traffic and surrogate versions and validation status, serving path, calibration and cold-start ids |
| `conventions`, `options`, `timing_s` | the rules above in words; `grid_g_per_kwh`; timings |

**What the engine checks before using a pair:** the schema; channel rows in order and every profile's rows in range; array shapes against the channel, edge and turn counts; then against the graph: same `graph_version`, same edge-order and turn-order sha256, same counts. Any failure is a `snapshot` error and the active dataset stays as it was.

**Impact per profile:** CO2 g = Σ over the profile's channels of MJ × `co2_g_per_mj`. If any channel of the profile has no factor, the profile's impact is total energy in MJ, and every response says so.

## Engine configuration (JSON)

Every key is optional; unknown keys are rejected.

| Key | Default | Meaning |
|---|---|---|
| `levels` | `[1, 0.9, 0.75, 0.5, 0.25, 0.1, 0]` | trade-off levels queried for every request (each in [0, 1]) |
| `default_p` | 0.5 | p of the `selected` route when the request has none |
| `max_routes` | 5 | routes returned at most |
| `jaccard_max` | 0.8 | drop a route whose length-weighted overlap with a kept one is above this |
| `eco.z` | 1.2816 | z of the p10/p90 range and of the eco-label bound |
| `eco.min_saving_frac` | 0.03 | eco label needs saving lower bound ≥ this × the fastest route's impact |
| `eco.min_saving_abs` | 0 | … and ≥ this, in impact units |
| `snap_max_m` | 250 | maximum distance from a point to a road |
| `metric_cache_mb` | 2048 | per dataset: ¼ for profile metrics, ¾ for customized levels (LRU) |
| `precustomize_profiles` | `[]` | profiles customized at prepare (`["*"]` = all) |
| `cache_dir` | none | where the CCH order is cached per graph version |
| `threads` | 0 | customization threads (0 = all cores) |
| `max_extra_customizations` | 3 | bisection steps in constraint mode |
| `objective.scale` | 10000 | integer weight units per reference-km (halved automatically on overflow risk) |
| `objective.min_dz_m` | 0.01 | elevation steps below this are ignored when choosing the potential's κ |
| `verify_checksums` | true | sha256 of every array at load |
| `include_geometry` | true | per-route `geometry` in responses |
| `include_edges` | false | per-route `edges` (graph edge ids) in responses |
| `max_prepared` | 2 | prepared datasets kept waiting (oldest dropped) |

## The `--serve` protocol (JSON lines)

- **Framing:** one JSON object per line on stdin; one response line per command on stdout, in order. Blank lines are skipped. Logs go to stderr. Commands are handled one at a time.
- **Correlation:** an `id` field on a command is echoed in its response.
- **Responses:** `{"ok": true, "result": …}` or `{"ok": false, "error": {"kind": "bad_request" | "snapshot" | "internal", "code": …, "message": …}}`. Invalid JSON gets a `bad_request` response; the process keeps running.
- **Error codes:** branch on `code`, which is stable; `message` is for people and may change.

| `code` | `kind` | Meaning |
|---|---|---|
| `invalid_request` | `bad_request` | invalid JSON, unknown command, or a missing or out-of-range field |
| `unknown_profile` | `bad_request` | the active energy snapshot doesn't have this vehicle profile |
| `origin_off_road`, `destination_off_road` | `bad_request` | the point is more than `snap_max_m` from any road in the graph |
| `no_route` | `bad_request` | both points are on roads, but nothing connects them |
| `no_active_dataset` | `bad_request` | nothing is activated yet, so the process can't route |
| `unknown_version` | `bad_request` | `activate` names a version that isn't loaded, or `rollback` has no previous one |
| `snapshot_error` | `snapshot` | a snapshot is missing, corrupt or doesn't match its graph |
| `internal_error` | `internal` | anything else |

| `cmd` | Fields | `result` |
|---|---|---|
| `health` | | `active` (null, or `version`, `graph_version`, validity window, `weather_fallback`, `profiles`, `edges`, `cache` stats), `previous`, `prepared` (versions), `config` |
| `prepare` | `graph`, `energy` (directories) | `version`, `graph_version`, `state: "prepared"`, `profiles`, `precustomized`, `cch_order_from_cache`, `ms`; or `already: true` with the current `state` if that version is loaded |
| `activate` | `version` | `active`, `previous` |
| `rollback` | | `active`, `previous` (error if there is no previous) |
| `route` | see below | the route response |
| `quit` | | `"bye"`, then the process exits |

**`route` fields:**

| Field | Type | Default | Meaning |
|---|---|---|---|
| `from`, `to` | `[lat, lon]` | required | WGS84 degrees |
| `profile` | string | required | a profile id present in the active energy snapshot |
| `p` | number in [0, 1] | `default_p` | trade-off of the `selected` route: 1 = time only, 0 = impact only |
| `max_routes` | int in [1, 50] | `max_routes` | routes returned at most |
| `max_time_increase` | number in [0, 10] | none | constraint mode: lowest-impact route within (1 + x) × the fastest time |
| `cold_start` | bool | true | add the trip-level cold-start fuel to totals |
| `now_utc` | ISO 8601 string | the clock | compared with the snapshot's validity window |

**Route response:**

| Field | Content |
|---|---|
| `energy_version`, `graph_version` | the dataset that answered |
| `profile` | `id`, `validation_status`, `sigma_sys`, `impact_kind` (`co2_g` or `energy_mj`) |
| `from`, `to` | snapped points: `lat`, `lon`, `edge`, `frac` (share of the edge before the point), `snap_distance_m` |
| `p_selected` | the p used for the `selected` route |
| `objective` | `t_ref_s_per_km`, `impact_ref_per_km` (the profile's network medians) and the definition p·t/T_ref + (1−p)·impact/C_ref |
| `routes` | ordered from lowest impact to fastest (below) |
| `constraint` | null, or `max_time_increase`, `time_limit_s`, `extra_customizations`, `route_index` (into `routes`), `time_s`, `impact` |
| `cold_start` | null, or `temp_c`, `fuel_mj`, `impact`, `source`, `affects_ranking: false`, `note` |
| `validity` | `valid_from_utc`, `valid_until_utc`, `now_utc`, `within` |
| `warnings` | strings: outside the validity window, weather fallback, validation measured on another surrogate, unvalidated profile, impact in MJ, clamped negative weights |
| `candidates`, `ms` | distinct routes found before selection; handling time |

**Each route:**

| Field | Content |
|---|---|
| `tags` | any of `lowest_impact`, `fastest`, `selected`, `constraint` |
| `p` | the trade-off levels that produced this route |
| `distance_m`, `stops` | length; expected stops (display only) |
| `time_s` | `{mean, lo, hi, sd}`; `lo` clamped at 0 |
| `impact` | `{mean, lo, hi, sd}` in CO2 g or MJ (`impact_kind`), cold start included when on |
| `energy` | per channel: `carrier`, `boundary`, `fuel`, `mj` `{mean, lo, hi, sd}`, and `amount` in sale units (`L`, `kg` … for fuel, `kWh` for grid) |
| `eco` | `label`, `reference: "fastest"`, `saving`, `saving_sd`, `saving_lower`, `saving_frac` |
| `geometry` | `[[lat, lon], …]` (if `include_geometry`) |
| `edges` | graph edge ids in travel order (if `include_edges`) |

**Ranges and labels:**
- A range is mean ± z·√(Σ(f·σ)² + (|mean|·σ_sys)²), f = the driven share of each edge. Time uses `time.sigma_sys_spatial`; energy and impact use the profile's `sigma_sys`.
- The saving vs the fastest route counts only the edges the two routes don't share: σ_Δ² = Σ((f_A − f_F)·σ)² + (|Δ|·σ_sys)².
- `eco.label` is true when Δ > 0 and Δ − z·σ_Δ ≥ max(`min_saving_abs`, `min_saving_frac` × |impact of the fastest route|). The fastest route is never labelled.

## Compatibility rules

- A change to an array's meaning, dtype or shape, or to a manifest field the engine reads, is a new schema version (`ecoroute.graph/2`, `ecoroute.energy/2`). Readers reject schemas they don't know.
- Adding a manifest field or an array that readers ignore is compatible.
- The `--serve` protocol is versioned by the engine binary. Adding response fields is compatible; removing or renaming one isn't. The gRPC contract of the future routing service may be redesigned around it (infrastructure discussion).
