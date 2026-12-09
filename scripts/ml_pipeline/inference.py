import os
import sys
from pathlib import Path

import numpy as np
import onnxruntime as ort
import psycopg2

if __package__ in (None, ""):
    # Run as a script: make the repository root importable for app.ml.
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from app.ml import feature_contract as contract


def map_road_category_to_tier(road_category: str) -> int:
    """Database road_category -> model road_type tier (app/ml/feature_contract.py)."""
    return contract.road_tier(road_category)


def fetch_edges_from_db():
    """
    Fetches edges from the PostgreSQL database (edges table).
    Extracts road attributes (speed limit, category, tier, lanes, one-way) for Shivaji Nagar, Pune.
    """
    dbname = os.getenv("POSTGRES_DB", "ecoroute")
    user = os.getenv("POSTGRES_USER", "postgres")
    password = os.getenv("POSTGRES_PASSWORD", "postgres")
    host = os.getenv("POSTGRES_HOST", "localhost")
    port = os.getenv("POSTGRES_HOST_PORT", "5432")
    
    edges_data = []
    
    try:
        conn = psycopg2.connect(
            dbname=dbname,
            user=user,
            password=password,
            host=host,
            port=port,
            connect_timeout=3
        )
        cur = conn.cursor()
        cur.execute("SELECT id, speed_limit, road_category FROM edges;")
        rows = cur.fetchall()
        for row in rows:
            edge_id, speed_limit, road_category = row
            # Tier defaults (assumptions) fill attributes the table lacks.
            features = contract.edge_features(road_category, speed_limit)
            edges_data.append({"edge_id": edge_id, "road_category": road_category, **features})
        cur.close()
        conn.close()
        return edges_data
    except Exception:
        # Fallback sample edges matching Shivaji Nagar Pune road types
        mock_pune_edges = [
            {"id": 101, "name": "Narrow Market Lane", "speed_limit_kmh": 20, "road_category": "alleyways", "lanes": 1, "is_oneway": 0},
            {"id": 102, "name": "Residential Access", "speed_limit_kmh": 30, "road_category": "rural_roads", "lanes": 1, "is_oneway": 0},
            {"id": 103, "name": "Connecting Collector Road", "speed_limit_kmh": 40, "road_category": "district_roads", "lanes": 2, "is_oneway": 0},
            {"id": 104, "name": "Arterial Road (Two-Way)", "speed_limit_kmh": 50, "road_category": "arterial_roads", "lanes": 2, "is_oneway": 0},
            {"id": 105, "name": "FC Road (Major One-Way)", "speed_limit_kmh": 50, "road_category": "arterial_roads", "lanes": 3, "is_oneway": 1},
            {"id": 106, "name": "Old Pune-Mumbai Highway", "speed_limit_kmh": 80, "road_category": "express_and_highways", "lanes": 4, "is_oneway": 1},
        ]
        for edge in mock_pune_edges:
            tier = map_road_category_to_tier(edge["road_category"])
            edges_data.append({
                "edge_id": edge["id"],
                "name": edge["name"],
                "speed_limit_kmh": edge["speed_limit_kmh"],
                "road_category": edge["road_category"],
                "road_type": tier,
                "lanes": edge["lanes"],
                "is_oneway": edge["is_oneway"]
            })
        return edges_data


