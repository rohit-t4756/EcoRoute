# EcoRoute: project state summary

Snapshot of branch `updated-prototype` (commit `7cb095c`), written 2026-12-13.
Diagrams are Mermaid UML. They render on GitHub and in VS Code with a Mermaid extension.

---

## 1. What EcoRoute is

EcoRoute is a route planner for Pune. For any origin and destination it returns up to three road routes:

- **fastest**: lowest travel time
- **eco**: lowest energy / CO2e for the selected vehicle
- **selected**: the trade-off set by a slider (`preference` from 0.0 = eco to 1.0 = fastest)

Travel times come from live congestion factors. An ONNX model predicts them every 5 minutes from time of day, road attributes and live weather (Open-Meteo).

## 2. Repository map

| Path | Language | Role |
|---|---|---|
| `services/frontend/` | React + Vite + Mapbox | Map UI, geocoder search, vehicle picker, urgency slider |
| `app/` (`main.py`, `models.py`) | Python / FastAPI | HTTP API gateway: validation, Redis response cache, prefetch, error mapping |
| `services/engine/` | C++17 + RoutingKit | CCH routing engine (`ecoroute_cli`, `ecoroute_preprocess`) |
| `services/engine/gateway/` | Python | gRPC server holding a pool of persistent C++ worker processes; Redis traffic adapter |
| `services/engine/client/` | Python package | `ecoroute_engine_client`: gRPC transport and typed `RoutingClient` |
| `services/engine/scripts/prepare_graph.py` | Python | Exports a PostGIS (or synthetic demo) graph snapshot for the engine |
| `services/ml/` | Python package `ecoroute_ml` | Traffic worker: features, ONNX inference, Redis publication, training |
| `database/init.sql` | SQL | PostGIS schema: `nodes`, `edges`, enums `road_cat`, `road_t` |
| `scripts/database/ingest_map.py` | Python (OSMnx) | Downloads OSM roads around Shivaji Nagar and writes them to PostGIS |
| `docker/Dockerfile`, `docker-compose.yml` | Docker | One build target per service (`api`, `ml`, `ingest`, `routing`) |
| `docs/` | Markdown | Run guide, integration report, owner-action lists, this file |

## 3. Component diagram

```mermaid
flowchart LR
  subgraph Browser
    FE[React frontend<br/>services/frontend]
  end
  subgraph api_container[api]
    API[FastAPI app/main.py]
  end
  subgraph routing_container[routing]
    PG[prepare_graph.py<br/>runs once at start]
    GW[grpc_server.py<br/>Gateway :50051]
    AD[RedisTrafficAdapter]
    W1[ecoroute_cli --serve<br/>worker 1]
    W2[ecoroute_cli --serve<br/>worker N]
  end
  subgraph ml_container[ml_worker]
    ML[ecoroute_ml worker<br/>ONNX model]
  end
  DB[(PostGIS<br/>nodes / edges)]
  R[(Redis)]
  OM[[Open-Meteo API]]
  OSM[[OpenStreetMap / Overpass]]
  ING[map_ingest<br/>profile: ingest]
  VOL[/routing_data volume<br/>/data: graph, traffic, engine.conf/]

  FE -- "POST /api/v1/route" --> API
  API -- "gRPC Route / Health" --> GW
  API -- "route:v2:* cache" --> R
  API -- "/db-status" --> DB
  GW -- "stdin/stdout JSON lines" --> W1
  GW --> W2
  GW --> AD
  AD -- "traffic:latest, traffic:batch:*" --> R
  AD -- "writes traffic/<version>/" --> VOL
  PG -- "reads nodes/edges" --> DB
  PG -- "writes graph + active_graph.json" --> VOL
  ML -- "edge ids + attributes" --> DB
  ML -- "reads active_graph.json" --> VOL
  ML -- "weather" --> OM
  ML -- "publish snapshot" --> R
  ING --> OSM
  ING --> DB
```

## 4. Deployment diagram (docker-compose)

```mermaid
flowchart TB
  subgraph host[Docker host]
    direction TB
    fe["frontend :5173<br/>(build ./app/frontend: stale path, see section 10)"]
    api["api :8000<br/>uvicorn app.main:app"]
    routing["routing :50051 internal<br/>prepare_graph.py && grpc_server.py"]
    ml["ml_worker<br/>python -m ecoroute_ml<br/>metrics :9101 (not published)"]
    db["database :5432<br/>postgis/postgis:15-3.3"]
    redis["redis :6379<br/>redis:7-alpine"]
    ingest["map_ingest (profile: ingest)<br/>run on demand"]
  end
  api -->|depends_on healthy| routing
  api --> db
  api --> redis
  routing --> db
  routing --> redis
  ml --> routing
  ml --> redis
  ingest --> db
  routing -.->|volume routing_data rw| v1[(routing_data)]
  ml -.->|volume routing_data ro| v1
  db -.-> v2[(postgres_data)]
  redis -.-> v3[(redis_data)]
```

