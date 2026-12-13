# Assessment of the pre-rewrite architecture (as of `main` @ d1cb565)

Archived code: tag `archive/pre-rewrite-2026-12-13`.

## What it did

| Part | Behaviour | Evidence |
|---|---|---|
| ML worker (`services/ml/ecoroute_ml`) | Every 300 s, predicted **one congestion multiplier per edge** (travel-time ratio, clamped to [1, 5]) from 9 features: hour, day_of_week, is_peak_hour, road_type, speed_limit_kmh, lanes, is_oneway, rain_mm, temperature_2m. Published it to Redis (`traffic:batch:<v>`, `traffic:latest`, `traffic.published`) | `feature_contract.py`, `publisher.py` |
| ML training labels | **Synthetic**: a hand-written formula (hour band × Sunday × lanes × one-way × rain × noise, clipped to [1, 5]). The model only reproduced that formula. road_type, speed_limit and temperature didn't affect the labels | `MODEL_CARD.md` |
| Locale | Hard-coded to Pune: `Asia/Kolkata` time, a single weather point at Pune, an ingest boundary locked to the Pune city relation | `feature_contract.py`, `scripts/database/ingest_map.py` |
| C++ `CostModel` | time = length / (maxspeed or class default) × multiplier. energy = length × **flat L/100 km** + idle_rate × extra delay hours + optional gravity term. CO2 = energy × factor. **No speed, drag, acceleration, temperature or wind physics.** Congestion reached CO2 only through the idle-delay term | `services/engine/src/cost/cost_model.cpp` |
| `WeightBuilder` | w = p·t/T_ref + (1−p)·CO2/C_ref, with **global** constants T_ref = 60 s and C_ref = 100 g | `weight_builder.cpp`, `engine.example.conf` |
| Routes | Preferences 1.0, the selected value and 0.0, deduplicated; at most 3 routes | `alternatives.cpp` |
| Vehicle profiles | 4 synthetic demo profiles (petrol, diesel, hybrid, electric), labelled uncalibrated | `vehicle_profiles.example.csv` |

## Main problems

1. Neither half had ground truth. The congestion labels were synthetic, and the emission model was uncalibrated and had no driving physics.
2. Eco-friendliness was a linear L/100 km rate, so "eco" routes mostly meant "shorter".
3. The whole stack was locked to one city.
4. Integration gaps: the frontend and API disagreed on the response shape (`{route}` vs `{routes}`); the slider never reached the engine; the traffic swap across workers wasn't atomic; nothing subscribed to `traffic.published`; the snap radius was 1500 m in deployment.

## What carries over as lessons

- **Keep the split.** A vehicle-independent traffic state feeds a per-vehicle energy model, which feeds an objective. This is sound; the content of each part was the weak point.
- **Don't feed the slider or vehicle type into the traffic ML.** The slider is a preference, not a road condition.
- **Edge weights are generalized costs.** Keep time, energy and CO2 as separate physical metrics. Congestion affects the weight only through them; don't add a separate congestion penalty.
