import json
import os
import platform
import random
import sys
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
import numpy as np
from sklearn.model_selection import train_test_split
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
import xgboost as xgb
from onnxmltools import convert_xgboost
from onnxconverter_common.data_types import FloatTensorType

if __package__ in (None, ""):
    # Run as a script: make the repository root importable for app.ml.
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from app.ml.feature_contract import FEATURE_ORDER

SEED = 42
TEST_FRACTION = 0.20
TARGET = "congestion_multiplier"
# SRS FR-TRAF-5: exported ONNX must match XGBoost within this on held-out rows.
PARITY_TOLERANCE = 1e-4
DEFAULT_METRICS_PATH = os.path.join("app", "ml", "metrics.json")


@dataclass
class TrainingResult:
    model: "xgb.XGBRegressor"
    X_test: np.ndarray
    y_test: np.ndarray
    metrics: dict  # held-out mae, rmse, r2
    train_rows: int
    test_rows: int


def seed_everything(seed: int) -> None:
    """Seed the global RNGs third-party code may use. Our own draws take explicit seeds."""
    random.seed(seed)
    np.random.seed(seed)

def load_pune_data(csv_path="pune_traffic_data.csv", seed=SEED):
    """
    Loads the Pune traffic dataset (SYNTHETIC labels). If not found, generates it.
    """
    if not os.path.exists(csv_path):
        from scripts.ml_pipeline.fetch_pune_data import generate_pune_traffic_dataset
        print(f"{csv_path} not found. Generating fresh Pune traffic data...")
        df = generate_pune_traffic_dataset(output_path=csv_path, seed=seed)
    else:
        print(f"Loading Pune traffic dataset from {csv_path}...")
        df = pd.read_csv(csv_path)
    
    print(f"Loaded {len(df)} records.")
    return df

def train_pune_model(df, seed=SEED):
    """Train on a seeded random 80/20 split; metrics are on the held-out 20%."""
    print("\n--- Training Pune XGBoost Congestion Model ---")

    # 9 features in the shared contract order (app/ml/feature_contract.py)
    feature_cols = list(FEATURE_ORDER)
    X = df[feature_cols].to_numpy(dtype=np.float32)
    y = df[TARGET].to_numpy(dtype=np.float32)

    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=TEST_FRACTION, random_state=seed
    )
    print(f"Train set: {X_train.shape[0]} samples | Test set: {X_test.shape[0]} samples")

    model = xgb.XGBRegressor(
        n_estimators=150,
        max_depth=6,
        learning_rate=0.08,
        subsample=0.85,
        colsample_bytree=0.85,
        random_state=seed,
        objective='reg:squarederror'
    )
    model.fit(X_train, y_train)
    print("Training finished.")

    y_pred = model.predict(X_test)
    metrics = {
        "mae": float(mean_absolute_error(y_test, y_pred)),
        "rmse": float(np.sqrt(mean_squared_error(y_test, y_pred))),
        "r2": float(r2_score(y_test, y_pred)),
    }
    print("\n--- Held-out metrics (synthetic labels) ---")
    for name, value in metrics.items():
        print(f"{name.upper():5s} {value:.4f}")
    return TrainingResult(model, X_test, y_test, metrics, int(X_train.shape[0]), int(X_test.shape[0]))


def onnx_parity_max_abs_error(model, onnx_path, X) -> float:
    """Max |ONNX - XGBoost| prediction difference on rows X."""
    import onnxruntime as ort
    session = ort.InferenceSession(str(onnx_path))
    onnx_pred = session.run(None, {session.get_inputs()[0].name: np.asarray(X, dtype=np.float32)})[0]
    return float(np.max(np.abs(np.asarray(onnx_pred, dtype=np.float64).ravel() -
                               np.asarray(model.predict(X), dtype=np.float64).ravel())))


def write_metrics(path, result, parity, seed, csv_path, model_paths) -> dict:
    import onnxmltools
    import onnxruntime
    metrics = {
        "labels": "synthetic",
        "label_source": "hand-written formula in scripts/ml_pipeline/fetch_pune_data.py; "
                        "not observed traffic (see app/ml/MODEL_CARD.md)",
        "dataset": os.path.basename(str(csv_path)),
        "target": TARGET,
        "features": list(FEATURE_ORDER),
        "seed": seed,
        "split": {"method": "random", "test_fraction": TEST_FRACTION},
        "rows": {"train": result.train_rows, "test": result.test_rows},
        "held_out": result.metrics,
        "onnx_parity_max_abs_error": parity,
        "onnx_parity_tolerance": PARITY_TOLERANCE,
        "model_paths": [str(p) for p in model_paths],
        "versions": {
            "python": platform.python_version(),
            "numpy": np.__version__,
            "xgboost": xgb.__version__,
            "onnxmltools": onnxmltools.__version__,
            "onnxruntime": onnxruntime.__version__,
        },
    }
    directory = os.path.dirname(str(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fp:
        json.dump(metrics, fp, indent=2, sort_keys=True)
        fp.write("\n")
    print(f"Wrote metrics to {path}")
    return metrics


def export_to_onnx(model, num_features=9, output_paths=None):
    if output_paths is None:
        output_paths = [
            os.path.join("app", "ml", "traffic_model.onnx"),
            "traffic_model.onnx"
        ]
        
    print(f"\n--- Exporting to ONNX ({num_features} features) ---")
    initial_type = [('float_input', FloatTensorType([None, num_features]))]
    onnx_model = convert_xgboost(model, initial_types=initial_type)
    
    for path in output_paths:
        os.makedirs(os.path.dirname(path) if os.path.dirname(path) else ".", exist_ok=True)
        with open(path, "wb") as f:
            f.write(onnx_model.SerializeToString())
        print(f"Successfully serialized and saved ONNX model to {path}")

def main(csv_path="pune_traffic_data.csv", model_paths=None, metrics_path=DEFAULT_METRICS_PATH,
         seed=SEED) -> dict:
    """Load (or generate) data, train, export ONNX, check parity, write metrics.json."""
    seed_everything(seed)
    if model_paths is None:
        model_paths = [os.path.join("app", "ml", "traffic_model.onnx"), "traffic_model.onnx"]
    df = load_pune_data(csv_path, seed=seed)
    result = train_pune_model(df, seed=seed)
    export_to_onnx(result.model, num_features=result.X_test.shape[1], output_paths=model_paths)
    parity = max(onnx_parity_max_abs_error(result.model, path, result.X_test) for path in model_paths)
    print(f"ONNX vs XGBoost max abs error on held-out rows: {parity:.3g}")
    if not parity < PARITY_TOLERANCE:
        raise ValueError(f"ONNX parity {parity} exceeds tolerance {PARITY_TOLERANCE}")
    return write_metrics(metrics_path, result, parity, seed, csv_path, model_paths)


if __name__ == "__main__":
    main()
