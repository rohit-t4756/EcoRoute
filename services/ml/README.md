# services/ml — traffic congestion model and worker

Predicts a travel-time congestion multiplier per road edge and publishes one
complete snapshot to Redis each cycle; the routing engine reads it. **The
training labels are synthetic** (see [MODEL_CARD.md](MODEL_CARD.md)).

```
services/ml/
├── ecoroute_ml/            the package (pip install ./services/ml)
│   ├── __init__.py         public names (lazy; importing stays light)
│   ├── publisher.py        the Redis snapshot contract: keys, publish_snapshot()
│   ├── worker.py           MLTrafficBridge, run(), main()
│   ├── observability.py    JSON logging, Prometheus metrics
│   ├── inference.py        TrafficCongestionPredictor (ONNX Runtime)
│   ├── feature_contract.py the 9 model features, shared by training and serving
│   ├── paths.py            model / metrics / dataset locations
│   ├── model/              committed traffic_model.onnx + metrics.json
│   └── training/           offline: dataset generation, training, ONNX export
├── data/                   pune_traffic_data.csv (synthetic labels)
├── tests/
└── MODEL_CARD.md
```

## Interface

### 1. Redis snapshot contract (what the engine consumes)

The worker's output is the interface. Full spec:
[../engine/docs/api.md](../engine/docs/api.md), "Redis traffic snapshot contract".

| Key / channel | Content |
|---|---|
| `traffic:batch:<traffic_version>` | hash: edge_id -> multiplier in [1, 5], every edge |
| `traffic:latest` | JSON pointer `{graph_version, traffic_version, valid_from_unix_seconds, valid_until_unix_seconds}`, written last |
| `traffic.published` (Pub/Sub) | the same JSON, after the pointer |

The constants are `ecoroute_ml.POINTER_KEY`, `BATCH_KEY_PREFIX` and
`PUBLISHED_CHANNEL`. To publish multipliers from somewhere else, use
`ecoroute_ml.publish_snapshot(redis_client, {edge_id: value}, metadata, ttl)`.

### 2. Running the worker

```
python -m ecoroute_ml
```

| Variable | Default | Meaning |
|---|---|---|
| `REDIS_HOST`, `REDIS_CONTAINER_PORT` | localhost, 6379 | Redis |
| `DATABASE_URL` | required | PostGIS with the `edges` table (`id`, `road_category`, `speed_limit`) |
| `ML_INTERVAL_SECONDS` | 300 | wait between cycles |
| `ML_METRICS_PORT` | 9101 | Prometheus `/metrics` |
| `ML_MODEL_PATH` | committed model | ONNX model to serve |
| `ML_LOG_LEVEL` | INFO | JSON logs on stdout |

It also reads `/data/active_graph.json` (written by the engine's
`prepare_graph.py`) for the graph version and, when PostGIS has no edges, the
synthetic demo graph. Exits 1 if Redis is unreachable; SIGTERM/SIGINT finish
the current cycle and exit 0.

### 3. As a library

```python
from ecoroute_ml import get_predictor, build_feature_matrix, MLTrafficBridge

predictor = get_predictor()            # committed model or $ML_MODEL_PATH
bridge = MLTrafficBridge(redis_client=r, predictor=predictor, db_engine=engine)
bridge.run_cycle()                     # predict every edge and publish one snapshot
```

`MLTrafficBridge` takes each dependency as an argument; pass `None` for the
ones a caller doesn't use. Tests use this to run without Redis, PostGIS or the model.

## Training (offline)

```
pip install -r requirements/ml-train.txt
cd services/ml && python -m ecoroute_ml.training.train_and_export
```

This rewrites `ecoroute_ml/model/traffic_model.onnx` and `metrics.json`. The
export fails if ONNX and XGBoost differ by more than 1e-4.

## Tests

`pytest services/ml/tests` (needs `requirements/ml-train.txt` and `requirements/dev.txt`).
