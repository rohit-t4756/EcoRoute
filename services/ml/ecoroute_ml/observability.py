"""Structured JSON logging and Prometheus metrics for the ML worker."""
from __future__ import annotations

import json
import logging
import os
import sys
import time
from datetime import datetime, timezone

from prometheus_client import REGISTRY, Counter, Gauge, Histogram

class JsonFormatter(logging.Formatter):
    """One JSON object per line: ts, level, logger, event, message and fields."""

    def format(self, record):
        entry = {
            "ts": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "event": getattr(record, "event", None) or record.getMessage(),
        }
        message = record.getMessage()
        if message != entry["event"]:
            entry["message"] = message
        entry.update(getattr(record, "fields", None) or {})
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, default=str)


def log_event(log, level, event, **fields):
    """Log a structured event; fields become top-level JSON keys."""
    log.log(level, event, extra={"event": event, "fields": fields})


def configure_logging(level=None):
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level or os.getenv("ML_LOG_LEVEL", "INFO"))


class ServiceMetrics:
    """Prometheus metrics for the worker (Change Plan S2.2: cycle duration,
    edges published, last success timestamp)."""

    def __init__(self, registry=None):
        registry = registry if registry is not None else REGISTRY
        self.cycles = Counter("ml_traffic_cycles", "Traffic cycles by outcome (success, skipped, failure).",
                              ["outcome"], registry=registry)
        self.duration = Histogram("ml_traffic_cycle_duration_seconds", "Wall time of one traffic cycle.",
                                  buckets=(0.5, 1, 2.5, 5, 10, 30, 60, 120, 300), registry=registry)
        self.edges = Gauge("ml_traffic_edges_published", "Edges in the last published snapshot.",
                           registry=registry)
        self.last_success = Gauge("ml_traffic_last_success_timestamp_seconds",
                                  "Unix time of the last successful publication.", registry=registry)
        self.weather_failures = Counter("ml_weather_fetch_failures",
                                        "Weather fetches that fell back to defaults after retries.",
                                        registry=registry)

    def cycle(self, outcome, duration_seconds, result=None):
        self.cycles.labels(outcome=outcome).inc()
        self.duration.observe(duration_seconds)
        if result is not None:
            self.edges.set(result.edges)
            self.last_success.set(time.time())

    def weather_failure(self):
        self.weather_failures.inc()
