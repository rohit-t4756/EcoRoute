# Owner actions: 2026-12-13 (branch `rewrite/eco-energy-router`)

The ML daemon and the C++ engine were deleted for a from-scratch rewrite (`docs/redesign/plan.md`). The old list is archived at `docs/archive/2026-12-13/2026-12-10T002255+0530_owner-actions.md`. Its engine- and ML-specific items (snap radius, Redis keys, retraining, benchmarks, two-phase swap) no longer apply.

## A. Decisions you were asked about (resolved 2026-12-14)

1. **`scripts/database/ingest_map.py`: done, with your approval.** The fixed one-city boundary relation, the 300–330 km² area check and the city default address are gone. The script now geocodes `INGEST_ADDRESS` (any place worldwide) and exits if it's unset. It writes the OSM `highway` class instead of the old category enum.
2. **`docker-compose.yml`: done, with your approval.** The `INGEST_ADDRESS` default is now empty. The `routing` and `ml_worker` services still build from deleted sources (see C).
3. **`app/main.py`: left as is, by your decision,** until the routing service is redesigned (C). The API stays non-functional until then.
4. **`database/init.sql`: replaced, by your decision.** The old schema is kept as `database/init.sql.bak`; it isn't mounted into the database container, since compose mounts only `init.sql`. The new schema drops the country-specific `road_cat` enum, and `edges.highway varchar(32)` holds the OSM class. Existing volumes keep the old schema until `postgres_data` is recreated.
5. **`.ingest_temp.py`: deleted, by your decision** (Rujul's wrapper).

## B. Still open from before

- `docker-compose.yml` frontend: `build: ./app/frontend` → `./services/frontend`, and pass `VITE_MAPBOX_TOKEN` / `VITE_API_URL`.
- Rotate the Mapbox token; the old one is still in git history.
- The frontend expects `{route: [...]}` but the API returned `{routes: [...]}`. The new engine returns a route spectrum, so choose the new HTTP response shape during the infrastructure discussion. Only `services/frontend/src/api/routeApi.js` changes on the frontend side.
- Show each route's model-validation status next to emissions values. The new engine reports `validation_status` per vehicle profile.

## C. Infrastructure decisions (agenda for the discussion; you asked to decide these yourself)

Related infrastructure ideas from your planning notes and earlier docs are collected as INF-1…9 in `docs/ideas_backlog.md`. Decided on 2026-12-16 (D8): `run-once` stays a one-shot CLI for now (item 2), the snapshot size is accepted, and the free Open-Meteo API is used (non-commercial).

`docker/Dockerfile` targets `api`, `ml` and `routing`, and `requirements/{ml,ml-train,routing}.txt`, still reference the deleted modules. `tests/test_build_files.py` has 2 failing tests because of this. Left unchanged on purpose. To be settled at the checkpoint:
1. How energy snapshots move from the daemon to the engine, and whether pub/sub is needed.
2. Daemon scheduling.
3. The routing service (gRPC contract redesign, gateway, worker pool, two-phase swap coordination).
4. API changes (new profile IDs, route spectrum, `max_time_increase`).
5. The role of PostGIS.
6. Route caching.
7. Docker images and compose.
8. Observability.
