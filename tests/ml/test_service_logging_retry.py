"""ML service: structured logging and Open-Meteo retry with backoff (task 3b)."""
from __future__ import annotations

import ast
import importlib
import io
import json
import logging
from pathlib import Path

import pytest
import requests

PENDING = pytest.mark.xfail(strict=True, reason="pending M3b: logging + weather retry")

ROOT = Path(__file__).resolve().parents[2]


def service():
    return importlib.import_module("app.ml_service")


class Response:
    def __init__(self, status, payload=None):
        self.status_code = status
        self._payload = payload or {}

    def json(self):
        return self._payload


OK = Response(200, {"current": {"precipitation": 3.5, "temperature_2m": 24.0}})


def make_bridge(responses, sleeps):
    calls = []

    def http_get(url, timeout):
        calls.append(url)
        item = responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    bridge = service().MLTrafficBridge(redis_client=None, predictor=None, db_engine=None,
                                       http_get=http_get, sleep=sleeps.append)
    return bridge, calls


@PENDING
def test_no_print_calls_in_service():
    tree = ast.parse((ROOT / "app" / "ml_service.py").read_text())
    prints = [n.lineno for n in ast.walk(tree)
              if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "print"]
    assert prints == []


@PENDING
def test_json_formatter_emits_event_and_fields():
    s = service()
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(s.JsonFormatter())
    logger = logging.getLogger("ecoroute.ml.test")
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:
        s.log_event(logger, logging.INFO, "cycle_complete", edges=3, traffic_version="v1")
    finally:
        logger.removeHandler(handler)
    record = json.loads(stream.getvalue().strip())
    assert record["level"] == "INFO"
    assert record["event"] == "cycle_complete"
    assert record["edges"] == 3 and record["traffic_version"] == "v1"
    assert record["logger"] == "ecoroute.ml.test"
    assert "ts" in record


@PENDING
def test_weather_retries_with_exponential_backoff():
    sleeps = []
    bridge, calls = make_bridge([requests.ConnectionError("down"), Response(503), OK], sleeps)
    assert bridge.get_current_weather() == (3.5, 24.0)
    assert len(calls) == 3
    assert sleeps == [0.5, 1.0]


@PENDING
def test_weather_gives_up_after_three_attempts_and_logs(caplog):
    sleeps = []
    bridge, calls = make_bridge([requests.Timeout("slow")] * 3 + [OK], sleeps)
    contract = importlib.import_module("app.ml.feature_contract")
    with caplog.at_level(logging.WARNING):
        result = bridge.get_current_weather()
    assert result == (contract.DEFAULT_RAIN_MM, contract.DEFAULT_TEMPERATURE_C)
    assert len(calls) == 3 and sleeps == [0.5, 1.0]
    assert any(getattr(r, "event", None) == "weather_fetch_failed" for r in caplog.records)
    # Failures are not cached: the next call tries again and succeeds.
    assert bridge.get_current_weather() == (3.5, 24.0)


def test_successful_weather_is_cached():
    sleeps = []
    bridge, calls = make_bridge([OK], sleeps)
    assert bridge.get_current_weather() == (3.5, 24.0)
    assert bridge.get_current_weather() == (3.5, 24.0)
    assert len(calls) == 1
