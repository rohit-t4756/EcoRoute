# ADR 0001: Two-phase traffic swap (prepare/activate)

Status: accepted (engine side) · Date: 2026-12-09

## Context
Routing workers receive traffic through `update "<dir>"`, which loads,
prepares and publishes the snapshot in one step. With several workers updated
one after another, worker 1 can serve version N+1 while worker 2 still serves
N (Architect's Thoughts, "The race being fixed"). SRS FR-TRAF-3 requires a
prepare-then-activate barrier: "a failed prepare MUST leave every worker on
the old version". Change Plan S7.4 asks for a `prepare`/`activate` command pair
and notes that this is a contract change.

## Decision
- Add `Engine::prepareTraffic(dir)` and `Engine::activateTraffic(version)`,
  plus serve-mode commands `prepare "<dir>"` and `activate "<version>"`.
- One staged slot per engine. Prepare does all the expensive work (load,
  validation, per-profile metrics). Activate is an atomic pointer swap under
  the existing publication mutex, after re-checking the version rules.
- Activate requires the exact staged version (`VersionMismatch` otherwise), so
  a coordinator cannot activate a snapshot a worker did not prepare.
- The change is additive only: `update` and every existing JSON field are
  unchanged. The status JSON gains `staged_traffic_version`.

## Consequences
- During a swap a worker holds the active and staged bundles at once, so
  peak metric memory doubles for that window. `update` already did this
  briefly during preparation.
- Warm-up of common objectives can run during prepare (NFR-PERF-2), keeping
  activation cheap.
- The engine provides the barrier primitive only. The coordinator in
  integration/ (owned elsewhere) must call prepare on all workers, then
  activate on all workers, and skip activation if any prepare fails.
- Tests: tests/test_traffic_swap.cpp, tests/test_cli_traffic_swap.py.
