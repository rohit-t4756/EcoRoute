"""Where the ML module keeps its artifacts. Defaults resolve from this file,
not from the current working directory; ML_MODEL_PATH overrides the model."""
from __future__ import annotations

import os
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
MODEL_DIR = PACKAGE_DIR / "model"
METRICS_PATH = MODEL_DIR / "metrics.json"
# services/ml/data/ exists in the source tree only (training is offline).
DATASET_PATH = PACKAGE_DIR.parent / "data" / "pune_traffic_data.csv"


def model_path() -> Path:
    """The ONNX model the worker serves: $ML_MODEL_PATH or the committed model."""
    return Path(os.environ.get("ML_MODEL_PATH") or MODEL_DIR / "traffic_model.onnx")