Start order is enforced by healthchecks: `database` and `redis` first, then `routing` (healthy once `/data/active_graph.json` exists and port 50051 accepts connections), then `api` and `ml_worker`.

## 5. Startup and graph preparation

```mermaid
sequenceDiagram
  autonumber
  participant C as routing container
  participant P as prepare_graph.py
  participant DB as PostGIS
  participant V as /data volume
  participant G as grpc_server.py
  participant E as ecoroute_cli workers
  participant R as Redis

  C->>P: start
  P->>DB: SELECT nodes, edges
  alt rows exist
    P->>V: write graph snapshot (nodes.csv, edges.csv, metadata.txt)
  else empty and ECOROUTE_ALLOW_DEMO_GRAPH=true
    P->>V: write synthetic demo graph (source=synthetic-demo)
  end
  P->>V: ecoroute_preprocess -> CCH node order
  P->>V: engine.conf + active_graph.json
  C->>G: start gateway
  G->>E: spawn ROUTING_WORKERS processes (1..8): --config engine.conf --serve
  E-->>G: health JSON (graph_version, traffic_version, ready)
  G->>R: build RedisTrafficAdapter (graph dir, edge-id set)
  G->>G: start poll_traffic thread (every 2 s)
  G->>G: listen on :50051 (Route, Health, UpdateTraffic)
```

## 6. Traffic pipeline (ML → Redis → engine)

Every `ML_INTERVAL_SECONDS` (default 300 s):

```mermaid
sequenceDiagram
  autonumber
  participant W as ML worker (MLTrafficBridge)
  participant DB as PostGIS
  participant OM as Open-Meteo
  participant M as ONNX model
  participant R as Redis
  participant A as Gateway.poll_traffic + RedisTrafficAdapter
  participant E as C++ workers

  W->>DB: SELECT id FROM edges (or demo edges.csv)
  W->>DB: road_category, speed_limit per edge
  W->>OM: current rain + temperature (3 tries, backoff, 5-min cache)
  OM-->>W: weather, or defaults 0 mm / 28 °C on failure
  W->>W: build 9-feature matrix (feature_contract, IST time)
  W->>M: predict_batch(features)
  M-->>W: congestion multipliers, clamped to [1, 5]
  W->>R: HSET traffic:batch:<ml-ts-uuid> (pipelined chunks of 2000) + EXPIRE
  W->>R: SET traffic:latest {graph_version, traffic_version, valid_from, valid_until}
  W->>R: PUBLISH traffic.published (no subscriber yet)
  loop every 2 s
    A->>R: GET traffic:latest
    alt new version and graph_version matches
      A->>R: HGETALL traffic:batch:<version>
      A->>A: check full edge coverage, factors finite and in [1,100], validity window
      A->>A: write staging dir, then atomic rename to /data/traffic/<version>/
      A->>E: "update <dir>" to each worker in turn (under update_lock)
      E->>E: rebuild per-profile metrics, CCH customization, swap snapshot atomically
    else same version / other graph
      A-->>A: skip
    end
  end
```

Three things keep this consistent. The pointer is written last, so a reader never sees a half-written batch. The adapter rejects incomplete batches. The engine keeps the previous snapshot if preparation fails.

## 7. Route request (end to end)

```mermaid
sequenceDiagram
  autonumber
  actor U as User
  participant FE as React App
  participant API as FastAPI /api/v1/route
  participant R as Redis
  participant G as gRPC Gateway
  participant E as ecoroute_cli worker

  U->>FE: pick origin/destination (Mapbox geocoder), vehicle, click Find
  FE->>API: POST {start_lon, start_lat, end_lon, end_lat, vehicle_type, optimise_for}
  API->>API: RouteRequest validation (pydantic), preference from optimise_for, round coords to 6 dp
  API->>G: Health
  G->>E: health
  E-->>G: graph_version, traffic_version, ready
  G-->>API: health (+ active_graph.json fields)
  API->>API: payload: profile map, departure rounded to the minute, max_routes=3
  API->>R: GET route:v2:sha256(payload, graph_version, traffic_version)
  alt cache hit
    R-->>API: cached response
  else miss
    API->>G: Route(payload)
    G->>E: round-robin worker: route request (JSON line)
    E->>E: snap coords (k-d tree, max snap distance)<br/>CCH queries for pref 1.0, selected, 0.0<br/>dedupe, evaluate metrics + GeoJSON
    E-->>G: {routes[], graph_version, traffic_version} or {error}
    G-->>API: response
    API->>API: map error codes (NoRoute 404, SnapFailed 422, ...)
    API->>R: SETEX 180 s (only if versions still match)
  end
  API-->>FE: routes JSON
  API--)API: background prefetch: preference ±0.05 (max 12 queued)
  FE->>FE: parseRouteResponse, selectRoutes(urgency), draw layers
```

