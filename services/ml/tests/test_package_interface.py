"""ecoroute_ml as a module: public names, artifact paths independent of the
working directory, and an import that stays light for callers."""
from __future__ import annotations

import subprocess
import sys

import pytest

import ecoroute_ml
from ecoroute_ml import paths


def test_every_public_name_resolves():
    for name in ecoroute_ml.__all__:
        assert getattr(ecoroute_ml, name) is not None, name


def test_unknown_attribute_raises():
    with pytest.raises(AttributeError):
        ecoroute_ml.not_a_name


def test_redis_contract_keys_are_the_documented_ones():
    # services/engine/docs/api.md, "Redis traffic snapshot contract"
    assert ecoroute_ml.POINTER_KEY == "traffic:latest"
    assert ecoroute_ml.BATCH_KEY_PREFIX == "traffic:batch:"
    assert ecoroute_ml.PUBLISHED_CHANNEL == "traffic.published"


def test_model_path_defaults_to_the_committed_model(monkeypatch):
    monkeypatch.delenv("ML_MODEL_PATH", raising=False)
    assert paths.model_path() == paths.MODEL_DIR / "traffic_model.onnx"
    assert paths.model_path().is_file()


def test_model_path_env_override(monkeypatch, tmp_path):
    monkeypatch.setenv("ML_MODEL_PATH", str(tmp_path / "other.onnx"))
    assert paths.model_path() == tmp_path / "other.onnx"


def test_predictor_loads_from_any_working_directory(monkeypatch, tmp_path):
    pytest.importorskip("onnxruntime")
    monkeypatch.delenv("ML_MODEL_PATH", raising=False)
    monkeypatch.chdir(tmp_path)
    from ecoroute_ml.inference import TrafficCongestionPredictor
    predictor = TrafficCongestionPredictor()
    assert predictor.num_features == 9


def test_missing_model_is_a_clear_error(tmp_path):
    pytest.importorskip("onnxruntime")
    from ecoroute_ml.inference import TrafficCongestionPredictor
    with pytest.raises(FileNotFoundError, match="missing.onnx"):
        TrafficCongestionPredictor(tmp_path / "missing.onnx")


def test_import_does_not_load_worker_dependencies():
    code = ("import sys, ecoroute_ml, ecoroute_ml.paths; "
            "print(','.join(m for m in ('redis','onnxruntime','sqlalchemy','xgboost') if m in sys.modules))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                         env={"PYTHONPATH": str(paths.PACKAGE_DIR.parent)})
    assert out.stdout.strip() == ""


def test_publisher_is_usable_without_worker_dependencies():
    """The Redis contract module must not drag in the model, DB or HTTP stack."""
    code = ("import sys, ecoroute_ml.publisher as p; "
            "print(','.join(m for m in ('onnxruntime','sqlalchemy','requests','redis','prometheus_client') "
            "if m in sys.modules)); print(p.POINTER_KEY)")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                         env={"PYTHONPATH": str(paths.PACKAGE_DIR.parent)})
    assert out.stdout.split("\n")[:2] == ["", "traffic:latest"]


def test_worker_reexports_the_publisher_contract():
    from ecoroute_ml import publisher, worker
    assert worker.publish_snapshot is publisher.publish_snapshot
    assert worker.POINTER_KEY == publisher.POINTER_KEY
