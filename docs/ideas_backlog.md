# Ideas and deferred work

This file is the single place for improvement ideas, deferred work and open verifications. They were collected on 2026-12-16 from the module READMEs, model cards, `docs/redesign/`, `docs/data_sources.md`, `docs/owner-actions/` and `docs/EcoRoute_Plan/`. Other docs now link here instead of keeping their own lists. Add new ideas here.

Nothing here is scheduled. An entry moves into `docs/redesign/plan.md` (or a later plan) only when the user picks it.

**Status:** `pinned` = the user asked to keep it on record · `open` = not started · `verify` = a fact to confirm · `infra` = infrastructure, the user's domain (discuss before any work).

## Summary

| ID | Idea | Area | Status |
|---|---|---|---|
| [MOD-1](#mod-1-turn-into-the-edge-feature) | Turn-into-the-edge feature, so turn deltas carry the re-acceleration cost | Traffic + energy models | **pinned** |
| [MOD-2](#mod-2-explain-the-5--serving-bias) | Explain the −5 % serving-path energy bias | Energy models | open |
| [MOD-3](#mod-3-chain-level-residual) | Chain-level residual target | Energy models | open |
| [MOD-4](#mod-4-grade-profile-within-an-edge) | Grade profile within an edge | Graph + physics | open |
| [MOD-5](#mod-5-willans-intercept-that-rises-with-engine-speed) | Willans intercept that rises with engine speed | Physics | open |
| [MOD-6](#mod-6-recalibrate-the-coolant-warm-up-model) | Recalibrate the coolant warm-up model | Physics | open |
| [MOD-7](#mod-7-hev-transient-cabin-warm-up) | HEV transient cabin warm-up | Physics | open |
| [MOD-8](#mod-8-model-year-technology-tiers-and-transmission-models) | Model-year technology tiers and transmission models | Profiles + physics | open |
| [MOD-9](#mod-9-vehicle-class-dependent-travel-time) | Vehicle-class-dependent travel time | Traffic model | open |
| [MOD-10](#mod-10-holidays-and-events) | Holidays and events in the traffic model | Traffic model | open |
| [MOD-11](#mod-11-live-traffic-feed) | Live traffic feed behind `TrafficProvider` | Traffic | open (+ infra) |
| [MOD-12](#mod-12-direct-generator-with-pke-and-speed-spread) | Direct generator with PKE and speed spread | Energy models | open, only if needed |
| [DAT-1](#dat-1-more-ev-data-for-bev-validation) | More EV data for BEV validation (eVED etc.) | Data + validation | open |
| [DAT-2](#dat-2-sourced-heavy-vehicle-and-two-wheeler-parameters) | Sourced heavy-vehicle and two-wheeler parameters | Profiles | open |
| [DAT-3](#dat-3-fastsim-cross-check-of-class-defaults) | FASTSim cross-check of class defaults | Profiles | open |
| [DAT-4](#dat-4-lpg-co2-factor) | LPG CO2 factor | Fuels | open (needs a file from the user) |
| [DAT-5](#dat-5-sourced-maxspeed-defaults) | Sourced maxspeed defaults | Graph builder | open |
| [DAT-6](#dat-6-verify-the-coastdown-reference-air-density) | Verify the coastdown reference air density | Profiles | verify |
| [PRD-1](#prd-1-per-user-vehicle-profiles) | Per-user vehicle profiles | Product | open (+ infra) |
| [PRD-2](#prd-2-show-validation-status-next-to-emissions) | Show validation status next to emissions | Product / frontend | open (owner action) |
| [ENG-1](#eng-1-concurrent-queries-in-one-process) | Concurrent queries in one engine process | Engine | open |
| [ENG-2](#eng-2-customized-level-memory-at-scale) | Customized-level memory at scale (which profiles and levels to keep) | Engine | open |
| [ENG-3](#eng-3-correlated-edge-errors-in-route-ranges) | Correlated edge errors in route ranges and the eco label | Engine + validation | verify |
| [ENG-4](#eng-4-end-to-end-run-with-the-trained-models) | End-to-end run with the trained models through the run-once CLI | Engine + ML | open |
| [INF-1…9](#infrastructure-ideas-the-users-domain) | Snapshot transport, scheduling, regional engines, live road events, caching, observability, deployment, PostGIS, routing service | Infrastructure | infra |

---

## Traffic and energy models

### MOD-1. Turn-into-the-edge feature
**Status:** pinned by the user on 2026-12-16 (Phase 7, decision 4). Not to be done now.

- **Problem:**
  - The traffic model (Phase 5) and the energy surrogate (Phase 6) know only the turn *out of* an edge. So an energy snapshot's turn delta holds only the in-edge part: braking for the turn, which is often slightly negative energy.
  - The re-acceleration after the turn falls on the next edge. There it's averaged over all ways of arriving, so **the energy cost of turns is understated.** Routes with many turns look slightly better than they are.
  - **Update 2026-12-17 (Phase 8, D9):** raw deltas were often net *credits*, and they created negative-energy loops that broke shortest paths (for example u-turns at both ends of a 14.5 m edge). `run-once` now clips turn energy deltas at 0 (counted per channel as `turns_clipped_negative_delta`). On the VED graph about 70 % of non-straight turn deltas were clipped, so most turns now carry **zero** energy cost. This makes the gap MOD-1 closes larger and more visible, but it no longer breaks routing.
  - Time deltas have the same structure, but their sign is right (a left turn adds about 0.9 s on the in-edge).
- **Idea:**
  - Add `turn_in` (the turn class taken *into* the edge) as a categorical feature. In training data it comes from the previous traversal of the same matched chain, the mirror of how `turn_out` is found (`traffic/descriptors.py`, `chain_links`).
  - At serving, a turn's delta = in-edge part (that `turn_out` vs straight) + out-edge part (that `turn_in` vs straight).
  - The energy snapshot format doesn't change: `turn_*_delta` simply gains the out-edge part. Phase 8 isn't blocked.
- **Work:**
  1. Traffic dataset + features.
  2. Generator set + surrogate features.
  3. Retrain both. The data already exists locally: about 20 min of compute plus the evaluation, about 15 min.
  4. Regenerate `energy_validation.json`.
  5. `run-once`: compute the out-edge part per turn.
- **Gate:** adopt only if the holdout travel-time bias and the energy chain nMAE don't get worse (same holdout and bootstrap as Phase 5/6). Chain starts have an unknown `turn_in`, as chain ends have an unknown `turn_out` today.
- **After MOD-1:** recheck how many turn deltas the floor still clips (`turns_clipped_negative_delta`). The full in + out delta should be ≥ 0 almost everywhere, so the floor becomes a safety net.
- **Sources:**
  - `services/ml/README.md`, "Energy snapshot", Known limits;
  - `services/ml/model_cards/traffic.md` ("the turn into it is not a feature");
  - the energy snapshot manifest, `conventions.turn_energy_limitation`.

### MOD-2. Explain the −5 % serving bias
- **Problem:** on held-out vehicles the surrogate reads about 5 % low for petrol and HEV, while calibrated physics on the recorded trace is unbiased. The loss happens in the traffic → energy step and isn't explained. It's carried by σ_sys for now.
- **Idea:** decompose the bias by speed band, road class and stop count. Check whether the generator's sampled weather and profile ranges, or the missing speed fluctuations, explain it. Fix that, or recalibrate.
- **Source:** `services/ml/model_cards/energy.md`, finding 4.

### MOD-3. Chain-level residual
- **Problem:** the per-traversal residual was rejected for every group. Its top features were grade and climb: it learned DEM grade noise, which cancels over a chain.
- **Idea:** use a residual whose target is the measured/physics ratio summed over a matched chain (or a fixed-length window), so per-edge grade noise can't be learned.
- **Source:** `services/ml/model_cards/energy.md`, finding 5.

### MOD-4. Grade profile within an edge
- **Problem:** physics uses each edge's mean grade. On long edges with a crest, the climb and descent cancel in the mean, but not in the energy (braking losses).
- **Idea:** store a coarse grade profile per edge in the graph snapshot (the builder already resamples every 15 m), or use climb up/down in the physics. Do this together with DEM-noise smoothing on short edges.
- **Source:** `services/ml/README.md`, "Not done yet".

### MOD-5. Willans intercept that rises with engine speed
- **Problem:** the idle/friction term is constant. The calibration fits an *effective* 5.4 kW/L (petrol), well above true idle.
- **Idea:** make friction a function of engine speed. That needs a gear/engine-speed model (see MOD-8).
- **Source:** `services/ml/README.md`, "Not done yet".

### MOD-6. Recalibrate the coolant warm-up model
- **Problem:** the thermal ODE warms up in 15–50 min, while VED shows the trip-start excess ends after about 4 min. Phase 7 therefore uses the measured excess and only the model's ratio between vehicles.
- **Idea:** fit the ODE's heat capacity and heat-fraction parameters to the measured excess-vs-time curve. Unvalidated profiles would then get a physical warm-up rather than a scaled petrol curve.
- **Source:** `services/ml/model_cards/energy.md`, finding 8; `energy/coldstart.py`.

### MOD-7. HEV transient cabin warm-up
- **Problem:** HEV cabin heating assumes a warm engine, so there's no transient heating penalty in cold weather.
- **Source:** `services/ml/README.md`, "Not done yet".

### MOD-8. Model-year technology tiers and transmission models
- **Problem:** the plan's Phase 3 lists model year (mapped to a technology tier) and transmission as profile parameters. Neither is implemented.
- **Source:** `docs/redesign/plan.md` (Phase 3); `services/ml/README.md`, "Not done yet".

### MOD-9. Vehicle-class-dependent travel time
- **Problem:** travel time comes from a vehicle-independent traffic model (light-duty VED cars), so trucks, buses and two-wheelers get car speeds. Truck speed limits in particular aren't applied.
- **Idea:** cap speeds per class (OSM `maxspeed:hgv`, class limits). Needs per-class time arrays in the snapshot, which is a format change.
- **Source:** `services/ml/README.md`, "Energy snapshot", Known limits.

### MOD-10. Holidays and events
- **Problem:** hour-of-week patterns ignore public holidays and events.
- **Note:** a country-agnostic source is needed (decision D7: no per-country data).
- **Source:** `services/ml/model_cards/traffic.md`, limits.

### MOD-11. Live traffic feed
- **Idea:** implement `TrafficProvider` (`traffic/model.py`) on a live feed, using observed speeds where they exist and the model elsewhere.
- **Note:** the feed itself and its transport are infrastructure (INF).
- **Source:** `services/ml/README.md` (Traffic-state model).

### MOD-12. Direct generator with PKE and speed spread
- **Only if** the direct-generator serving path is ever needed again, for example if the compute budget changes.
- **Problem:** it's biased about −15 % because its synthesized traces lack real speed fluctuations.
- **Idea:** drive the synthesizer with the predicted positive kinetic energy and speed spread.
- **Source:** `services/ml/model_cards/energy.md`, finding 2.

## Data and validation

### DAT-1. More EV data for BEV validation
- **Problem:** BEV stays `physics-only, unvalidated`. VED has 3 EVs; physics reads +11 to +14 % high on two of them.
- **Idea:** use eVED (Zhang et al., arXiv 2203.08630; licence to verify) or another EV dataset with measured battery energy.
- **Source:** `services/ml/model_cards/energy.md`, finding 7; `docs/data_sources.md` (eVED, planned).

### DAT-2. Sourced heavy-vehicle and two-wheeler parameters
- **Problem:** van, bus, truck, two-wheeler and motorcycle parameters, and every powertrain efficiency, HVAC and thermal parameter, are assumptions.
- **Source:** `services/ml/README.md` (Profiles, "Not done yet").

### DAT-3. FASTSim cross-check of class defaults
- **Idea:** cross-check the class defaults against the NREL FASTSim vehicle database (planned in Phase 3, not done; licence to verify).
- **Source:** `docs/data_sources.md`.

### DAT-4. LPG CO2 factor
- **Problem:** LPG has no sourced CO2 factor, so LPG profiles have no CO2.
- **Idea:** take it from IPCC 2006 Vol. 2 (Ch. 1 and Ch. 3). The automated download was blocked; the user would save the PDFs into `data/ipcc/`.
- **Source:** `docs/redesign/progress.md`; `services/ml/README.md` (Fuels and CO2).

### DAT-5. Sourced maxspeed defaults
- **Problem:** the graph builder's per-class maxspeed defaults are an unsourced global placeholder. Free-flow time and the traffic model's `pace_ratio` inherit their error wherever OSM has no `maxspeed` tag.
- **Note:** country-coded values such as `XX:urban` aren't resolved, by design (D7).
- **Source:** `services/engine/graph_builder/README.md`, Known limits.

### DAT-6. Verify the coastdown reference air density
- **To verify:** EPA coastdown C → CdA assumes 1.1671 kg/m³ (SAE J1263/J2263 at 20 °C, 98.21 kPa), but the standard hasn't been checked.
- **Source:** `docs/data_sources.md`; `ecoroute_energy.tools.epa_testcar.RHO_REF`.

## Engine

### ENG-1. Concurrent queries in one process
- **Now:** `ecoroute_route --serve` handles one command at a time, with one CCH query object per graph.
- **Idea:** one query object per worker thread over shared customized levels (RoutingKit metrics are read-only after customization), plus a lock around the dataset switch and the LRU.
- **Note:** whether to scale with threads or with processes is a service-layer decision (INF-9). Discuss before building.

### ENG-2. Customized-level memory at scale
- **Measured:** a customized level costs 7.2 MB on the VED graph (62k edges, 159k turns), about 115 MB per 1 M edges. Seven levels × 58 profiles would be 2.9 GB here and about 47 GB at 1 M edges.
- **Options:** pre-customize only the popular profiles and customize others on demand (27 ms per level here, roughly linear in arcs); fewer default levels; share levels between near-identical profiles (only with an explicit, documented tolerance; no hidden aliases).
- **Depends on** the deployment size (INF-3, INF-7).

### ENG-3. Correlated edge errors in route ranges
- **Now:** route ranges and the eco-label σ treat edge errors as independent and add one systematic σ per profile.
- **To verify:** on VED chains, compare the measured route-level error spread with the predicted ranges (coverage of p10–p90). If coverage is low on long routes, add a correlation length or a per-route-length σ term.
- **Observed:** BEV ranges are wide (for example 0.76–2.93 kWh around 1.84 kWh for 8.7 km), driven by the per-edge p10/p90 of the grid channel.

### ENG-4. End-to-end run with the trained models
- **Now:** the Phase 9 integration test (`tests/integration`) runs `run_once` in process with test doubles (free-flow traffic with turn penalties; the direct physics generator as the surrogate). The checks are about the module contracts and the engine's optimality, not model quality. The run-once CLI with trained models is covered only by its Phase 7 test, on tiny models.
- **Idea:** an opt-in test (skipped when `data/models/` is absent) that runs `ecoroute_energy run-once` with the real traffic model and surrogate on the VED graph, then the same reference checks in `tests/integration/pipeline.py`. It's ready to write; it needs the locally rebuilt models.
- **Side note:** the `PhysicsSurrogate` double shows the direct generator works behind the surrogate interface. A real "direct" serving path in run-once (it raises `NotImplementedError` today) would be a modelling decision for the Phase 6 gate, not a test change.

## Product

### PRD-1. Per-user vehicle profiles
- **Idea:** users describe their own vehicle (mass, power, battery…) for better-tailored results.
- **Current state:** the module side mostly exists. `load_profile(id, overrides)` takes range-checked user overrides, and the surrogate takes profile parameters as features, so a custom vehicle needs no retraining.
- **Still missing:**
  - storing a user's profile and passing it through the API (infra/API);
  - an energy snapshot that covers custom profiles. Snapshots hold fixed profiles today, so this means per-request evaluation, nearest-profile mapping, or a cheap per-query rescale.
- **Source:** `docs/EcoRoute_Plan/doubts.md`, item 5 (the user's note).

### PRD-2. Show validation status next to emissions
- **Idea:** every route shows its profile's `validation_status`. It's already in the energy snapshot manifest and will be in the engine output.
- **Source:** `docs/owner-actions/2026-12-13_owner-actions.md`, section B (where it's tracked as an owner action).

## Infrastructure ideas (the user's domain)

These are recorded so they don't get lost. The binding agenda for the infrastructure discussion is in `docs/owner-actions/2026-12-13_owner-actions.md`, section C, and `docs/redesign/plan.md`, Phase 10. Nothing here is built without that discussion.

| ID | Idea | Where it was noted |
|---|---|---|
| INF-1 | **Snapshot transport:** how energy snapshots move from the daemon to the engine. Options: shared volume, object store, Redis, RabbitMQ, Kafka. Also pub/sub per area: the ML daemon recomputes an area, publishes an event, and a worker loads it into the engine's store, which decouples the daemon from the engine's storage. | `docs/EcoRoute_Plan/what_ecoroute_is_supposed_to_do.md`; plan Phase 10 (1); owner actions C1 |
| INF-2 | **Daemon scheduling:** loop, cron or Celery; which areas in which order. *Decided 2026-12-16: keep `run-once` as is for now (no scheduler).* | `docs/EcoRoute_Plan/components_and_tasks.md` (5); plan Phase 10 (2); owner actions C2 |
| INF-3 | **Regional routing:** engine instances per region (bounding box) to bound memory, plus database scaling per region. | `docs/EcoRoute_Plan/doubts.md` (1, 2); `components_and_tasks.md` (7.6) |
| INF-4 | **Live road events:** a road-network store that takes road closures and accidents and feeds graph or edge updates. | `docs/EcoRoute_Plan/components_and_tasks.md` (3.1) |
| INF-5 | **Route caching:** Redis for repeated requests; routes kept in the frontend session; background warming of nearby slider settings (built in the pre-rewrite prototype). | `components_and_tasks.md` (1, 3.3); `docs/archive/2026-12-13/PROTOTYPE_RUN_GUIDE.md`; plan Phase 10 (6) |
| INF-6 | **Observability:** Prometheus timings per service (request/response, engine latency, daemon cycle time normalised by graph size, DB queries). | `components_and_tasks.md` (6); plan Phase 10 (8) |
| INF-7 | **Deployment:** Docker images and compose, then Kubernetes and Terraform. | `components_and_tasks.md` (7); plan Phase 10 (7); owner actions C7 |
| INF-8 | **PostGIS:** an adapter so the graph builder reads from or writes to the owner's PostGIS (decision D1: "may come later"). | `docs/redesign/decisions.md` D1; plan Phase 10 (5) |
| INF-9 | **Routing service:** gRPC contract redesign (typed proto allowed), gateway, worker pool, two-phase swap coordination; API changes (profile ids, spectrum, `max_time_increase`). | plan Phase 10 (3, 4); owner actions C3–C4 |

Decided on 2026-12-16 (recorded in `docs/redesign/decisions.md`, D8):
- energy snapshot size, about 1.4 GB per 1 M edges with all profiles, is accepted as is;
- the free Open-Meteo API is used, because production is non-commercial.

## Tried and rejected (don't re-propose without new evidence)

| Idea | Outcome | Source |
|---|---|---|
| Per-traversal ML residual on top of calibrated physics | Rejected by the gate for every group; worse for petrol and HEV (learned grade noise). See MOD-3 for the chain-level variant. | `services/ml/model_cards/energy.md` |
| Direct generator as the serving path | Misses the provisional compute budget (4.6k vs 8.1k edge-profiles/s/core) and is about −15 % biased; the surrogate is used. | `services/ml/model_cards/energy.md` |
| Neighbourhood-density traffic features (junction and signal density within 250 m–1 km) | Made transfer to unseen roads worse. | `services/ml/model_cards/traffic.md` |
| Vehicle-grouped early stopping for the traffic model (v1) | Memorised edges (+11.9 % on the spatial holdout); replaced by spatial blocks (v2). | `services/ml/model_cards/traffic.md` |
| Moving the backend to Java + Spring Boot for C++ compatibility | No compatibility gain over a process boundary; only worth it for learning. | `docs/redesign/plan.md`, "Answers to your questions" |
| Engine stress, transmission wear, engine temperature as outputs | Not inferable from road, car and weather inputs; only stop count, display only. | `docs/redesign/research_energy_prediction.md` |
