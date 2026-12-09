import redis
import os
import time
import csv
import json
import math
import uuid
from dataclasses import dataclass
from pathlib import Path
import requests
import numpy as np
from datetime import datetime, timezone
from dotenv import load_dotenv
from scripts.ml_pipeline.inference import get_predictor
from sqlalchemy import create_engine, text
from app.ml import feature_contract as contract

load_dotenv()

# Redis contract (PROJECT_NOTES.md, routing-engine/docs/api.md): one immutable hash
# per snapshot plus a pointer written last, then a Pub/Sub event.
POINTER_KEY = "traffic:latest"
BATCH_KEY_PREFIX = "traffic:batch:"
PUBLISHED_CHANNEL = "traffic.published"
HSET_BATCH_SIZE = 2000
ACTIVE_GRAPH_PATH = Path("/data/active_graph.json")

_DEFAULT = object()  # "construct from environment" marker for MLTrafficBridge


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
        Fetches real-time precipitation (mm) and temperature (C) for Pune from Open-Meteo API.
        Includes a lightweight 5-minute memory cache to prevent spamming the API.
        """
        current_ts = time.time()
        if self._weather_cache is not None and (current_ts - self._weather_cache_time < 300):
            return self._weather_cache

        url = f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}&current=temperature_2m,precipitation"
        try:
            res = self.http_get(url, timeout=3)
            if res.status_code == 200:
                current_data = res.json().get("current", {})
                rain = float(current_data.get("precipitation", contract.DEFAULT_RAIN_MM))
                temp = float(current_data.get("temperature_2m", contract.DEFAULT_TEMPERATURE_C))
                self._weather_cache = (rain, temp)
                self._weather_cache_time = current_ts
                return rain, temp
        except Exception as e:
            print(f"Weather API notice: {e}. Using fallback defaults.")

        return contract.DEFAULT_RAIN_MM, contract.DEFAULT_TEMPERATURE_C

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
            print("No edges found in the database. Retrying next cycle.")
            return None
        print(f"Processing {len(all_edges)} road segments...")
        return self.update_edge_weights(all_edges)


if __name__ == "__main__":
    bridge = MLTrafficBridge()
    if not bridge.connection_verification():
        print("Redis ping failed. Worker cannot start.")
    else:
        print("Redis ping successful. Starting the ML Traffic worker daemon...")
        # The continuous background worker loop
        while True:
            try:
                print(f"\n--- [{datetime.now().strftime('%H:%M:%S')}] Traffic Update Cycle ---")
                result = bridge.run_cycle()
                if result is not None:
                    print(f"Published ML traffic batch {result.version} for {result.edges} directed edges.")
                    # TODO: Trigger gRPC LoadTrafficSnapshot to C++ engine here

            except Exception as e:
                print(f"Worker Error: {e}")

            print("Cycle complete. Waiting for next prediction interval...")
            time.sleep(int(os.getenv("ML_INTERVAL_SECONDS", "300")))
