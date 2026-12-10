# Public API and integration status

Include ecoroute/engine.hpp and link ecoroute_core. Engine::create(options) loads
the graph, profiles and initial traffic; route(request) resolves coordinates;
routeNodes(source,target,request) accepts external uint64 node IDs.
updateTraffic(directory) atomically publishes a complete validated bundle.
prepareTraffic(directory) and activateTraffic(version) split that into two
phases for multi-worker consistency (see "Two-phase traffic swap" below).
status() returns initialization/version information; readiness does not mean
traffic is valid for every requested departure. Route/status/update calls may
overlap. Do not move or destroy an engine during calls.

Requests require vehicle_profile_id, departure_time_unix_seconds and an exact
urgency_preference in [0,1]. max_routes is 1..3, default 3. Detour ratio/seconds
are advisory; essential routes are retained and flagged. max_routes was changed
from the unused skeleton default 5 to match the product contract.

## Executable and Python bridge

CLI accepts --config, --source/--target or four coordinate options, --vehicle,
--preference, --departure, optional --max-routes and detour thresholds. Success
prints JSON with exit 0; failure prints {schema_version:1,error:{code,message}}
with exit 2. --health checks initialization. --help prints usage.

--serve retains one engine and accepts one whitespace-delimited command per
line, with C++ double-quoted string escaping. Responses are one JSON line. Input
is capped at 64 KiB; EOF or quit shuts down. Commands:

```text
health
nodes 1 4 "petrol_demo" 0.5 1800000000 3 0.25 600
coordinates 40 -74 40.01 -73.99 "petrol_demo" 0.5 1800000000 3 0.25 600
update "absolute/path/to/new/traffic"
prepare "absolute/path/to/new/traffic"
activate "traffic-version"
quit
```

health, update, prepare and activate reply with the status JSON or an error
JSON. Status JSON fields: schema_version, ready, graph_version,
traffic_version, staged_traffic_version (added; empty string when nothing is
staged), message.

### Objective warm-up

Every snapshot load (create, `update`, `prepare`) customizes the CCH objectives
for `warm_up_preferences` (default `0,0.5,1`) for every vehicle profile before
the snapshot becomes visible (SRS NFR-PERF-2). Queries at those preferences
then pay no customization: the first query after an update drops from
~310 ms to ~1 ms on the synthetic 75k-arc benchmark (docs/benchmarks.md).
Warmed objectives are pinned outside the `max_cached_objectives` LRU cap. If
warm-up fails, the load fails and the previous snapshot stays active. An
empty `warm_up_preferences=` disables it.

### Alternative-route sampling (opt-in)

`alternative_strategy=fixed` (default) queries exactly 1.0, the selected
preference and 0.0, and its output is unchanged (tests/golden/).
`alternative_strategy=adaptive` also queries 0.5 and then bisects the adjacent
pair of sampled preferences whose routes differ most in normalized
(time, CO2e). It stops at `adaptive_samples` distinct preferences (5..7) or
when no interval can usefully be split. Intervals whose endpoints return the
same path are skipped, because under the linear objective that path is optimal
throughout. Extra routes (not fastest/selected/lowest-emission) must pass the
existing detour bound and must not be strictly Pareto-dominated in
(time, CO2e). Exact ties are not dominance. An extra is also dropped if the
Jaccard similarity of its arc set with a route already kept exceeds
`alternative_max_jaccard`. The three essential roles are never dropped. The
response shape and the 1..3 route cap are unchanged. Change Plan F2.2 gives no
thresholds, so the defaults (5 samples, 0.8) are untuned placeholders.
Measured cost: docs/benchmarks.md.

### Two-phase traffic swap (additive)

`update` is unchanged. `prepare` and `activate` were added so a coordinator
can move every worker to snapshot N+1 together (SRS FR-TRAF-3, Change Plan
S7.4; ADR docs/adr/0001-two-phase-traffic-swap.md):

1. `prepare "<dir>"` loads and validates the snapshot and builds per-profile
   metrics into a single staged slot. Queries keep using the active snapshot.
   On failure the active snapshot and any previously staged snapshot are kept,
   and the error JSON is returned. A later successful prepare replaces the
   staged snapshot.
2. After every worker prepared successfully, `activate "<version>"` publishes
   the staged snapshot if its traffic_version equals `<version>`. If nothing
   is staged or the versions differ, it returns error code `VersionMismatch`
   and changes nothing. Activation re-applies the update rules against the
   snapshot active at that moment (a newer validity start is required).
3. If any worker fails to prepare, the coordinator does not activate. All
   workers stay on the old version, and the next prepare replaces the stale
   staged slot.

The repository's Python coordinator (integration/grpc_server.py) still uses
`update`. Switching it to prepare/activate is integration work outside the
engine.

