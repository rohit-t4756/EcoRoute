"""The committed model artifacts belong to one training run (Change Plan E7;
SRS FR-TRAF-5): metrics.json describes the committed ONNX model and dataset,
labels are marked synthetic, and the ONNX model takes the shared feature order.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from app.ml.feature_contract import FEATURE_ORDER

ROOT = Path(__file__).resolve().parents[2]
MODEL = ROOT / "app" / "ml" / "traffic_model.onnx"
METRICS = ROOT / "app" / "ml" / "metrics.json"
DATASET = ROOT / "pune_traffic_data.csv"


@pytest.fixture(scope="module")
def metrics():
    return json.loads(METRICS.read_text(encoding="utf-8"))


def test_metrics_mark_labels_synthetic_and_pass_parity(metrics):
    assert metrics["labels"] == "synthetic"
    assert metrics["features"] == list(FEATURE_ORDER)
    assert metrics["onnx_parity_max_abs_error"] < metrics["onnx_parity_tolerance"] <= 1e-4


def test_metrics_row_counts_match_committed_dataset(metrics):
    rows = len(pd.read_csv(DATASET))
    assert metrics["rows"]["train"] + metrics["rows"]["test"] == rows


def test_committed_onnx_takes_feature_contract_and_predicts_finite():
    ort = pytest.importorskip("onnxruntime")
    session = ort.InferenceSession(str(MODEL))
    (inp,) = session.get_inputs()
    assert inp.shape[-1] == len(FEATURE_ORDER)
    X = pd.read_csv(DATASET, nrows=256)[list(FEATURE_ORDER)].to_numpy(dtype=np.float32)
    pred = np.asarray(session.run(None, {inp.name: X})[0]).ravel()
    assert pred.shape == (len(X),) and np.all(np.isfinite(pred))