class TrafficCongestionPredictor:
    """
    Production helper class to load traffic_model.onnx and perform
    ultra-fast, low-latency inference using ONNX Runtime for Pune traffic.
    """
    def __init__(self, model_path: str = "traffic_model.onnx"):
        resolved_path = None
        candidates = [
            model_path,
            os.path.join("app", "ml", "traffic_model.onnx"),
            os.path.join(os.path.dirname(__file__), "..", "..", "app", "ml", "traffic_model.onnx"),
            os.path.join(os.path.dirname(__file__), "traffic_model.onnx"),
        ]
        for candidate in candidates:
            if candidate and os.path.exists(candidate):
                resolved_path = os.path.abspath(candidate)
                break
                
        if not resolved_path:
            raise FileNotFoundError(
                f"ONNX model file not found at '{model_path}'. "
                "Ensure traffic_model.onnx exists."
            )
        
        options = ort.SessionOptions()
        options.log_severity_level = 3
        options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        
        self.session = ort.InferenceSession(resolved_path, sess_options=options)
        self.input_name = self.session.get_inputs()[0].name
        self.output_name = self.session.get_outputs()[0].name
        self.num_features = self.session.get_inputs()[0].shape[1]

    def predict(
        self, 
        hour: int, 
        day_of_week: int, 
        road_type: int, 
        rain_mm: float,
        speed_limit_kmh: int = 40,
        lanes: int = 2,
        is_oneway: int = 0,
        temperature_2m: float = contract.DEFAULT_TEMPERATURE_C
    ) -> float:
        """
        Predicts congestion multiplier for a single set of inputs.
        Supports both 4-feature legacy calls and 9-feature Pune enhanced calls.
        """
        is_peak = contract.is_peak_hour(hour)
        
        if self.num_features == 9:
            input_tensor = np.array([[
                hour, 
                day_of_week, 
                is_peak, 
                road_type, 
                speed_limit_kmh, 
                lanes, 
                is_oneway, 
                rain_mm, 
                temperature_2m
            ]], dtype=np.float32)
        else:
            # 4-feature fallback
            input_tensor = np.array([[hour, day_of_week, road_type, rain_mm]], dtype=np.float32)
            
        raw_output = self.session.run([self.output_name], {self.input_name: input_tensor})
        return float(raw_output[0][0][0])

    def predict_batch(self, features: np.ndarray) -> np.ndarray:
        """
        Predicts congestion multipliers for thousands of edges simultaneously.
        """
        input_data = np.asarray(features, dtype=np.float32)
        
        # If passed 4 features to a 9-feature model, pad with intelligent Indian defaults
        if input_data.shape[1] == 4 and self.num_features == 9:
            N = input_data.shape[0]
            hours = input_data[:, 0]
            is_peaks = np.isin(hours, sorted(contract.PEAK_HOURS)).astype(np.float32)
            road_types = input_data[:, 2]

            # Tier defaults from the feature contract
            def tier_default(column):
                return np.select([road_types == tier for tier in contract.TIER_DEFAULTS],
                                 [values[column] for values in contract.TIER_DEFAULTS.values()],
                                 default=contract.TIER_DEFAULTS[contract.DEFAULT_TIER][column])
            speeds, lanes, oneways = tier_default(0), tier_default(1), tier_default(2)
            temps = np.full(N, contract.DEFAULT_TEMPERATURE_C, dtype=np.float32)
            
            # Reconstruct 9-column matrix: [hour, day, is_peak, road_type, speed, lanes, oneway, rain, temp]
            input_data = np.column_stack([
                input_data[:, 0], # hour
                input_data[:, 1], # day
                is_peaks,         # is_peak
                input_data[:, 2], # road_type
                speeds,           # speed_limit_kmh
                lanes,            # lanes
                oneways,          # is_oneway
                input_data[:, 3], # rain_mm
                temps             # temp
            ]).astype(np.float32)

        # Both trained 4-feature and enhanced 9-feature ONNX artifacts are
        # supported. The worker always supplies the richer 9-feature input.
        if input_data.shape[1] == 9 and self.num_features == 4:
            input_data = input_data[:, [0, 1, 3, 7]]  # hour, day, road tier, precipitation
        if input_data.shape[1] != self.num_features:
            raise ValueError(f"Model expects {self.num_features} features, received {input_data.shape[1]}")
        raw_output = self.session.run([self.output_name], {self.input_name: input_data})
        result = np.asarray(raw_output[0], dtype=float).reshape(-1)
        if len(result) != len(input_data) or not np.isfinite(result).all():
            raise ValueError("ONNX predictor returned invalid congestion values")
        return result


_predictor_instance = None

def get_predictor(model_path: str = "traffic_model.onnx") -> TrafficCongestionPredictor:
    global _predictor_instance
    if _predictor_instance is None:
        _predictor_instance = TrafficCongestionPredictor(model_path)
    return _predictor_instance


def predict_congestion(
    hour: int, 
    day_of_week: int, 
    road_type: int, 
    rain_mm: float,
    speed_limit_kmh: int = 40,
    lanes: int = 2,
    is_oneway: int = 0,
    temperature_2m: float = contract.DEFAULT_TEMPERATURE_C
) -> float:
    """
    Standard interface function required by the EcoRoute specification.
    """
    predictor = get_predictor()
    return predictor.predict(
        hour=hour,
        day_of_week=day_of_week,
        road_type=road_type,
        rain_mm=rain_mm,
        speed_limit_kmh=speed_limit_kmh,
        lanes=lanes,
        is_oneway=is_oneway,
        temperature_2m=temperature_2m
    )


if __name__ == "__main__":
    print("=" * 70)
    print("EcoRoute Pune Traffic ONNX Inference Engine Verification")
    print("=" * 70)

    # 1. Fetch edges directly from Shivaji Nagar, Pune database
    print("\n1. Loaded Shivaji Nagar Road Edges:")
    edges = fetch_edges_from_db()
    for e in edges:
        name = e.get("name", f"Edge {e['edge_id']}")
        print(f"   [{e['edge_id']}] {name:<28} | Limit: {e['speed_limit_kmh']} km/h | "
              f"Lanes: {e['lanes']} | OneWay: {e['is_oneway']}")

    # 2. Test Congestion Multipliers at Friday 6:30 PM (Evening Rush Hour) with Rain
    # Weather: Monsoon rain = 4.5 mm, Temp = 26.5 C
    friday_hour = 18
    friday_day = 4
    rain = 4.5
    temp = 26.5

    print(f"\n2. Real-time Inference (Friday 6:30 PM Rush Hour | Monsoon Rain = {rain}mm):")
    for e in edges:
        name = e.get("name", f"Edge {e['edge_id']}")
        cf = predict_congestion(
            hour=friday_hour,
            day_of_week=friday_day,
            road_type=e["road_type"],
            rain_mm=rain,
            speed_limit_kmh=e["speed_limit_kmh"],
            lanes=e["lanes"],
            is_oneway=e["is_oneway"],
            temperature_2m=temp
        )
        print(f"   [{e['edge_id']}] {name:<28} --> Predicted CF: {cf:.3f}")

    print("\nVerification completed successfully!")
