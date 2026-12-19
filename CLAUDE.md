# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

EcoRoute plans road routes **anywhere in the world**. Nothing may be tied to a city or country. For a trip and a vehicle profile it returns a spectrum of routes, from the lowest-emission option to the fastest one.

**Rewrite** on branch `rewrite/eco-energy-router`: the ML daemon and the C++ engine were rebuilt from scratch as file-based modules (plan `docs/redesign/plan.md`, decisions `docs/redesign/decisions.md`, handoff state `docs/redesign/progress.md`). Phases 1–9 are done; the service layer around them waits for the infrastructure discussion with the user. The old implementation is at tag `archive/pre-rewrite-2026-12-13`, with historical docs in `docs/archive/2026-12-13/`.

## Architecture

Three modules hand over immutable, checksummed snapshot directories: graph snapshot (`ecoroute.graph/1`) → energy snapshot (`ecoroute.energy/1`, one per hour) → route engine. Read `services/engine/docs/` first: `architecture.md` (data flow, engine internals, what's outside the modules), `data_contracts.md` (formats, config, `--serve` protocol and response schema), `cli.md` (all three CLIs, end to end).

- `services/engine/graph_builder` (Python `ecoroute_graph`): OSM extract + Copernicus DEM → immutable graph snapshot directory.
- `services/ml` (Python `ecoroute_energy`): vehicle profiles, physics generator (geography, weather, thermodynamics), real traces (VED), traffic-state model, energy surrogate and residual, evaluation, and `run-once` → immutable energy snapshot directory.
- `services/engine` (C++17 on RoutingKit, `third_party/RoutingKit` submodule): turn-expanded CCH, route spectrum, constraint mode, uncertainty-aware eco labels, `--serve` JSON-lines CLI with prepare/activate.

Method rules:
- Physics backbone; synthetic data only from **real** speed traces.
- ML residual trained on real data; report "vs generator" and "vs reality" separately.
- ML without real data is a "surrogate".
- Classes without real validation are labelled `physics-only, unvalidated`.

## Commands

- Python: local venv at `.venv` (`.venv/bin/python -m pytest`). Module test paths are added to `pytest.ini` as modules land.
- Integration (Phase 9): `tests/integration` runs graph builder → run-once → `ecoroute_route --serve` against a Python reference router; it needs the release engine binary (it skips otherwise). `-m network` adds the worldwide-locale variant (set `ECOROUTE_OVERPASS_URL` to the mail.ru instance if overpass-api.de fails).
- C++: `cd services/engine && cmake --preset release && cmake --build --preset release && ctest --preset release`. The `debug` preset builds with AddressSanitizer + UBSan (run `build/debug/ecoroute_tests`). Method: `services/engine/README.md`; protocol: `services/engine/docs/data_contracts.md`.
- Frontend (`services/frontend`): `npm test`, `npm run lint`, `npm run build`. Node isn't installed on this machine.

## Rules

- **Infrastructure is the user's domain**: databases, message transport, services/gateway/gRPC server, scheduling, Docker/compose, observability. Build modules only (libraries + CLIs with file inputs and outputs). **Discuss every infrastructural or architectural step with the user before implementing, and remind them they asked for this.**
- **Owner files** (`app/main.py`, `app/models.py`, `database/`, `scripts/database/ingest_map.py`, `docker-compose.yml`): ask permission before editing; otherwise use an `# --- agent: ... ---` note block plus `docs/owner-actions/`. Adding an API route is allowed; removing or changing anything needs permission. The gRPC contract may be redesigned.
- Record every external data source in `docs/data_sources.md`.
- Record ideas, deferred work and open verifications in `docs/ideas_backlog.md` (one place, by area; don't start separate lists).
- Tests that download data use seeded-random locales worldwide.
- Commit locally per phase; never push. Commit through the `commit` skill (`.claude/skills/commit`, Conventional Commits; confirm the message first).
- Ask before every task whether to use the PTDR agent workflow (`.claude/skills/ptdr`: `tester` → parallel `coder` worktrees → `verifier`, agents in `.claude/agents/`).
- `.gitignore` and `.claude/` are git-ignored (local only); don't add them back to the index.

## Known state

`docker/Dockerfile` and `requirements/*.txt` still reference the deleted modules, so 2 tests in `tests/test_build_files.py` fail. That's intentional until the infrastructure discussion. The open owner items are in `docs/owner-actions/` (latest: `2026-12-19_owner-actions.md`).
