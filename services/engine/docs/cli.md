# CLI reference

The three module CLIs, in pipeline order, then an end-to-end example. Formats are in [data_contracts.md](data_contracts.md); the design is in [architecture.md](architecture.md). Commands assume the repository root and the local venv (`.venv/bin/python`).

## 1. `ecoroute_graph build`: graph snapshot

```sh
python -m ecoroute_graph build --osm EXTRACT --dem-cache DIR [--no-download] --out DIR
python -m ecoroute_graph build --osm EXTRACT --dem-file A.tif [B.tif ...]     --out DIR
    [--step 15] [--maxspeed-defaults FILE.json] [--allow-missing-elevation]
```

| Option | Meaning |
|---|---|
| `--osm` | OSM extract (`.osm`, `.osm.pbf`, …), any region |
| `--dem-cache DIR` | Copernicus GLO-30 tiles, downloaded into `DIR` as needed (open-ocean tiles are remembered as missing) |
| `--no-download` | with `--dem-cache`: fail instead of downloading |
| `--dem-file` | local EPSG:4326 GeoTIFF(s) instead of Copernicus |
| `--out` | new snapshot directory (must not exist, or be empty) |
| `--step` | grade/curvature sampling step in m (10–20) |
| `--maxspeed-defaults` | JSON `{highway_class: km/h}` replacing the global defaults |
| `--allow-missing-elevation` | keep nodes the DEM misses (their grades become NaN) instead of failing |

- **stdout:** JSON `{"graph_version", "out", "counts", "elevation_coverage"}`.
- **Exit codes:** 0 ok; 2 input error (including an existing non-empty `--out`, "immutable").
- Install: `pip install -e services/engine/graph_builder`. More: [graph builder README](../graph_builder/README.md).

## 2. `ecoroute_energy run-once`: energy snapshot

```sh
python -m ecoroute_energy run-once --graph GRAPH_DIR --out DIR [--at 2026-12-16T17:00Z]
    [--traffic data/models/traffic/v2] [--surrogate data/models/energy/surrogate/v1]
    [--profiles car_medium_petrol,car_medium_bev] [--weather open-meteo|none] [--weather-json FILE]
    [--grid-g-per-kwh G] [--max-weather-points 400]
```

| Option | Meaning |
|---|---|
| `--graph` | graph snapshot directory |
| `--out` | new energy snapshot directory (must not exist, or be empty) |
| `--at` | the time the snapshot describes (ISO 8601; `Z` or an offset; naive = UTC); default now. The snapshot is valid for the UTC hour containing it |
| `--traffic`, `--surrogate` | trained model directories (defaults: the current serving models under `data/models/`, gitignored, rebuilt with the commands in `services/ml/README.md`) |
| `--profiles` | comma-separated profile ids; default all |
| `--weather` | `open-meteo` (default) or `none` (standard conditions, flagged as a fallback) |
| `--weather-json` | weather from a file: `{"source", "hour_utc"?, "points": [{"lat", "lon", "temp_c", …}]}`, nearest point per grid cell |
| `--grid-g-per-kwh` | CO2 factor of grid electricity. Without it, electric channels have no CO2 factor and those profiles' impact is energy (MJ) |
| `--max-weather-points` | weather grid cells at most (0.1° cells, doubled until they fit) |

- **stdout:** JSON `{"energy_version", "out", "valid_from_utc", "valid_until_utc", "weather_fallback", "channels"}`; progress on stderr.
- **Exit codes:** 0 ok; 2 bad arguments; 1 with a traceback on other errors (missing models, a profile without a validation entry, an existing `--out`).
- A weather provider failure doesn't fail the run: standard conditions are used and flagged in the manifest.
- The other `ecoroute_energy` sub-CLIs (traces, traffic, energy models) build the training data and models: see the [ML README](../../ml/README.md).

## 3. `ecoroute_route`: route engine

Build: `cd services/engine && cmake --preset release && cmake --build --preset release` → `services/engine/build/release/ecoroute_route`.

**One-shot:**

```sh
ecoroute_route --graph G --energy E --from LAT,LON --to LAT,LON --profile ID
    [--p 0.5] [--max-routes 5] [--max-time-increase 0.1] [--no-cold-start]
    [--config engine.json] [--cache-dir DIR] [--threads N] [--edges] [--no-geometry] [--pretty] [--quiet]
```

Prints one route response (or an error object) and exits 0 on success, 1 on a request or snapshot error, 2 on bad arguments or config.

**Serve:**

```sh
ecoroute_route --serve [--graph G --energy E] [--config engine.json] [--cache-dir DIR] [--quiet]
```

Reads JSON commands line by line from stdin and writes one response line each (protocol in [data_contracts.md](data_contracts.md#the---serve-protocol-json-lines)). With `--graph/--energy` it prepares and activates that pair first (a failure is logged and the process keeps serving).

| Option | Meaning |
|---|---|
| `--config` | engine configuration JSON ([keys](data_contracts.md#engine-configuration-json)) |
| `--cache-dir` | where the CCH order is cached per graph version (overrides the config) |
| `--threads` | customization threads (0 = all) |
| `--edges` / `--no-geometry` | include edge ids / leave out geometry in route responses |
| `--pretty` | indented JSON (one-shot) |
| `--quiet` | no logs on stderr |

**A serve session:**

```text
→ {"cmd":"prepare","id":1,"graph":"data/graphs/ved_extent","energy":"data/energy-snapshots/2026-12-19T08"}
← {"id":1,"ok":true,"result":{"version":"4c5511fcedb0be47","state":"prepared",...}}
→ {"cmd":"activate","id":2,"version":"4c5511fcedb0be47"}
← {"id":2,"ok":true,"result":{"active":"4c5511fcedb0be47","previous":null}}
→ {"cmd":"route","id":3,"from":[-41.699,-123.399],"to":[-41.686,-123.379],"profile":"car_medium_hev","p":0.3,"max_time_increase":0.1}
← {"id":3,"ok":true,"result":{"routes":[...],"constraint":{...},"warnings":[...],...}}
→ {"cmd":"quit"}
← {"ok":true,"result":"bye"}
```

To switch hours: `prepare` the next energy snapshot while the current one serves, then `activate` it; `rollback` returns to the previous one.

## End to end

```sh
# 1. graph (once per map update)
.venv/bin/python -m ecoroute_graph build --osm data/osm/region.osm.pbf --dem-cache data/dem-cache --out data/graphs/region

# 2. energy (once per hour)
.venv/bin/python -m ecoroute_energy run-once --graph data/graphs/region --out data/energy-snapshots/2026-12-19T08 \
    --at 2026-12-19T08:00Z --profiles car_medium_petrol,car_medium_bev --grid-g-per-kwh 400

# 3. route
services/engine/build/release/ecoroute_route --graph data/graphs/region --energy data/energy-snapshots/2026-12-19T08 \
    --from LAT,LON --to LAT,LON --profile car_medium_bev --max-time-increase 0.1 --pretty
```

`400` g/kWh is an example value, not a recommendation: the grid factor is configuration, with no per-country data by design. The paths under `data/` are examples (gitignored). Where snapshots live and who runs steps 1–2 on a schedule is infrastructure, to be decided by the project owner.

The integration test `tests/integration/test_pipeline.py` runs this chain on a synthetic grid (with test-double models) and checks the engine against a Python reference router.
