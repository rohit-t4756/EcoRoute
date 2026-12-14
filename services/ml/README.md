# ecoroute_energy: vehicle energy models

Phase 3 of `docs/redesign/plan.md`: vehicle profiles plus a physics generator. Later phases add real traces (VED), the traffic-state model, the surrogate/residual models and `run-once`.

Install for development: `.venv/bin/python -m pip install -e services/ml`. Tests: `.venv/bin/python -m pytest services/ml/tests`.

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

Every profile is `physics-only, unvalidated` until Phase 6 compares it against real measurements.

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

## Not done yet (deferred, on record)

- **Model-year technology tiers and transmission models:** the plan lists them, but they aren't implemented.
- **FASTSim cross-check of class defaults.**
- **HEV coolant:** HEV cabin heating assumes a warm engine. There's no transient cabin warm-up.
- **Willans intercept:** it doesn't rise with engine speed. The VED residual (Phase 6) is meant to absorb this.
- **Heavy-vehicle and two-wheeler parameters** are assumptions, with no data source yet.