Use integration/engine_client.py rather than formatting commands in a backend.
It uses subprocess argument arrays without a shell, serializes requests, parses
JSON, and terminates timed-out workers before accepting another response.
Multiple workers can provide process parallelism at a memory cost. A worker
timeout restarts with the configured initial traffic; the backend must publish
its intended current snapshot again. No HTTP traffic-update endpoint is exposed.

Optional FastAPI example:
```powershell
$env:ECOROUTE_EXECUTABLE='absolute/path/to/ecoroute_cli.exe'
$env:ECOROUTE_CONFIG='absolute/path/to/engine.conf'
python -m uvicorn integration.fastapi_app:app --host 127.0.0.1 --port 8000
```

Requires FastAPI/Pydantic 2/Uvicorn; these packages were unavailable and the HTTP
example is NOT RUN. The standard-library Python client is tested against C++.
POST /api/v1/route body:
```json
{"source_node_id":"1","target_node_id":"4","vehicle_profile_id":"petrol_demo","preference":0.5,"departure_time_unix_seconds":1800000000}
```

Coordinates in this request are [latitude,longitude]. Returned GeoJSON geometry
and snapped positions are [longitude,latitude]. Segment IDs are decimal JSON
strings. Each route includes roles, matching_preferences, metrics, geometry,
approximation/detour flags and comparison deltas. A path can carry several
roles. Source=self returns a Point and zero metrics. recommended_route_id names
the exact selected route and is scoped to that response.

Coordinate requests snap each endpoint to the nearest eligible node within
`max_snap_distance_meters` (default 250 m, SRS FR-ROUTE-3); farther points fail
with `SnapFailed`. `origin_snap_distance_meters` and
`destination_snap_distance_meters` report the distances actually used.

objective_scores associate integer_cost with its own preference/scale/error
bound. They are diagnostics. Display duration_seconds, distance_meters,
fuel_milliliters, electricity_wh and co2e_grams as the physical quantities.
The slider uses exact IEEE double values, not fuzzy bucket matches. Debounce
frontend requests or send on slider release.

Error categories distinguish InvalidArgument, UnsupportedProfile, SnapFailed,
NoRoute, InvalidGraph/Metric/TrafficSnapshot, VersionMismatch, FileError,
ResourceExhausted and Unavailable/InternalError. CCH range overflow is not
NoRoute. FastAPI maps user errors to 422, NoRoute to 404, worker deadlines to
504 and other engine availability failures to 503.

## Transport and cache decisions

gRPC was an empty placeholder, not an established functioning transport.
service/routing.proto is a proposed typed schema retained for teammate review;
no generated bindings/server/client or live gRPC claim is made. The local worker
is the implemented interim transport. Agree on deployment and deadline semantics
before introducing a gRPC dependency.

The core bounded caches are version-safe by immutable snapshot identity.
A future Redis route key must include graph and traffic versions, normalized
endpoint/snapping policy, exact preference encoding (e.g. float.hex), departure
context, vehicle/profile configuration version, model/objective versions and
route/detour limits. Use a canonical payload hash, not concatenated ambiguous
strings. TTL must not exceed traffic validity and producers must never reuse
versions. Keep weather/timezone context in the prediction version. Store route
responses only after confirming their returned versions. The C++ engine does
not connect to Redis. Independent expiring edge_weight:<id> keys cannot
establish snapshot consistency, and the ML worker no longer writes them.

## Redis traffic snapshot contract (ML worker -> integration adapter)

Producer: app/ml_service.py (`publish_snapshot`). Consumer:
integration/redis_traffic_adapter.py, which turns a snapshot into a traffic
directory for `update`/`prepare`. Keys are unchanged; the Pub/Sub event is
additive.

| Key / channel | Type | Content |
|---|---|---|
| `traffic:batch:<traffic_version>` | hash, TTL = snapshot TTL | edge_id -> travel-time multiplier (decimal string, [1, 5]) for every edge |
| `traffic:latest` | string, same TTL | JSON `{"graph_version","traffic_version","valid_from_unix_seconds","valid_until_unix_seconds"}` |
| `traffic.published` | Pub/Sub channel | the same JSON as `traffic:latest`, published after it is set |

Write order per cycle:
1. `HSET` the hash in batches of 2,000 fields, then `EXPIRE` it, all in one
   non-transactional pipeline (no MULTI/EXEC).
2. `SET traffic:latest` (written only after step 1 succeeds).
3. `PUBLISH traffic.published`.

If step 1 fails, the pointer still names the previous complete hash; the
partial hash is never referenced and expires. Readers must always resolve
`traffic:latest` first and then read the hash it names. Subscribers should
treat the event as a hint and still verify the hash (the adapter checks that
it covers every edge). Pub/Sub is fire-and-forget, so a subscriber that misses
an event should fall back to reading `traffic:latest`. The legacy
`edge_weight:<id>` keys are no longer written.
At 75,996 edges this is 41 write commands per cycle, down from 76,038 inside
one MULTI/EXEC (counted on fakeredis, tests/ml/test_traffic_publish.py).