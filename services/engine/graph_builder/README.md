# ecoroute_graph: graph builder

Builds an **immutable graph snapshot directory** from any OpenStreetMap extract plus a global DEM. It doesn't depend on any place: there are no city, country or locale defaults.

```
python -m ecoroute_graph build --osm <extract.osm.pbf|.osm> --dem-cache <dir> --out <dir>
python -m ecoroute_graph build --osm <extract> --dem-file a.tif [b.tif ...] --out <dir>
```

| Option | Meaning |
|---|---|
| `--dem-cache DIR` | Copernicus DEM GLO-30 1°×1° tiles, downloaded into `DIR` as needed. Absent (open-ocean) tiles are remembered as `<tile>.missing` |
| `--no-download` | With `--dem-cache`: fail instead of downloading |
| `--dem-file` | Local EPSG:4326 GeoTIFF(s) instead of Copernicus |
| `--step` | Sampling step for grade (10–20 m, default 15) |
| `--maxspeed-defaults FILE` | JSON `{highway_class: km/h}` overriding the global default table |
| `--allow-missing-elevation` | Keep going when the DEM misses nodes (their grades become NaN). Otherwise the build fails |

The CLI prints `{"graph_version", "out", "counts", "elevation_coverage"}` and exits with code 2 on input errors. The output directory must not exist or must be empty. The snapshot is written to a temporary sibling directory and renamed into place.

Install for development: `.venv/bin/python -m pip install -e services/engine/graph_builder`. Tests: `.venv/bin/python -m pytest services/engine/graph_builder/tests` (offline), and add `-m network` for the worldwide network tests (Overpass + Copernicus, about 40 MB per DEM tile, cached in `data/`).

## Snapshot format (`ecoroute.graph/1`)

- **`metadata.json`:** schema, `graph_version` (16 hex characters, a content hash of arrays, build parameters and source), source (OSM file sha256 and timestamp, DEM tiles with sha256), build parameters, counts, stats, enum vocabularies, conventions, and per-array `{file, dtype, shape, sha256}`.
- **`<name>.bin`:** headerless little-endian raw column files. Read them with `numpy.fromfile(path, dtype)` or C++ `fread`. The Python reader `ecoroute_graph.read_snapshot(dir)` verifies checksums.

| Array | dtype | Meaning |
|---|---|---|
| `node_osm_id` | i8 | OSM node id (graph nodes sorted by it) |
| `node_lon`, `node_lat` | f8 | WGS84 degrees |
| `node_elevation_m` | f4 | DEM height, bilinear (NaN only with `--allow-missing-elevation`) |
| `node_control` | u1 | `none, traffic_signals, stop, give_way, crossing, mini_roundabout` |
| `edge_from`, `edge_to` | i4 | node indices |
| `edge_reverse` | i4 | index of the opposite-direction twin edge, −1 for one-way |
| `edge_way_id` | i8 | OSM way id |
| `edge_highway` | u1 | OSM highway class (enum in metadata) |
| `edge_length_m` | f4 | haversine length along the geometry |
| `edge_maxspeed_kmh`, `edge_maxspeed_source` | f4, u1 | the tag (km/h, mph converted, per-direction tags honoured) or the global default (`tagged, default, tagged_none`) |
| `edge_lanes` | f4 | lanes in this direction; NaN if untagged |
| `edge_oneway` | u1 | the way is one-way |
| `edge_surface` | u1 | `unknown, paved_smooth, paved_rough, compacted, gravel, dirt, snow_ice` |
| `edge_climb_up_m`, `edge_climb_down_m` | f4 | sums over the smoothed profile |
| `edge_mean_grade` | f4 | (z_end − z_start) / length |
| `edge_grade_var` | f4 | length-weighted variance of the sampled grade |
| `edge_min_radius_m` | f4 | smallest circumradius over OSM vertices thinned to ≈ one per step; `inf` if straight |
| `edge_curvature_change` | f4 | Σ\|Δκ\| / length (1/m²) |
| `edge_bearing_start_deg`, `edge_bearing_end_deg` | f4 | clockwise from north, over the first/last 20 m |
| `edge_geom_offset` | i8 (m+1) | edge *i* geometry is `geom_*[off[i]:off[i+1]]`, in travel direction |
| `geom_lon`, `geom_lat` | f8 | original OSM vertices |
| `turn_in_edge`, `turn_out_edge` | i4 | every (in, out) pair at every node, including U-turns |
| `turn_angle_deg` | f4 | signed, (−180, 180], positive = right (clockwise) |
| `turn_class` | u1 | `straight (≤30°), right, left (30–150°), sharp_right, sharp_left, u_turn (own twin)` |
| `turn_allowed` | u1 | 0 if an OSM `restriction` bans it |

## Method

1. **Roads:** OSM ways with a drivable `highway` class. Ways tagged `access`/`vehicle`/`motor_vehicle`/`motorcar` = `no`/`private`, areas, and reversible/alternating one-ways are dropped. One-way rules: `oneway=*`, motorways and roundabouts imply one-way.
2. **Topology:** ways are split at shared nodes and at control nodes (signals, stops, crossings…), so each edge's end node carries its control. Zero-length segments and self-loops are dropped.
3. **Connectivity:** only the largest strongly connected component is kept (counted in `stats`).
4. **Elevation:** DEM sampled at the nodes and at points every `step` m along each edge. The interior is smoothed with a 3-point moving average, and endpoints are pinned to node heights, so climbs add up consistently along any path.
5. **Turns:** restrictions `no_*` / `only_*` with a via **node** are applied. Skipped and counted: via-way restrictions, vehicle-specific/conditional ones without a plain `restriction` tag, and restrictions whose from/to way doesn't start or end at the via node (OSM requires that; otherwise the approach is ambiguous).

## Known limits

- **Maxspeed defaults are an assumption:** a global placeholder table per highway class (`tags.DEFAULT_MAXSPEED_KMH`), not sourced. Country-coded values such as `XX:urban` aren't resolved, by design (global scope). Sourcing the table is DAT-5 in `docs/ideas_backlog.md`.
- **Copernicus GLO-30 is a surface model.** Bridges, dense buildings and forest canopy can distort grades on short edges.
- **Connectivity ignores turn restrictions,** so a restriction could in rare cases make part of the kept component unreachable. The engine's turn-expanded graph is where that becomes visible.
- **U-turns are listed and allowed unless restricted;** the routing policy for them belongs to the engine.
- **Performance on large (country-sized) extracts hasn't been measured.** Feature extraction loops per edge in Python, and the whole extract is held in memory.
