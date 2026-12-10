# ecoroute-engine-client

The Python interface to the routing engine. Callers depend on this package only,
not on the gateway, the C++ CLI line protocol or the wire transport.

```
pip install ./services/engine/client      # or: pip install -e for development
```

```python
from ecoroute_engine_client import RoutingClient, RoutingError, RoutingUnavailable

engine = RoutingClient("routing:50051", timeout=65)     # one per process; thread-safe
engine.health()        # {"ready": True, "graph_version": ..., "traffic_version": ..., "worker_count": ...}
engine.route(origin=(18.513, 73.844), destination=(18.537, 73.868),
             vehicle_profile_id="petrol_demo", preference=0.5, max_routes=3)
engine.close()
```

| Call | Returns | Raises |
|---|---|---|
| `health()` | readiness, graph and traffic versions, worker count | `RoutingUnavailable` |
| `route(origin, destination, vehicle_profile_id, preference, departure_time_unix_seconds=None, max_routes=3)` | engine route JSON (`routes`, `graph_version`, `traffic_version`) | `RoutingError` (engine error `code`), `RoutingUnavailable`, `ValueError` for bad arguments |
| `update_traffic(directory)` | loaded traffic version (operator use) | `RoutingUnavailable` |

- `preference`: 0 = fastest, 1 = lowest emissions.
- Engine error codes (`NoRoute`, `SnapFailed`, `OutOfCoverage`, `InvalidArgument`,
  `UnsupportedProfile`, `InvalidTrafficSnapshot`, `DeadlineExceeded`, ...) and the
  response fields are documented in [../docs/api.md](../docs/api.md).
- Mapping those codes to HTTP statuses is the API layer's job, not this package's.

Tests: `pytest services/engine/client/tests` (in-process gRPC server; no C++ build needed).
