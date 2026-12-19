# ecoroute_energy: vehicle energy models

Phases 3–7 of `docs/redesign/plan.md` (Phase 9 tests it in the full pipeline): vehicle profiles plus a physics generator (3), real traces from VED (4), the traffic-state model (5), the energy models with their evaluation and decision gate (6), and the energy-daemon compute core `run-once` (7).

Install for development: `.venv/bin/python -m pip install -e services/ml`. Tests: `.venv/bin/python -m pytest services/ml/tests`.

How this module hands over to the route engine (snapshot formats, CLIs, the whole pipeline): `services/engine/docs/` ([architecture](../engine/docs/architecture.md), [data contracts](../engine/docs/data_contracts.md), [CLI](../engine/docs/cli.md)). The pipeline is tested end to end in `tests/integration/`.

```python
from ecoroute_energy.profiles import load_profile, profile_ids
from ecoroute_energy.physics import Trace, Weather
from ecoroute_energy.simulate import simulate, cold_start_table

p = load_profile("car_medium_petrol")             # explicit id: <class>_<powertrain>, no aliases
r = simulate(p, Trace(speed_ms, grade=g, bearing_deg=b, altitude_m=z, surface="paved_smooth"),
             Weather(temp_c=5, wind_ms=4, wind_from_deg=270, precip_mm_h=1.2),
             cold_start=False, grid_g_per_kwh=None)
r.fuel_mj, r.fuel_units, r.fuel_unit, r.battery_kwh, r.grid_kwh, r.co2_g, r.co2_note, r.validation_status
```

## Profiles

A profile is a **class template × powertrain template** (`ecoroute_energy/data/{classes,powertrains,combos}.yaml`), plus optional overrides. That gives 58 profiles, listed by `profile_ids()`. Every parameter carries a source in `profile.sources`:
- **`epa_testcar:<class>/<group>`:** a median from the US EPA Test Car List data (model years 2025–2026, 2,189 unique vehicles), derived by `python -m ecoroute_energy.tools.epa_testcar` into `data/epa_light_duty.json`, with file checksums. It applies to mass, CdA, Crr (constant and speed terms) and rated power for the light-duty classes `car_small/medium/large`, `suv` and `light_truck`. A powertrain-specific median (`ice_gasoline`, `bev`) is used when that group has ≥ 15 vehicles; otherwise the class-wide median (`all`). Diesel falls back to `all`.
- **`assumption`:** a typical magnitude chosen for EcoRoute, **not sourced.** This covers every powertrain efficiency, idle fuel, regeneration, HVAC and thermal parameter, and the whole van, two-wheeler, motorcycle, bus and truck classes. These are to be replaced by sourced or VED-calibrated values (Phase 6).
- **`user override`:** values passed to `load_profile(id, overrides)`. They're range-checked.

`profile.validation_status` comes from the Phase 6 evaluation (`data/energy_validation.json`): light-duty petrol, HEV and PHEV profiles are validated against held-out VED vehicles; everything else stays `physics-only, unvalidated`. Parameters calibrated on VED carry the source `calibrated:<id>` (`load_profile(id, calibrated=False)` gives the templates).

EPA conversion: m = equivalent test weight; Crr0 = A/(m g); Crr1 = B/(m g); CdA = 2C/ρ_ref. The coastdown A term includes non-driven driveline drag, so Crr is an *effective* value. ρ_ref assumes SAE standard conditions (20 °C, 98.21 kPa), which is still to be verified. The class boundaries (test weight in lb: cars ≤ 3,500 / ≤ 4,500 / above; trucks ≤ 5,500 = `suv`, above = `light_truck`) are EcoRoute's definitions. BEVs in this data have notably lower CdA and Crr than ICE cars of the same class, and PHEVs use the ICE body medians.

## Physics (1 Hz)

