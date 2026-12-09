import redis
import os
import time
import csv
import json
import uuid
from pathlib import Path
import requests
import numpy as np
from datetime import datetime, timezone
from dotenv import load_dotenv
from scripts.ml_pipeline.inference import get_predictor
from sqlalchemy import create_engine, text
from app.ml import feature_contract as contract

load_dotenv()


def build_feature_matrix(edge_ids, edge_attributes, instant, rain_mm, temperature_2m):
    """Model input rows for edge_ids via the shared feature contract.

    edge_attributes maps edge id -> (road_category, speed_limit_kmh); missing
    edges get the contract defaults for an unknown category. instant must be
    timezone-aware; time features use Asia/Kolkata.
    """
    edges = [contract.edge_features(*edge_attributes.get(edge_id, (None, None))) for edge_id in edge_ids]
    return np.array(contract.feature_rows(instant, edges, rain_mm, temperature_2m), dtype=np.float64)


class MLTrafficBridge:
    def __init__(self):
        # Redis connection setup
        self.r = redis.Redis(
            host = os.getenv("REDIS_HOST") or 'localhost',
            port = int(os.getenv("REDIS_CONTAINER_PORT") or 6379),
            decode_responses = True
        )
        self.pipe = self.r.pipeline(transaction=True)

        # ML predictor setup
        model_path = os.path.join("app", "ml", "traffic_model.onnx")
        self.predictor = get_predictor(model_path)

        # POSTGIS connection setup
        db_url = os.getenv("DATABASE_URL")
        if not db_url:
            raise ValueError("DATABASE_URL must be configured; do not use hardcoded credentials")
        self.engine = create_engine(db_url)

        # In-memory weather cache (5-minute TTL)
        self._weather_cache = None
        self._weather_cache_time = 0

    def connection_verification(self) -> bool:
        try:
            return self.r.ping()
        except redis.ConnectionError:
            return False

    def fetch_all_edge_ids(self) -> list[int]:
        """Live PostGIS edges, or demo snapshot IDs when database is empty."""
        with self.engine.connect() as conn:
            rows = conn.execute(text("SELECT id FROM edges ORDER BY id")).fetchall()
        if rows:
            return [row.id for row in rows]
        graph = json.loads(Path('/data/active_graph.json').read_text(encoding='utf-8'))
        if graph['source'] != 'synthetic-demo':
            return []
        with (Path(graph['directory'])/'edges.csv').open(newline='',encoding='utf-8') as fp:
            return [int(row['edge_id']) for row in csv.DictReader(fp)]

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
            res = requests.get(url, timeout=3)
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

    def update_edge_weights(self, edgeIDs: list[int]):
        now = datetime.now(timezone.utc)

        # Real-time weather fetched live via Open-Meteo API for Pune (@Pranav)
        rain_mm, temperature_2m = self.get_current_weather()

        # 1. Road category and speed per edge from PostGIS: id -> (category, speed)
        edge_attributes = {}
        with self.engine.connect() as conn:
            query = text("SELECT id, road_category, speed_limit FROM edges WHERE id = ANY(:ids)")
            for row in conn.execute(query, {"ids": edgeIDs}):
                edge_attributes[row.id] = (str(row.road_category) if row.road_category else None,
                                           row.speed_limit)

        # In the synthetic demonstration, the DB intentionally has no roads.
        # Use the graph snapshot's actual directed edge IDs and attributes.
        if not edge_attributes and edgeIDs:
            try:
                graph = json.loads(Path('/data/active_graph.json').read_text(encoding='utf-8'))
                if graph['source'] == 'synthetic-demo':
                    with (Path(graph['directory'])/'edges.csv').open(newline='',encoding='utf-8') as fp:
                        for row in csv.DictReader(fp):
                            edge_attributes[int(row['edge_id'])] = (
                                row['road_class'] or None, float(row['speed_limit_kph'] or 0) or None)
            except (OSError,KeyError,ValueError):
                pass

        # 2. Build the 9-feature matrix (shared contract; IST time features)
        features = build_feature_matrix(edgeIDs, edge_attributes, now, rain_mm, temperature_2m)

        # 3. Execute batch inference
        predictions = self.predictor.predict_batch(features)
        
        # 4. Publish one IMMUTABLE batch; the latest pointer is written last.
        # This prevents C++ from observing a mixture of old/new factor values.
        import math
        values = {}
        for i, edge_id in enumerate(edgeIDs):
            value = float(predictions[i])
            if not math.isfinite(value):
                raise ValueError(f'Nonfinite prediction for edge {edge_id}')
            values[str(edge_id)] = str(round(max(1.0, min(value, 5.0)), 5))
        if len(values) != len(edgeIDs):
            raise ValueError('Duplicate edge identifiers; cannot publish traffic')
        graph = json.loads(Path('/data/active_graph.json').read_text(encoding='utf-8'))
        published = int(time.time())
        version = f'ml-{published}-{uuid.uuid4().hex[:8]}'
        ttl = max(900, int(os.getenv('ML_INTERVAL_SECONDS','300'))*3)
        metadata = {
            'graph_version':graph['graph_version'], 'traffic_version':version,
            'valid_from_unix_seconds':max(0,published-120),
            'valid_until_unix_seconds':published+ttl-60}
        key='traffic:batch:'+version
        with self.r.pipeline(transaction=True) as pipe:
            for start in range(0,len(values),2000):
                batch=dict(list(values.items())[start:start+2000])
                pipe.hset(key,mapping=batch)
            pipe.expire(key,ttl)
            # Legacy per-edge keys retained for teammate compatibility (not used by C++).
            for edge_id, factor in values.items():
                pipe.set('edge_weight:'+edge_id,factor,ex=ttl)
            pipe.set('traffic:latest',json.dumps(metadata,separators=(',',':')),ex=ttl)
            pipe.execute()
        return f'Published ML traffic batch {version} for {len(edgeIDs)} directed edges.'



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
                
                all_edges = bridge.fetch_all_edge_ids()
                if not all_edges:
                    print("No edges found in the database. Retrying next cycle.")
                else:
                    print(f"Processing {len(all_edges)} road segments from PostGIS...")
                    result = bridge.update_edge_weights(all_edges)
                    print(f"{result}")
                    
                    # Verify a random edge to prove it worked
                    sample_edge = all_edges[0]
                    val = bridge.r.get(f"edge_weight:{sample_edge}")
                    print(f"Verification -> Edge {sample_edge} CF: {val}")
                    
                    # TODO: Trigger gRPC LoadTrafficSnapshot to C++ engine here
    
            except Exception as e:
                print(f"Worker Error: {e}")
                
            print("Cycle complete. Waiting for next prediction interval...")
            time.sleep(int(os.getenv("ML_INTERVAL_SECONDS", "300")))