import redis
import os
import time
import csv
import json
import logging
import math
import signal
import sys
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path
import requests
import numpy as np
from datetime import datetime, timezone
from dotenv import load_dotenv
from prometheus_client import REGISTRY, Counter, Gauge, Histogram, start_http_server
from scripts.ml_pipeline.inference import get_predictor
from sqlalchemy import create_engine, text
from app.ml import feature_contract as contract

load_dotenv()

# Redis contract (PROJECT_NOTES.md, services/engine/docs/api.md): one immutable hash
# per snapshot plus a pointer written last, then a Pub/Sub event.
POINTER_KEY = "traffic:latest"
BATCH_KEY_PREFIX = "traffic:batch:"
PUBLISHED_CHANNEL = "traffic.published"
HSET_BATCH_SIZE = 2000
ACTIVE_GRAPH_PATH = Path("/data/active_graph.json")

_DEFAULT = object()  # "construct from environment" marker for MLTrafficBridge

WEATHER_URL = "https://api.open-meteo.com/v1/forecast"
WEATHER_ATTEMPTS = 3
WEATHER_BACKOFF_SECONDS = 0.5  # doubles after each failed attempt
WEATHER_TIMEOUT_SECONDS = 3
WEATHER_CACHE_SECONDS = 300

DEFAULT_METRICS_PORT = 9101

logger = logging.getLogger("ecoroute.ml")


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


@dataclass(frozen=True)
class PublishResult:
    version: str
    edges: int


def build_feature_matrix(edge_ids, edge_attributes, instant, rain_mm, temperature_2m):
    """Model input rows for edge_ids via the shared feature contract.

    edge_attributes maps edge id -> (road_category, speed_limit_kmh); missing
    edges get the contract defaults for an unknown category. instant must be
    timezone-aware; time features use Asia/Kolkata.
    """
    edges = [contract.edge_features(*edge_attributes.get(edge_id, (None, None))) for edge_id in edge_ids]
    return np.array(contract.feature_rows(instant, edges, rain_mm, temperature_2m), dtype=np.float64)


def publish_snapshot(client, values, metadata, ttl, batch_size=HSET_BATCH_SIZE) -> int:
    """Publish one traffic snapshot; returns the number of Pub/Sub receivers.

    1. HSET traffic:batch:<version> in batches and EXPIRE it, pipelined without
       MULTI, so Redis is never blocked by one large transaction. Readers do not
       look at the hash until the pointer names it.
    2. SET traffic:latest last, only after the whole hash is written.
    3. PUBLISH traffic.published with the same metadata JSON.
    A failure before step 2 leaves the previous pointer in place; the partial
    hash is unreferenced and expires.
    """
    if not values:
        raise ValueError("Refusing to publish an empty traffic snapshot")
    key = BATCH_KEY_PREFIX + metadata["traffic_version"]
    items = list(values.items())
    with client.pipeline(transaction=False) as pipe:
        for start in range(0, len(items), batch_size):
            pipe.hset(key, mapping=dict(items[start:start + batch_size]))
        pipe.expire(key, ttl)
        pipe.execute()
    payload = json.dumps(metadata, separators=(",", ":"))
    client.set(POINTER_KEY, payload, ex=ttl)
    return client.publish(PUBLISHED_CHANNEL, payload)


