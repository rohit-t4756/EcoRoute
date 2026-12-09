"""ML service lifecycle: graceful shutdown, exit codes, Prometheus metrics (task 3c)."""
from __future__ import annotations

import importlib
import signal
import threading

import pytest
from prometheus_client import CollectorRegistry

pytestmark = pytest.mark.xfail(strict=True, reason="pending M3c: shutdown + metrics")


def service():
    return importlib.import_module("app.ml_service")


class FakeBridge:
    def __init__(self, outcomes, stop=None, stop_after=None, ping=True):
        self.outcomes = list(outcomes)
        self.cycles = 0
        self.stop = stop
        self.stop_after = stop_after
        self.ping = ping

    def connection_verification(self):
        return self.ping

    def run_cycle(self):
        self.cycles += 1
        outcome = self.outcomes.pop(0) if self.outcomes else None
        if self.stop is not None and self.cycles == self.stop_after:
            self.stop.set()  # e.g. SIGTERM arrives mid-cycle
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def published(edges, version="v"):
    return service().PublishResult(version=version, edges=edges)


def test_stop_during_a_cycle_finishes_it_and_exits_without_sleeping():
    stop = threading.Event()
    bridge = FakeBridge([published(5)], stop=stop, stop_after=1)
    registry = CollectorRegistry()
    service().run(bridge, stop, interval_seconds=3600, metrics=service().ServiceMetrics(registry))
    assert bridge.cycles == 1
    assert registry.get_sample_value("ml_traffic_cycles_total", {"outcome": "success"}) == 1


def test_loop_survives_a_failed_cycle_and_counts_it():
    stop = threading.Event()
    bridge = FakeBridge([RuntimeError("db down"), published(7)], stop=stop, stop_after=2)
    registry = CollectorRegistry()
    service().run(bridge, stop, interval_seconds=0, metrics=service().ServiceMetrics(registry))
    assert bridge.cycles == 2
    assert registry.get_sample_value("ml_traffic_cycles_total", {"outcome": "failure"}) == 1
    assert registry.get_sample_value("ml_traffic_cycles_total", {"outcome": "success"}) == 1
    assert registry.get_sample_value("ml_traffic_edges_published") == 7
    assert registry.get_sample_value("ml_traffic_last_success_timestamp_seconds") > 0
    assert registry.get_sample_value("ml_traffic_cycle_duration_seconds_count") == 2


def test_weather_failures_are_counted():
    registry = CollectorRegistry()
    metrics = service().ServiceMetrics(registry)
    metrics.weather_failure()
    assert registry.get_sample_value("ml_weather_fetch_failures_total") == 1


def test_signal_handlers_set_the_stop_event():
    stop = threading.Event()
    previous = {sig: signal.getsignal(sig) for sig in (signal.SIGTERM, signal.SIGINT)}
    try:
        service().install_signal_handlers(stop)
        signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)
        assert stop.is_set()
        stop.clear()
        signal.getsignal(signal.SIGINT)(signal.SIGINT, None)
        assert stop.is_set()
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def test_main_exits_nonzero_when_redis_ping_fails(monkeypatch):
    started = []
    monkeypatch.setattr(service(), "start_http_server", lambda port, **kw: started.append(port))
    code = service().main(bridge_factory=lambda: FakeBridge([], ping=False), install_signals=False)
    assert code == 1
    assert started == []


def test_main_serves_metrics_on_configured_port_and_stops(monkeypatch):
    started = []
    monkeypatch.setattr(service(), "start_http_server", lambda port, **kw: started.append(port))
    monkeypatch.setenv("ML_METRICS_PORT", "9177")
    monkeypatch.setenv("ML_INTERVAL_SECONDS", "0")
    stop = threading.Event()
    bridge = FakeBridge([published(1)], stop=stop, stop_after=1)
    code = service().main(bridge_factory=lambda: bridge, install_signals=False, stop_event=stop,
                          registry=CollectorRegistry())
    assert code == 0
    assert started == [9177]
    assert bridge.cycles == 1