`physics.py`: F = m(1+δ)a + m g (Crr cosθ + sinθ) + ½ ρ CdA v_air|v_air|, evaluated on interval midpoints, so the inertial work equals the kinetic-energy change exactly.
- Air density comes from temperature, surface pressure (ISA from altitude if the weather gives none) and humidity (Magnus/Alduchov–Eskridge).
- The headwind is the wind component along the direction of travel.
- Crr is scaled by surface class, wet road, snow and tyre temperature (`data/environment.yaml`, all assumptions).

`powertrains.py`:
- **ICE:** a Willans line (fuel power = idle intercept + shaft/η_i), fuel cut while braking, optional start-stop, auxiliaries via the alternator, power capped at rated (clipped seconds are reported).
- **HEV / PHEV-CS:** a rule-based charge-sustaining hybrid (electric launch below a speed and power limit, regeneration into a usable buffer, engine recharge when low). The final SOC change is converted to equivalent fuel.
- **PHEV-CD:** battery first, with the engine covering power above the motor limit.
- **BEV:** motor and regeneration efficiencies, a regen power limit and braking share, battery efficiency falling in the cold, a battery heater below 0 °C, and charger losses (`grid_kwh`).

`thermal.py`:
- **Steady-state cabin balance:** UA·ΔT + ventilation − solar. Cooling uses a temperature-dependent COP. Heating uses ICE/HEV waste heat, a heat pump or a resistive heater.
- **Coolant warm-up ODE:** gives the cold-start fuel multiplier. `cold_start_table()` reports the per-trip excess per ambient temperature; it's a trip-level term and doesn't affect ranking.

`synth.py`: a 1 Hz speed profile from segments (length, cruise speed, curve radius → √(a_lat R) cap, stops and idle). It's used only by the direct-generator serving path, never for training.

## Fuels and CO2 (`data/fuels.yaml`, `fuels.py`)

The raw sourced values are stored and the rest is derived in code:

| Fuel | Energy | CO2 | Status |
|---|---|---|---|
| Gasoline | AFDC LHV 112,114–116,090 Btu/gal → 31.8 MJ/L (midpoint) | EPA 8,887 g/gal ÷ LHV → 73.8 g/MJ (72.6–75.1 over the LHV range) | sourced |
| Diesel | AFDC 128,488 Btu/gal → 35.8 MJ/L | EPA 10,180 g/gal → 75.1 g/MJ | sourced |
| CNG | AFDC 20,160 Btu/lb → 46.9 MJ/kg | pure-methane carbon ÷ LHV → 58.5 g/MJ | **approximation** |
| LPG | AFDC 84,250 Btu/gal → 23.5 MJ/L | **not available** (no density/carbon source yet) → `co2_g = None` | open |
| Electricity | — | one configurable grid factor (`grid_g_per_kwh`); without it `co2_g = None` | by design |

Boundary: fuels are tank-to-wheel (combustion CO2 only). Electricity is plug-to-wheel (charging losses included) × the grid factor. The plan's "fuel mass × carbon fraction" route needs a density and carbon-fraction source that isn't available yet. The IPCC 2006 tables couldn't be downloaded here, so CO2 per MJ is used instead.

## Real traces (`ecoroute_energy.traces`, Phase 4)

```
python scripts/data/fetch_ved.py                                  # VED -> data/ved (sha256 manifest)
python scripts/data/fetch_osm_bbox.py --bbox S,W,N,E --margin 0.01 --out data/osm/ved_extent.osm
python -m ecoroute_graph build --osm data/osm/ved_extent.osm --dem-cache data/dem-cache --out data/graphs/ved_extent
python -m ecoroute_energy.traces convert --ved data/ved --out data/ved/parquet
python -m ecoroute_energy.traces build --ved data/ved --parquet data/ved/parquet --graph data/graphs/ved_extent \
    --holdout services/ml/ecoroute_energy/data/ved_holdout.json --weather-cache data/weather --out data/ved/traversals
```

The VED area is set by where the dataset was recorded. It's a validation region, not a product scope.

