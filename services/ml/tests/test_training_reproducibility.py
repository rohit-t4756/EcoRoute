"""Reproducible training, ONNX parity and held-out metrics (task 1; SRS FR-TRAF-5).

All data here is SYNTHETIC: a stub weather frame plus the formula labels from
fetch_pune_data. Nothing touches the network.
"""
from __future__ import annotations

import importlib
import json

import numpy as np
import onnxruntime as ort
import pandas as pd
import pytest

PARITY_TOLERANCE = 1e-4


@pytest.fixture
def weather():
    times = pd.date_range("2026-01-05 00:00", periods=24 * 7, freq="h", tz="Asia/Kolkata")
    hours = np.arange(len(times))
    return pd.DataFrame({
        "time": times,
        "temperature_2m": 22.0 + (hours % 24) * 0.5,
        "rain_mm": np.where(hours % 11 == 0, 6.0, np.where(hours % 7 == 0, 2.0, 0.0)),
    })


def generate(tmp_path, weather, seed, name="data.csv", samples=2000):
    fetch = importlib.import_module("ecoroute_ml.training.fetch_pune_data")
    return fetch.generate_pune_traffic_dataset(
        output_path=str(tmp_path / name), samples=samples, seed=seed, weather_df=weather)


def test_dataset_generation_is_seeded(tmp_path, weather):
    a = generate(tmp_path, weather, seed=7, name="a.csv")
    b = generate(tmp_path, weather, seed=7, name="b.csv")
    c = generate(tmp_path, weather, seed=8, name="c.csv")
    pd.testing.assert_frame_equal(a, b)
    assert not a.equals(c)


def test_offline_weather_fallback_is_seeded(monkeypatch):
    fetch = importlib.import_module("ecoroute_ml.training.fetch_pune_data")
    monkeypatch.setattr(fetch.requests, "get", lambda url, timeout: (_ for _ in ()).throw(OSError("offline")))
    now = pd.Timestamp("2026-01-05 12:00", tz="UTC").to_pydatetime()
    a = fetch.fetch_pune_weather(days_back=2, now=now, rng=np.random.default_rng(3))
    b = fetch.fetch_pune_weather(days_back=2, now=now, rng=np.random.default_rng(3))
    pd.testing.assert_frame_equal(a, b)


def test_training_is_deterministic(tmp_path, weather):
    trainer = importlib.import_module("ecoroute_ml.training.train_and_export")
    df = generate(tmp_path, weather, seed=trainer.SEED)
    first = trainer.train_pune_model(df, seed=trainer.SEED)
    second = trainer.train_pune_model(df, seed=trainer.SEED)
    np.testing.assert_array_equal(first.model.predict(first.X_test), second.model.predict(second.X_test))
    assert first.metrics == second.metrics


def test_onnx_matches_xgboost_on_held_out_rows(tmp_path, weather):
    trainer = importlib.import_module("ecoroute_ml.training.train_and_export")
    df = generate(tmp_path, weather, seed=trainer.SEED)
    result = trainer.train_pune_model(df, seed=trainer.SEED)
    onnx_path = tmp_path / "model.onnx"
    trainer.export_to_onnx(result.model, num_features=result.X_test.shape[1], output_paths=[str(onnx_path)])
    session = ort.InferenceSession(str(onnx_path))
    onnx_pred = session.run(None, {session.get_inputs()[0].name: result.X_test.astype(np.float32)})[0].ravel()
    error = float(np.max(np.abs(onnx_pred - result.model.predict(result.X_test))))
    assert error < PARITY_TOLERANCE
    assert trainer.onnx_parity_max_abs_error(result.model, str(onnx_path), result.X_test) == pytest.approx(error)


def test_main_writes_held_out_metrics_json(tmp_path, weather):
    trainer = importlib.import_module("ecoroute_ml.training.train_and_export")
    csv_path = tmp_path / "data.csv"
    generate(tmp_path, weather, seed=trainer.SEED, name="data.csv")
    metrics_path = tmp_path / "metrics.json"
    trainer.main(csv_path=str(csv_path), model_paths=[str(tmp_path / "m.onnx")],
                 metrics_path=str(metrics_path), seed=trainer.SEED)
    metrics = json.loads(metrics_path.read_text())
    assert metrics["labels"] == "synthetic"
    assert metrics["seed"] == trainer.SEED
    assert metrics["split"] == {"method": "random", "test_fraction": 0.2}
    assert metrics["rows"] == {"train": 1600, "test": 400}
    assert metrics["features"] == list(importlib.import_module("ecoroute_ml.feature_contract").FEATURE_ORDER)
    for key in ("mae", "rmse", "r2"):
        assert isinstance(metrics["held_out"][key], float)
    assert metrics["held_out"]["rmse"] >= metrics["held_out"]["mae"] >= 0.0
    assert 0.0 <= metrics["onnx_parity_max_abs_error"] < PARITY_TOLERANCE
    assert metrics["versions"]["xgboost"]
