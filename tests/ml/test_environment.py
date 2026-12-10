"""The ML test suite's dependencies are importable (requirements_dev.txt)."""
import importlib

import pytest


@pytest.mark.parametrize(
    "module",
    ["numpy", "onnxruntime", "xgboost", "onnxmltools", "fakeredis", "prometheus_client"],
)
def test_dependency_importable(module):
    importlib.import_module(module)


def test_ml_modules_importable():
    importlib.import_module("inference")
    importlib.import_module("fetch_pune_data")