- **Reader (`ved.py`):**
  - Trips are resampled to 1 Hz and split at gaps over 5 s.
  - Local `DayNum` is converted to UTC, with the timezone found from the coordinates.
  - **Measured energy** follows the VED paper's Algorithm 1. Where the vehicle reports `Fuel Rate` that's used; otherwise MAF × fuel-trim correction ÷ AFR 14.08; otherwise MAF estimated from absolute load. Each second records which source it used.
  - Fuel mass is converted to energy with E10 properties blended from 40 CFR 600 values: 0.749 kg/L and 41.3 MJ/kg.
  - Battery power is −V·I, because VED's current is positive when charging.
- **Matching (`matching.py`):** a Newson–Krumm HMM/Viterbi. It scores distance to the edge and heading against the edge direction (so two-way roads resolve to the right directed edge), and route distance (bounded Dijkstra) against the distance the vehicle's speed says it drove between the fixes, falling back to straight-line distance without speed. An impossible step breaks the chain. Paths between sparse fixes (VED GPS is about every 5 s) are rebuilt edge by edge.
- **Traversals (`traversals.py`):** route position = speedometer distance × a fitted scale (clipped to 0.9–1.1) + an offset. The offset comes from fix residuals, median-smoothed over 5 fixes and interpolated over distance driven. One jittery or stale fix therefore can't create a speed spike, and the position can't move while the car is stopped.
  - Only edges entered and left inside a chain count.
  - Edges overlapping a fix interval where route and driven distance disagree by more than max(50 m, 50 %) are dropped as likely mismatches.
  - `odo_ratio` (matched length ÷ driven distance) is kept so training can filter further.
  - Splitting conserves time, distance and energy exactly.
  - Each row has the edge, entry and exit time (UTC), duration, lengths, measured fuel MJ and battery kWh (NaN unless the signal covers the whole traversal), the fuel source, OAT/AC/heater, and the 1 Hz speed slice.
  - `build` adds the powertrain, local month, hour of week, edge midpoint, holdout `split` and hourly weather.
- **Holdout (`holdout.py`, `data/ved_holdout.json`, created before any matching):**
  - ~20 % of vehicles, stratified by powertrain: 53 ICE, 19 HEV, 5 PHEV, 1 EV;
  - two months: 2018-07 and 2018-11;
  - 26 of 132 one-km cells, assigned by edge midpoint.
  - The manifest is fixed: the CLI refuses to overwrite it. `assert_no_leakage` raises if a training frame contains a held-out row.
- **Weather (`weather.py`):** Open-Meteo archive, hourly, at the nearest point of a 0.1° grid. Wind is at 10 m, without a height correction.

