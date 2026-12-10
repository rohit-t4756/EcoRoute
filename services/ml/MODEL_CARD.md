# Traffic congestion model card

`ecoroute_ml/model/traffic_model.onnx` predicts a travel-time **congestion multiplier**
(1.0 = free flow, capped at 5.0) for each road edge. the worker
(`ecoroute_ml/worker.py`) publishes these multipliers to Redis every cycle, and the routing engine
multiplies free-flow travel times by them.

## The training labels are synthetic

The labels were not measured. `congestion_multiplier` in
`data/pune_traffic_data.csv` comes from a hand-written formula in
`ecoroute_ml/training/fetch_pune_data.py`:

- a base delay by local hour (morning rush 08–11, evening rush 17–21, night
  00–05, other hours), with uniform jitter; Sundays × 0.85;
- × a lane factor (1 lane 1.35, 2 lanes 1.10, 3 lanes 0.90, 4+ lanes 0.80);
- × a one-way factor (one-way 0.88, two-way 1.12);
- × a rain factor (> 5 mm 1.45, > 1 mm 1.20, otherwise 1.0);
- × uniform noise in [0.92, 1.08], then clipped to [1, 5].

The road attributes are nine hand-chosen Shivaji Nagar archetypes (tier,
speed limit, lanes, one-way), sampled with assumed frequencies. They are not
drawn from the OSM export.

The model is therefore **not validated against observed traffic**. It learns
the formula above and nothing more. Its predictions are model estimates, and
the product must present them that way (SRS assumption 2.3, FR-ROUTE-9).

## Inputs

Nine features in the order fixed by `ecoroute_ml/feature_contract.py`:
`hour, day_of_week, is_peak_hour, road_type, speed_limit_kmh, lanes,
is_oneway, rain_mm, temperature_2m`. Training and serving import that one
module.

- Time features use **Asia/Kolkata** local time in both training and
  serving.
- Road tier comes from the database `road_category`: alleyways/rural → 0,
  district → 1, arterial/expressway → 2, unknown → 1. When the graph lacks
  speed, lanes or one-way, tier defaults fill them in. These defaults are
  assumptions, not OSM tags.
- Weather for training: hourly temperature and precipitation for Pune from
  the Open-Meteo archive API, requested with `timezone=Asia/Kolkata`. These
  values are real observations. If the archive is unreachable, the generator
  uses a **random fallback**: uniform 20–35 °C and a fixed rain mix, seeded
  but not observed. A dataset built that way has synthetic weather too.
- Weather for serving: the Open-Meteo forecast API, current conditions. It
  makes 3 attempts with backoff. If all fail, it uses 0.0 mm and 28.0 °C and
  logs `weather_fetch_failed`.

## Training and evaluation

`python -m ecoroute_ml.training.train_and_export` from `services/ml/` (or `train_and_export.main()`):

- seed 42 for data generation, the split and XGBoost; the same seed and
  weather reproduce the dataset exactly;
- a random 80/20 row split, not split by time;
- an XGBoost regressor exported to ONNX; the export fails if ONNX and XGBoost
  differ by more than 1e-4 (max abs) on the held-out rows (SRS FR-TRAF-5);
- writes `ecoroute_ml/model/metrics.json`: held-out MAE/RMSE/R², the parity error,
  seed, split, row counts, feature order, library versions and
  `"labels": "synthetic"`.

The committed model, `data/pune_traffic_data.csv` and `ecoroute_ml/model/metrics.json` come
from one run of `main()` on 2026-12-10 with the current pipeline (IST hours).
On 48,000 train / 12,000 test rows it measured held-out MAE 0.0767,
RMSE 0.1001, R² 0.9776 and ONNX parity 2.86e-06; `metrics.json` holds the
exact values and library versions. The weather is the Open-Meteo archive for
the 60 days up to the run date (fetched successfully, not the random
fallback), so a rerun on another date uses different weather and gives
slightly different numbers.
That run predates the move to `services/ml/` (2026-12-10), so the file paths
recorded inside `metrics.json` (`model_paths`, `label_source`) are the old
`app/ml/` and `scripts/ml_pipeline/` locations; the values are unchanged.
These numbers show how well the model reproduces the synthetic formula on
held-out synthetic rows. **They say nothing about real-world accuracy.**

## Known limitations

- The labels are synthetic (see above). No observed speeds, probe data or
  travel times were used, and nothing has been compared against observed
  Pune traffic.
- Models trained before 2026-12-10 used GMT archive hours while serving used
  IST (a 5.5 h skew). The committed model was retrained after the shared
  feature contract fixed this; do not reuse older artifacts.
- The random 80/20 split lets hours from the same days appear in both train
  and test. This inflates held-out scores relative to a time-based split.
- Road archetypes and their frequencies are assumptions. Real OSM attributes
  (lanes, one-way, etc.) are not in the training data (Change Plan S4.5).
- Weather is one point (18.5204 N, 73.8567 E) for the whole area.
- There are no event, incident, holiday or school-calendar features.
- The output is clipped to [1, 5]; values above 5 cannot be represented.

## Service operation (`python -m ecoroute_ml`)

| Variable | Default | Meaning |
|---|---|---|
| `ML_INTERVAL_SECONDS` | 300 | Wait between cycles; snapshot TTL is max(900, 3 × interval) |
| `ML_METRICS_PORT` | 9101 | Prometheus `/metrics` port |
| `ML_LOG_LEVEL` | INFO | JSON log level |
| `ML_MODEL_PATH` | committed model | ONNX model to serve |
| `REDIS_HOST`, `REDIS_CONTAINER_PORT`, `DATABASE_URL` | – | Connections |

- SIGTERM/SIGINT finish the current cycle and exit 0.
- An unreachable Redis exits 1.
- The Redis snapshot contract (`traffic:batch:<version>`, `traffic:latest`,
  `traffic.published`) is documented in `services/engine/docs/api.md`.