class MLTrafficBridge:
    def __init__(self, redis_client=_DEFAULT, predictor=_DEFAULT, db_engine=_DEFAULT, *,
                 active_graph_path=ACTIVE_GRAPH_PATH, http_get=requests.get, sleep=time.sleep):
        """Dependencies default to the environment; pass objects (or None for
        unused ones) to run without Redis, PostGIS or the ONNX model."""
        if redis_client is _DEFAULT:
            redis_client = redis.Redis(
                host=os.getenv("REDIS_HOST") or 'localhost',
                port=int(os.getenv("REDIS_CONTAINER_PORT") or 6379),
                decode_responses=True
            )
        self.r = redis_client

        if predictor is _DEFAULT:
            predictor = get_predictor(os.path.join("app", "ml", "traffic_model.onnx"))
        self.predictor = predictor

        if db_engine is _DEFAULT:
            db_url = os.getenv("DATABASE_URL")
            if not db_url:
                raise ValueError("DATABASE_URL must be configured; do not use hardcoded credentials")
            db_engine = create_engine(db_url)
        self.engine = db_engine

        self.active_graph_path = Path(active_graph_path)
        self.http_get = http_get
        self.sleep = sleep

        # In-memory weather cache (5-minute TTL)
        self._weather_cache = None
        self._weather_cache_time = 0

    def connection_verification(self) -> bool:
        try:
            return self.r.ping()
        except redis.ConnectionError:
            return False

    def _active_graph(self) -> dict:
        return json.loads(self.active_graph_path.read_text(encoding='utf-8'))

    def fetch_all_edge_ids(self) -> list[int]:
        """Live PostGIS edges, or demo snapshot IDs when database is empty."""
        if self.engine is not None:
            with self.engine.connect() as conn:
                rows = conn.execute(text("SELECT id FROM edges ORDER BY id")).fetchall()
            if rows:
                return [row.id for row in rows]
        graph = self._active_graph()
        if graph['source'] != 'synthetic-demo':
            return []
        with (Path(graph['directory'])/'edges.csv').open(newline='',encoding='utf-8') as fp:
            return [int(row['edge_id']) for row in csv.DictReader(fp)]

    def load_edge_attributes(self, edge_ids) -> dict:
        """edge id -> (road_category, speed_limit_kmh) from PostGIS, or from the
        synthetic demo graph when the database has no roads."""
        edge_attributes = {}
        if self.engine is not None:
            with self.engine.connect() as conn:
                query = text("SELECT id, road_category, speed_limit FROM edges WHERE id = ANY(:ids)")
                for row in conn.execute(query, {"ids": edge_ids}):
                    edge_attributes[row.id] = (str(row.road_category) if row.road_category else None,
                                               row.speed_limit)
        if not edge_attributes and edge_ids:
            try:
                graph = self._active_graph()
                if graph['source'] == 'synthetic-demo':
                    with (Path(graph['directory'])/'edges.csv').open(newline='',encoding='utf-8') as fp:
                        for row in csv.DictReader(fp):
                            edge_attributes[int(row['edge_id'])] = (
                                row['road_class'] or None, float(row['speed_limit_kph'] or 0) or None)
            except (OSError,KeyError,ValueError):
                pass
        return edge_attributes

    def get_current_weather(self, lat: float = contract.PUNE_LATITUDE,
                            lon: float = contract.PUNE_LONGITUDE) -> tuple[float, float]:
        """
        Current precipitation (mm) and temperature (C) for Pune from Open-Meteo.
        Successful results are cached for 5 minutes. Connection errors, timeouts
        and non-200 responses are retried WEATHER_ATTEMPTS times with exponential
        backoff; after that the contract defaults are used and nothing is cached,
        so the next cycle tries again.
        """
        current_ts = time.time()
        if self._weather_cache is not None and (current_ts - self._weather_cache_time < WEATHER_CACHE_SECONDS):
            return self._weather_cache

        url = (f"{WEATHER_URL}?latitude={lat}&longitude={lon}"
               "&current=temperature_2m,precipitation")
        delay = WEATHER_BACKOFF_SECONDS
        last_error = None
        for attempt in range(1, WEATHER_ATTEMPTS + 1):
            try:
                res = self.http_get(url, timeout=WEATHER_TIMEOUT_SECONDS)
                if res.status_code == 200:
                    current_data = res.json().get("current", {})
                    rain = float(current_data.get("precipitation", contract.DEFAULT_RAIN_MM))
                    temp = float(current_data.get("temperature_2m", contract.DEFAULT_TEMPERATURE_C))
                    self._weather_cache = (rain, temp)
                    self._weather_cache_time = current_ts
                    return rain, temp
                last_error = f"HTTP {res.status_code}"
            except (requests.RequestException, OSError, ValueError) as error:
                last_error = f"{type(error).__name__}: {error}"
            log_event(logger, logging.INFO, "weather_fetch_attempt_failed", attempt=attempt, error=last_error)
            if attempt < WEATHER_ATTEMPTS:
                self.sleep(delay)
                delay *= 2

        log_event(logger, logging.WARNING, "weather_fetch_failed", attempts=WEATHER_ATTEMPTS,
                  error=last_error, rain_mm=contract.DEFAULT_RAIN_MM,
                  temperature_2m=contract.DEFAULT_TEMPERATURE_C)
        self.on_weather_failure()
        return contract.DEFAULT_RAIN_MM, contract.DEFAULT_TEMPERATURE_C

    def on_weather_failure(self):
        """Hook for metrics; no-op by default."""

    def update_edge_weights(self, edgeIDs: list[int], edge_attributes=None, now=None) -> PublishResult:
        now = now or datetime.now(timezone.utc)

        # Real-time weather fetched live via Open-Meteo API for Pune (@Pranav)
        rain_mm, temperature_2m = self.get_current_weather()

        # 1. Road category and speed per edge: id -> (category, speed)
        if edge_attributes is None:
            edge_attributes = self.load_edge_attributes(edgeIDs)

        # 2. Build the 9-feature matrix (shared contract; IST time features)
        features = build_feature_matrix(edgeIDs, edge_attributes, now, rain_mm, temperature_2m)

        # 3. Execute batch inference
        predictions = self.predictor.predict_batch(features)

        # 4. Publish one IMMUTABLE batch; the latest pointer is written last.
        # This prevents C++ from observing a mixture of old/new factor values.
        values = {}
        for i, edge_id in enumerate(edgeIDs):
            value = float(predictions[i])
            if not math.isfinite(value):
                raise ValueError(f'Nonfinite prediction for edge {edge_id}')
            values[str(edge_id)] = str(round(max(1.0, min(value, 5.0)), 5))
        if len(values) != len(edgeIDs):
            raise ValueError('Duplicate edge identifiers; cannot publish traffic')
        graph = self._active_graph()
        published = int(time.time())
        version = f'ml-{published}-{uuid.uuid4().hex[:8]}'
        ttl = max(900, int(os.getenv('ML_INTERVAL_SECONDS','300'))*3)
        metadata = {
            'graph_version':graph['graph_version'], 'traffic_version':version,
            'valid_from_unix_seconds':max(0,published-120),
            'valid_until_unix_seconds':published+ttl-60}
        publish_snapshot(self.r, values, metadata, ttl)
        return PublishResult(version=version, edges=len(values))

    def run_cycle(self):
        """One prediction/publication cycle; None when there are no edges."""
        all_edges = self.fetch_all_edge_ids()
        if not all_edges:
            log_event(logger, logging.WARNING, "no_edges", detail="no edges in database or demo graph")
            return None
        log_event(logger, logging.INFO, "cycle_start", edges=len(all_edges))
        return self.update_edge_weights(all_edges)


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


