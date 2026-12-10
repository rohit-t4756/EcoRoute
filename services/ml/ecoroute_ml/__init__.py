"""EcoRoute ML module: per-edge congestion multipliers published to Redis.

Public interface (see services/ml/README.md):

- Redis contract the engine reads: POINTER_KEY, BATCH_KEY_PREFIX,
  PUBLISHED_CHANNEL, publish_snapshot()
- Prediction: TrafficCongestionPredictor, get_predictor(), build_feature_matrix()
- Worker: MLTrafficBridge, run(), main()  (python -m ecoroute_ml)
- Training (offline, extra deps): ecoroute_ml.training.train_and_export

Names are imported lazily so `import ecoroute_ml` stays light and the
training subpackage does not pull in Redis or the worker.
"""
from importlib import import_module

_EXPORTS = {
    "POINTER_KEY": "publisher", "BATCH_KEY_PREFIX": "publisher", "PUBLISHED_CHANNEL": "publisher",
    "PublishResult": "publisher", "publish_snapshot": "publisher", "build_feature_matrix": "worker",
    "MLTrafficBridge": "worker", "run": "worker", "main": "worker",
    "TrafficCongestionPredictor": "inference", "get_predictor": "inference",
    "model_path": "paths", "MODEL_DIR": "paths", "METRICS_PATH": "paths", "DATASET_PATH": "paths",
}

__all__ = sorted(_EXPORTS)


def __getattr__(name):
    if name in _EXPORTS:
        return getattr(import_module(f".{_EXPORTS[name]}", __name__), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
