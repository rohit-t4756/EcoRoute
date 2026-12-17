# Redesign decisions (2026-12-13)

## D1. Graph source: OSM extracts directly
The graph builder reads any OpenStreetMap extract and adds a global DEM. PostGIS remains the owner's store; a PostGIS adapter may come later, after the infrastructure discussion.

## D2. Real data: VED / eVED
Real 1 Hz speed traces and measured fuel/energy from 383 light-duty vehicles (Apache-2.0). They drive the generator's inputs and serve as held-out "vs reality" validation. Classes not covered by VED are labelled `physics-only, unvalidated`.

## D3. Keep RoutingKit
The CCH library stays as a third-party submodule. All EcoRoute engine code is rewritten from scratch.

## D4. Local-only backup
Archive branch and tag `archive/pre-rewrite-2026-12-13`, plus a git bundle and a copy of the untracked files in `~/Projects/EcoRoute-backups/2026-12-13/`. Nothing is pushed.

## D5. Energy model method
1. A physics backbone with parameters per vehicle class.
2. Synthetic inputs built from real speed traces, never idealized drive cycles.
3. An ML residual (measured − physics) trained on real data only.
4. Real measurements held out; "vs generator" and "vs reality" accuracy reported separately.
5. Without real data, the ML is called a surrogate and used only if compute speed requires it; otherwise the generator is used directly.

## D6. Router objective
- Keep per-edge time and energy separate; derive CO2 from energy.
- Weighted sum w = t + λ·CO2, with λ derived from the slider p and per-profile reference scales.
- A constraint form ("at most x% slower").
- A route spectrum from lowest-impact to fastest, using pre-customized CCH levels.
- An uncertainty-aware "eco" label based on the uncertainty of the *difference* between routes.

## D7. Global scope
No city, country or locale ties in code, data or defaults. Country-specific factors (fleets, emission standards, grid factors) are deliberately ignored. Electricity uses one configurable grid factor.

## D8. After Phase 7 (2026-12-16)
1. **Repeated cycles:** `run-once` stays a one-shot CLI for now. There's no scheduler, publication or metrics endpoint; that waits for the infrastructure discussion.
2. **Snapshot size:** energy snapshots stay as they are: float32 and all profiles, about 1.4 GB per 1 M edges.
3. **Weather:** the free Open-Meteo API is used. Production is non-commercial, so the free plan's terms are met.
4. **Turn-into-edge feature:** not built now. It's pinned as MOD-1 in `docs/ideas_backlog.md`, the single place for ideas and deferred work.

## D9. Phase 8 engine formulation (2026-12-17)
1. **Turn-delta shift:** an exact reformulation of "head edge + turn delta". Each edge's cheapest outgoing turn delta moves into the edge's own cost, and the arc keeps delta − that minimum ≥ 0. This is needed because the delta belongs to the in-edge: priced on the arc, it made 2.6k (petrol) to 26k (HEV) arcs negative on the VED graph, which no elevation potential can fix.
2. **Johnson pass after the elevation potential:** the plan said "anything still negative is clamped". Instead, an exact per-node potential (SPFA) removes what κ·z leaves negative. Clamping remains only for negative cycles, which are detected quickly and returned as a warning.
3. **Turn energy floor in the energy snapshot:** `run-once` clips turn energy deltas at 0. Raw deltas held only braking (MOD-1), were often net credits, and produced negative-energy loops (u-turns at both ends of a short edge) that broke shortest paths. A turn is never a net energy credit, so the floor is physically safe. The cost: most turns now carry zero energy until MOD-1. With the floor, clamping on the VED graph is 0 for petrol, HEV and BEV.
4. **Module boundary only:** the engine is the `ecoroute_route` CLI (one-shot, and `--serve` JSON lines with prepare/activate/rollback). Process model, transport and swap orchestration are infrastructure and wait for the discussion with the user (plan Phase 10).

## Working rules
- **Infrastructure belongs to the user** (databases, transport, services, scheduling, deployment, observability). Agents build modules only (libraries plus CLIs with file inputs and outputs). Every infrastructure or architecture step is discussed with the user before implementing; the user asked to be reminded of this.
- **Owner files** (`app/main.py`, `app/models.py`, `database/`, `scripts/database/ingest_map.py`, `docker-compose.yml`): ask permission when a change is blocked by them. Adding API routes is allowed; removing or changing anything needs permission.
- **The gRPC contract** isn't owner code and may be redesigned during the infrastructure discussion.
- **No profile aliases** that hide information. The API may stay non-functional during module work.
- **Every external data source** is recorded in `docs/data_sources.md`.
- **Tests that download data** use seeded-random locales worldwide.
- **Ideas and deferred work** go into `docs/ideas_backlog.md`, not into scattered lists.