def run(bridge, stop_event, interval_seconds, metrics=None):
    """Run cycles until stop_event is set. A stop requested during a cycle lets
    that cycle finish (a snapshot is never half-published by shutdown); the
    wait between cycles is interrupted immediately."""
    while not stop_event.is_set():
        started = time.monotonic()
        result = None
        try:
            result = bridge.run_cycle()
            outcome = "success" if result is not None else "skipped"
            if result is not None:
                log_event(logger, logging.INFO, "snapshot_published",
                          traffic_version=result.version, edges=result.edges)
        except Exception:
            outcome = "failure"
            logger.exception("cycle_failed", extra={"event": "cycle_failed"})
        duration = time.monotonic() - started
        log_event(logger, logging.INFO, "cycle_complete", outcome=outcome, duration_seconds=round(duration, 3))
        if metrics is not None:
            metrics.cycle(outcome, duration, result)
        if stop_event.wait(interval_seconds):
            break


def install_signal_handlers(stop_event):
    def request_stop(signum, frame):
        log_event(logger, logging.INFO, "shutdown_requested", signal=signal.Signals(signum).name)
        stop_event.set()

    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, request_stop)


def main(bridge_factory=MLTrafficBridge, install_signals=True, stop_event=None, registry=None) -> int:
    """Returns the process exit code: 1 if Redis is unreachable, else 0 after a clean stop."""
    bridge = bridge_factory()
    if not bridge.connection_verification():
        log_event(logger, logging.ERROR, "redis_ping_failed")
        return 1
    metrics = ServiceMetrics(registry)
    bridge.on_weather_failure = metrics.weather_failure
    port = int(os.getenv("ML_METRICS_PORT", str(DEFAULT_METRICS_PORT)))
    start_http_server(port, registry=registry if registry is not None else REGISTRY)
    stop_event = stop_event if stop_event is not None else threading.Event()
    if install_signals:
        install_signal_handlers(stop_event)
    interval = int(os.getenv("ML_INTERVAL_SECONDS", "300"))
    log_event(logger, logging.INFO, "worker_started", metrics_port=port, interval_seconds=interval)
    run(bridge, stop_event, interval, metrics)
    log_event(logger, logging.INFO, "worker_stopped")
    return 0


if __name__ == "__main__":
    configure_logging()
    sys.exit(main())