## 8. Class diagrams

### 8.1 Python services

```mermaid
classDiagram
  class RouteRequest {
    +float start_lon
    +float start_lat
    +float end_lon
    +float end_lat
    +VehicleEnum vehicle_type
    +float preference
    +OptimisationEnum optimise_for
    +normalize()
  }
  class FastAPIApp {
    +get_route(req)
    +health()
    +db_status()
    -engine_route(payload, health)
    -_prefetch(payload, health)
    -_key(payload, health)
  }
  class Gateway {
    +clients: EngineProcess[]
    +adapter: RedisTrafficAdapter
    +health()
    +route()
    +reload()
    +poll_traffic(stop)
  }
  class EngineProcess {
    -_process: Popen
    -_latest_traffic_dir
    +health()
    +route(...)
    +update_traffic(dir)
    +close()
  }
  class RedisTrafficAdapter {
    +graph_version
    +edge_ids
    +prepare_latest() (dir, version)
  }
  class RoutingClient {
    +route()
    +health()
  }
  class MLTrafficBridge {
    +fetch_all_edge_ids()
    +load_edge_attributes(ids)
    +get_current_weather()
    +update_edge_weights(ids) PublishResult
    +run_cycle()
  }
  class Predictor {
    +predict_batch(features)
  }
  class publisher {
    +publish_snapshot(client, values, metadata, ttl)
  }
  class feature_contract {
    +FEATURE_ORDER
    +ROAD_TIER
    +edge_features()
    +feature_rows()
  }
  class ServiceMetrics {
    +cycle(outcome, duration, result)
    +weather_failure()
  }
  FastAPIApp ..> RouteRequest
  FastAPIApp ..> Gateway : gRPC (transport.call)
  RoutingClient ..> Gateway : gRPC (not yet used by app/)
  Gateway "1" o-- "1..8" EngineProcess
  Gateway o-- RedisTrafficAdapter
  MLTrafficBridge --> Predictor
  MLTrafficBridge ..> feature_contract
  MLTrafficBridge ..> publisher
  MLTrafficBridge ..> ServiceMetrics
```

### 8.2 C++ engine (`services/engine/src`)

```mermaid
classDiagram
  class Engine {
    +route(request) Result
    +updateTraffic(dir)
    +prepareTraffic(dir)
    +activateTraffic(version)
    +status()
  }
  class GraphLoader
  class RoadNetwork
  class RoutingGraph {
    CSR arcs
  }
  class Snapper {
    3D k-d tree on unit sphere
  }
  class CchOrder {
    nested-dissection order
  }
  class CchAdapter {
    RoutingKit CCH metric + query
  }
  class SnapshotManager {
    active / staged MetricSnapshot
  }
  class TrafficSnapshot
  class CostModel {
    VehicleProfile: time, energy, CO2e
  }
  class WeightBuilder {
    preference-blended weights
  }
  class Alternatives {
    pref 1.0, selected, 0.0, dedupe
  }
  class RouteEvaluator {
    metrics + GeoJSON
  }
  class OrderCache
  class Configuration
  Engine --> RoadNetwork
  Engine --> RoutingGraph
  Engine --> Snapper
  Engine --> SnapshotManager
  Engine --> Alternatives
  Engine --> Configuration
  GraphLoader ..> RoadNetwork : builds
  RoadNetwork ..> RoutingGraph
  RoutingGraph ..> CchOrder
  CchOrder ..> OrderCache
  SnapshotManager --> TrafficSnapshot
  SnapshotManager --> CostModel
  SnapshotManager --> WeightBuilder
  Alternatives --> CchAdapter
  Alternatives --> RouteEvaluator
  CchAdapter ..> CchOrder : shared topology
```

The CLI (`apps/route_cli.cpp`) wraps `Engine`. In `--serve` mode it reads one JSON command per line on stdin: `route`, `nodes`, `coordinates`, `update`, `prepare`, `activate`, `health`.