Known limits:
- **VED HEVs have no battery signals,** so HEV measured energy is fuel only (the SOC change is unknown).
- **MAF-derived fuel** assumes stoichiometric AFR with trim correction (open-loop enrichment isn't captured).
- **The GPS data was trimmed and fenced for privacy by the authors,** so trip starts and ends are missing.

## Traffic-state model (`ecoroute_energy.traffic`, Phase 5)

```
python -m ecoroute_energy.traffic dataset --traversals data/ved/traversals --graph data/graphs/ved_extent \
    --holdout services/ml/ecoroute_energy/data/ved_holdout.json --out data/traffic/dataset.parquet
python -m ecoroute_energy.traffic train --dataset data/traffic/dataset.parquet \
    --holdout services/ml/ecoroute_energy/data/ved_holdout.json --out data/models/traffic/v1
python -m ecoroute_energy.traffic evaluate --dataset data/traffic/dataset.parquet --model data/models/traffic/v1
```

These are vehicle-independent traffic descriptors per directed edge, learned from the real VED traversals (Phase 4). The model card with the holdout results is [`model_cards/traffic.md`](model_cards/traffic.md).

**Descriptors (`descriptors.py`)**, computed per traversal from its 1 Hz speed slice:

| Descriptor | Definition |
|---|---|
| `pace_ratio` | Travel time ÷ free-flow time. Free-flow speed is the edge's maxspeed, tagged or the graph's default. |
| `stops` | Stop events that start on the edge: speed falls below 0.5 m/s after having reached 2 m/s since the last stop. This hysteresis is needed because VED speed is in whole km/h. |
| `idle_s` | Seconds below 0.5 m/s. |
| `pke_per_m` | Positive kinetic energy per metre. |
| `speed_spread` | Std of the 1 Hz speeds ÷ free-flow speed. Needs at least 3 samples. |

- A pair of consecutive samples belongs to the traversal holding the later one, so a stop or an acceleration across an edge boundary is counted once.
- The turn taken out of the edge (`turn_out`) comes from the next traversal of the same matched chain.
- **Rows dropped:**
  - `odo_ratio` outside 0.8–1.25 (likely mismatch);
  - pace ratio below 0.2 (faster than 5× the limit);
  - more than 300 s idle on one edge (non-traffic dwell such as parking).
- Pace is clipped at 100.

**Features (`features.py`)** are serving-time only and computable for any graph anywhere. No location or edge id is used.
- **Edge:** road class, maxspeed and its source, lanes, oneway, surface, length, minimum curve radius, curvature change, grade, climb up/down per metre.
- **Junctions:** end- and start-node control, junction degrees.
- **Turn:** the turn out of the edge.
- **Time:** local hour of week, hour of day, weekend. At serving, the local time zone comes from `timezonefinder` on a 0.05° grid.
- **Weather:** temperature, precipitation, snowfall, wind.

**Models (`model.py`)**
- LightGBM, one model per descriptor and statistic: mean (L2, or Poisson for `stops` and `idle_s`) and p10/p50/p90 quantiles.
- Sample weight is edge length, clipped to 5–500 m.
- Only `split == "train"` rows are used, behind `assert_no_leakage`.
- Early stopping uses **spatial blocks**: 20 % of the *training* grid cells, never holdout data. Validation therefore measures transfer to unseen roads. The parameters are regularised for that (31 leaves, at least 2,000 rows per leaf, L2 = 10). A first run with vehicle-grouped early stopping memorised edges, giving a larger bias on the spatial holdout.
- Quantile crossing is removed by sorting.
- Outputs are `<descriptor>_<mean|p10|p50|p90>` plus `time_s_*` = length ÷ free-flow speed × pace ratio.
- The model directory is immutable: `manifest.json` holds per-file sha256, the graph enum codes (checked when loading against the serving graph), the training data hash and holdout id.

**Providers:**
- `TrafficProvider` is the interface;
- `LearnedTraffic` is the model;
- `FreeFlowTraffic` and `ClassAverageTraffic` are the baselines (the latter is stored in the manifest).

A live traffic feed can implement `TrafficProvider` later.

**Evaluation (`evaluate.py`)** reports each holdout (vehicle, month, space) separately, plus all of them together:
- MAE and bias of the mean models;
- pinball loss and [p10, p90] coverage of the quantiles;
- the **total travel-time bias** (Σ predicted mean time ÷ Σ measured time − 1);
- per matched chain of 500 m or more: the bias, RMSE ÷ mean, and the median/p90 |relative error|.

The median relative error rewards predicting the typical trip, not the expected time, so read it together with the bias.

All three providers are compared.

## Energy models (`ecoroute_energy.energy`, Phase 6)

```
H=services/ml/ecoroute_energy/data/ved_holdout.json
python -m ecoroute_energy.energy reality --traversals data/ved/traversals --graph data/graphs/ved_extent \
    --ved-raw data/ved/raw --out data/energy/reality.parquet                       # ~1.5 min
python -m ecoroute_energy.energy calibrate --reality data/energy/reality.parquet  # -> data/calibration_ved.json
python -m ecoroute_energy.energy generator --traversals data/ved/traversals --graph data/graphs/ved_extent \
    --out data/energy/generator.parquet                                            # ~3 min, uses the calibration
python -m ecoroute_energy.energy surrogate --generator data/energy/generator.parquet --out data/models/energy/surrogate/v1
python -m ecoroute_energy.energy residual --reality data/energy/reality.parquet --out data/models/energy/residual/v1
python -m ecoroute_energy.energy evaluate --reality data/energy/reality.parquet --generator data/energy/generator.parquet \
    --surrogate data/models/energy/surrogate/v1 --residual data/models/energy/residual/v1 \
    --traffic data/models/traffic/v2 --graph data/graphs/ved_extent --ved-raw data/ved/raw \
    --out data/models/energy/evaluation/v1                                          # ~4 min
```

The order matters: the calibration is fitted on the reality table (whose physics columns use the uncalibrated templates), and the generator set is built with the calibrated profiles. The holdout manifest defaults to `data/ved_holdout.json`. Results and the gate are in [`model_cards/energy.md`](model_cards/energy.md).

**Physics on real chains (`chains.py`).** The traversals of one matched chain form one continuous 1 Hz trace; the physics runs on it once (inertia, fuel cut and the hybrid's state carry over edge boundaries). The per-interval energy is accumulated and interpolated at each traversal's fractional entry and exit times, exactly as Phase 4 split the measured signals. Grade, altitude, bearing and surface come from the edge of the interval's later sample; grade is the edge's mean grade. Battery energy is the net terminal energy (what VED measures); charge-sustaining hybrids report 0 battery energy because their SOC change is already in the SOC-neutral fuel.

**Tables (`dataset.py`).**
- *Reality table:* every usable traversal (the Phase 5 filters) with measured fuel/battery energy, the physics energy of the vehicle's own profile on its own trace, the serving features and the split. A VED vehicle becomes the profile of its class (EPA class rules on test weight = VED weight + 300 lb) with its own mass and displacement (`vehicles.ved_profile`). A PHEV chain is charge-depleting if battery energy exceeds half the total.
- *Generator set:* 35 % of the chains of every split × one profile per powertrain family (drawn from the family, parameters jittered) × sampled weather (temperature, pressure, humidity, wind, solar; precipitation and snowfall stay as recorded because they also shaped the traffic). Labels are physics energy only.

**Calibration (`calibrate.py`).** Willans line: fuel = idle × displacement × engine-on time + shaft energy ÷ efficiency. Neither regressor depends on the two parameters, so the fit is linear and needs no re-simulation. It uses chain sums of warm traversals of training vehicles with fuel measured by OBD fuel rate or MAF, IRLS with Huber weights, and a vehicle-cluster bootstrap. The warm-up period is read from the data: the elapsed time at which the measured/physics ratio stops falling (240 s). Calibrated values apply to the light-duty petrol and HEV profiles only.

**Models (`models.py`).**
- *Surrogate* per family (ice, hev, phev_cd, bev) and energy carrier: LightGBM mean + p10/p50/p90 of MJ/km on serving features (`features.py`: the traffic features + air density, headwind along the edge, solar radiation) + profile parameters. Trained only on the generator set; early stopping on spatial blocks.
- *Residual* per comparison group: expected measured ÷ calibrated physics, weighted by physics energy, on serving features; early stopping on held-back vehicles.

**Direct generator (`direct.py`).** The physics serving path without a surrogate: from the traffic model's expected time, stops and idle, a cruise speed consistent with the time, and the expected energy of cruising plus fractional stop-and-go cycles plus idling, from one synthesized 1 Hz trace per edge.

**Evaluation (`evaluate.py`).** "vs generator" (surrogate and direct generator against physics on real traces, generator holdout chains) and "vs reality" (all methods against measured energy, holdout splits, warm traversals) are separate reports. Methods: distance-only, average-speed (both fitted on training measurements), physics on the recorded trace (template and calibrated: *oracle*, a diagnostic of the vehicle model), physics + residual, direct generator (± residual), surrogate (± residual). Metrics: chain total bias and nMAE, traversal nMAE, per-vehicle bias and σ_sys, pairwise ranking accuracy and regret, p10–p90 coverage; vehicle-cluster bootstrap for the gate. The gate writes `validation.json` (per profile: status, σ_sys, serving path, residual), which is copied to `data/energy_validation.json`.

## Energy snapshot: `run-once` (`ecoroute_energy.daemon`, Phase 7)

```
python -m ecoroute_energy run-once --graph data/graphs/ved_extent --out <new dir> [--at 2026-12-16T17:00Z] \
    [--traffic data/models/traffic/v2] [--surrogate data/models/energy/surrogate/v1] [--profiles a,b] \
    [--weather open-meteo|none] [--weather-json <file>] [--grid-g-per-kwh <g>] [--max-weather-points 400]
```

One cycle: graph snapshot + time → an **immutable energy snapshot directory**. Progress goes to stderr; stdout gets a one-line JSON summary. The model defaults are the current serving models (repo-relative `data/models/...`). Running it on a schedule, publishing snapshots, a metrics endpoint and container settings are infrastructure and are **not** part of this module.

**Steps (`daemon/run.py`):**
1. Read the graph snapshot. Each edge's midpoint gives its local hour of week (`timezonefinder`) and its weather cell.
2. **Weather (`daemon/weather.py`):**
   - **Grid:** cells of 0.1°, doubled until the occupied cells (those holding an edge midpoint) fit `--max-weather-points`.
   - **Requests:** Open-Meteo, coordinates batched 100 per GET. 300 worked and 1,000 gave HTTP 414 (checked 2026-12-16). Times from about 85 days back to 15 days ahead use the forecast endpoint; older times use the archive endpoint. Values are those of the UTC hour containing `--at`.
   - **Pressure:** reduced from mean sea level to the edge altitude.
   - **Fallback:** if the provider fails in any way, every point gets **standard conditions** (ISA sea level, dry, calm; an assumption), flagged as a fallback with the reason in the manifest. `--weather none` forces it.
   - **Other providers:** `--weather-json` takes the weather from a file instead.
3. **Traffic** (the learned Phase 5 model) per edge: time mean/p10/p90 and the expected stop count (display only).
4. **Energy** through the serving path chosen by the Phase 6 gate, the surrogate. run-once refuses any profile whose validation entry asks for another path or a residual.
   - **Turns:** both models take the turn *out of* an edge as a feature. Edge values assume leaving straight on. Per turn (graph turn-table order), the **delta** is the in-edge value when leaving through that turn minus the straight-on value. A route's total is the sum of its edges plus the deltas of the turns it takes.
   - **Channels:** energy rows are (profile, carrier):
     - **`fuel`** is MJ LHV, tank-to-wheel, CO2 from the fuel factor (none for LPG). It's clipped at 0, and the clipped edges are counted.
     - **`grid`** is MJ at the plug. Net battery-terminal energy is converted to cell energy with the one-way battery efficiency at the edge temperature, then divided by the charger efficiency, as `simulate()` does. Its CO2 comes from `--grid-g-per-kwh`, or none if not set. It can be negative.
     - HEV and PHEV-CS have one fuel channel, PHEV-CD has fuel + grid, and BEV has grid.
   - **Intervals:** p10/p90 are per-edge marginals. Where the separate mean model fell outside them, the interval is widened to contain the mean.
5. **Cold start (`energy/coldstart.py`):** a per-profile trip-level table, in MJ fuel per trip at −30…40 °C. It's added to totals and never to weights.
   - **Measured** for light-duty petrol (the VED ICE curve) and for light-duty HEV and PHEV-CS (the HEV curve).
   - **Physics-scaled, unvalidated** for other combustion profiles: the petrol curve × the thermal-model excess ratio to `car_medium_petrol`.
   - **0** for BEV.
   - The calibration `data/cold_start_ved.json` comes from `python -m ecoroute_energy.energy coldstart --reality data/energy/reality.parquet`. It's the mean measured trip-start excess per ambient bin, made non-increasing in temperature by weighted isotonic regression: petrol 0.52 MJ at −14 °C down to 0.09 MJ at 24 °C, HEV 0.43 MJ down to a flat 0.19 MJ.

**Snapshot format (`daemon/snapshot.py`, schema `ecoroute.energy/1`):** `manifest.json` plus little-endian float32 `.bin` arrays with no header, the same layout as the graph snapshot.

| Array | Shape | Unit |
|---|---|---|
| `edge_time_s_{mean,p10,p90}` | edges | s |
| `edge_stops_mean` | edges | count (display only) |
| `edge_temp_c` | edges | °C, ambient the models used; selects the cold-start value at the origin |
| `turn_time_delta_s` | turns | s |
| `edge_energy_mj_{mean,p10,p90}` | channels × edges (C order) | MJ |
| `turn_energy_delta_mj` | channels × turns | MJ, ≥ 0 (a turn is never a net energy credit; clipped, counted per channel as `turns_clipped_negative_delta`) |

The manifest holds:
- **graph:** version, edge-order sha256 (= sha256 of `edge_from.bin` ‖ `edge_to.bin`) and turn-order sha256;
- **time:** the requested time and the validity window (the hour: the inputs are hourly);
- **weather:** source, hour, fallback flag and reason, grid, value ranges, missing values;
- **models:** traffic and surrogate versions with their validation status, the serving path, calibration and cold-start ids;
- **validation:** whether `energy_validation.json` was measured with the surrogate in use. If not, every profile's status says so;
- **channels:** unit, boundary, CO2 factor and basis, fuel sale unit and LHV, charger efficiency;
- **profiles:** channels, `validation_status`, σ_sys and its source, charge-sustaining flag;
- **time σ:** the spatial-transfer σ (0.10, from the Phase 5 spatial holdout);
- **cold-start table, conventions, per-file sha256, and `energy_version`:** a hash of the content.

**Measured on the VED graph** (62k edges, 160k turns, 58 profiles = 63 channels, live weather): 41 s on this machine (energy 37 s), 85 MB. That's roughly linear in edges: about 10 min and 1.4 GB for 1 M edges.

**Known limits:**
- **Turn energy is understated:** the models know only the turn *out of* an edge. A turn's delta holds the in-edge part (braking for the turn), while re-acceleration on the next edge is averaged over all arrivals. Raw deltas are therefore often a net *credit*; since Phase 8 they are clipped at 0 (D9), because credits are physically wrong and created negative-energy loops (u-turns at both ends of a short edge) that broke shortest paths. On the VED graph about 70 % of non-straight turn deltas were clipped (petrol 84.8k, HEV 112k, BEV 111k of ~120k), so most turns now carry **zero** energy cost. The fix, a "turn into the edge" feature, is pinned as MOD-1 in `docs/ideas_backlog.md`.
- **Weather** is one hour, one value per cell, wind at 10 m. The Open-Meteo free API is used; production is non-commercial (D8).
- **Time is vehicle-independent** (the traffic model), including for trucks and two-wheelers (MOD-9).

## Not done yet (deferred, on record)

Deferred work and ideas for this module are in [`docs/ideas_backlog.md`](../../docs/ideas_backlog.md):
- models: MOD-1 to MOD-12 (turn-into-edge feature, serving bias, chain residual, grade profile, Willans intercept, warm-up ODE, HEV cabin, model-year tiers and transmissions, per-class travel time, holidays, live traffic, direct generator);
- data: DAT-1 to DAT-6 (EV validation data, heavy-vehicle and two-wheeler parameters, FASTSim, LPG CO2, maxspeed defaults, ρ_ref).