## 9. State diagrams

### Traffic snapshot lifecycle in a C++ worker

```mermaid
stateDiagram-v2
  [*] --> FreeFlow : start, no traffic
  FreeFlow --> Preparing : update / prepare dir
  Active --> Preparing : update / prepare newer version
  Preparing --> Active : success (update = prepare+activate)
  Preparing --> Staged : prepare only
  Staged --> Active : activate version
  Preparing --> Active : failure (keep previous)
  Preparing --> FreeFlow : failure, had none
```

### C++ worker process (EngineProcess)

```mermaid
stateDiagram-v2
  [*] --> Stopped
  Stopped --> Running : first call / _start()
  Running --> Running : request served
  Running --> Stopped : timeout or crash (terminate)
  Stopped --> Running : next call restarts, replays last traffic dir
```

## 10. Data contracts at a glance

| Boundary | Contract | Defined in |
|---|---|---|
| Browser → API | `POST /api/v1/route` JSON (`RouteRequest`) | `app/models.py`, `services/frontend/src/api/routeApi.js` |
| API → routing | gRPC generic service, `google.protobuf.Struct` payloads; methods `Route`, `Health`, `UpdateTraffic` | `services/engine/service/gateway.proto`, `client/ecoroute_engine_client/transport.py` |
| Gateway → C++ | One JSON command per line on stdin/stdout | `services/engine/docs/api.md`, `apps/route_cli.cpp` |
| ML → routing | Redis `traffic:batch:<v>` hash, `traffic:latest` pointer, `traffic.published` channel | `services/ml/ecoroute_ml/publisher.py`, `services/engine/docs/api.md` |
| PostGIS → engine | graph snapshot dir (`nodes.csv`, `edges.csv`, `metadata.txt`) | `services/engine/docs/data_contract.md` |
| Model input | 9 features: hour, day_of_week, is_peak_hour, road_type, speed_limit_kmh, lanes, is_oneway, rain_mm, temperature_2m | `services/ml/ecoroute_ml/feature_contract.py` |

## 11. Current state: what works and what is broken

**Works / verified (per `docs/INTEGRATION_REPORT.md` and test suites):**
- C++ engine: 20/20 CTest suites passing, benchmarks on a 75k-node synthetic grid.
- FastAPI → gRPC → C++ on a synthetic graph, all four vehicle profiles, worker recovery.
- ML worker: tests for publication, retry/logging, lifecycle, feature contract and training reproducibility.
- Frontend: unit tests for `routeApi` and `routeSelection`.

**Known gaps (found reading the code):**

1. **The frontend and API disagree on the response format.** `routeApi.js` expects `{ "route": [ { "<value>": LineString }, ... ] }`. The API returns the engine's `{ "routes": [...], graph_version, traffic_version }`. `parseRouteResponse` therefore returns `[]`, and no route is drawn. The frontend also never sends `preference`. The slider only chooses between routes already in memory.
2. **The `frontend` service in compose still builds `./app/frontend`**, which no longer exists. It should build `./services/frontend`. The compose file also doesn't pass `VITE_MAPBOX_TOKEN` (see the agent note at the top of `docker-compose.yml`).
3. **`app/main.py` imports `grpc_transport` through a stale `sys.path` hack** (`routing-engine/integration`). It works inside the Docker image only. A source checkout fails with `ModuleNotFoundError`. The fix is `from ecoroute_engine_client.transport import call` (agent note at the top of the file).
4. **Traffic swap across workers is not atomic.** The gateway sends `update` to each worker in turn, so workers can briefly serve different versions. The engine already supports the two-phase `prepare`/`activate` (ADR 0001), but the gateway doesn't use it.
5. **Nothing subscribes to `traffic.published`.** The gateway polls Redis every 2 s.
6. **The deployed snap radius may still be 1500 m.** The engine default is 250 m (SRS FR-ROUTE-3). Check what `prepare_graph.py` writes to `engine.conf`.
7. **ML metrics port 9101 is not exposed** in compose.
8. **Real-road routing has no turn restrictions or legal access modelling.** Emission figures are uncalibrated. The engine attaches caveats saying so.
9. **`AnalyticsCard` shows placeholder zeros.** The engine's per-route physical metrics (time, energy, CO2e) are not wired into the UI yet.
10. **`map_ingest` mounts `redis_data:/data`**, which looks unintended.

Items 2–7 are already listed in `docs/owner-actions/2026-12-10T002255+0530_owner-actions.md` and in the agent notes. Items 1, 9 and 10 are new in this summary.
