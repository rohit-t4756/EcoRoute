"""Single source of the traffic model's feature definitions (SRS FR-TRAF-4).

Training (scripts/ml_pipeline/fetch_pune_data.py, train_and_export.py) and
serving (scripts/ml_pipeline/inference.py, app/ml_service.py) import this
module. Changing anything here changes the model's input contract: retrain and
re-export the model with it.

Time features are always computed in Asia/Kolkata local time. Before this
module existed, training hours came from GMT archive timestamps while serving
used IST (a 5.5 h skew).
"""
from __future__ import annotations

from datetime import datetime
from typing import Mapping, Optional, Sequence
from zoneinfo import ZoneInfo

TIMEZONE_NAME = "Asia/Kolkata"
TIMEZONE = ZoneInfo(TIMEZONE_NAME)

# Pune (Shivaji Nagar) weather location used for training and serving.
PUNE_LATITUDE = 18.5204
PUNE_LONGITUDE = 73.8567

# Used when live weather is unavailable.
DEFAULT_RAIN_MM = 0.0
DEFAULT_TEMPERATURE_C = 28.0

# Column order of the 9-feature model input.
FEATURE_ORDER: tuple = (
    "hour",
    "day_of_week",
    "is_peak_hour",
    "road_type",
    "speed_limit_kmh",
    "lanes",
    "is_oneway",
    "rain_mm",
    "temperature_2m",
)

# Local hours 08-11 and 17-21 (Pune morning and evening rush).
PEAK_HOURS = frozenset({8, 9, 10, 11, 17, 18, 19, 20, 21})

# database/init.sql road_category enum -> model road_type tier. Tier 2 is
# "arterial / major corridor" in the training archetypes (FC Road, JM Road),
# so arterial_roads maps to 2. The other keys are aliases the old inference
# helper accepted.
ROAD_TIER: Mapping[str, int] = {
    "alleyways": 0,
    "rural_roads": 0,
    "local": 0,
    "district_roads": 1,
    "secondary": 1,
    "arterial_roads": 2,
    "express_and_highways": 2,
    "highways": 2,
    "expressway": 2,
    "motorway": 2,
}
# Unknown or missing categories are treated as secondary roads.
DEFAULT_TIER = 1

# Tier -> (speed_limit_kmh, lanes, is_oneway), used when the graph lacks them.
# These are assumptions, not observed OSM tags.
TIER_DEFAULTS: Mapping[int, tuple] = {
    0: (30.0, 1, 0),
    1: (50.0, 2, 0),
    2: (80.0, 3, 1),
}


def is_peak_hour(hour: int) -> int:
    return 1 if int(hour) in PEAK_HOURS else 0


def local_time(instant: datetime) -> datetime:
    """The instant in Asia/Kolkata. Naive datetimes are ambiguous and rejected."""
    if instant.tzinfo is None or instant.utcoffset() is None:
        raise ValueError("Time features need a timezone-aware datetime.")
    return instant.astimezone(TIMEZONE)


def time_features(instant: datetime) -> tuple:
    """(hour, day_of_week with Monday=0, is_peak_hour) in Asia/Kolkata."""
    local = local_time(instant)
    return local.hour, local.weekday(), is_peak_hour(local.hour)


def road_tier(category: Optional[str]) -> int:
    if not category:
        return DEFAULT_TIER
    return ROAD_TIER.get(str(category).strip().lower(), DEFAULT_TIER)


def edge_features(category: Optional[str], speed_limit_kmh: Optional[float]) -> dict:
    """Road features for one edge; tier defaults fill what the graph lacks."""
    tier = road_tier(category)
    default_speed, lanes, oneway = TIER_DEFAULTS[tier]
    speed = float(speed_limit_kmh) if speed_limit_kmh else default_speed
    return {"road_type": tier, "speed_limit_kmh": speed, "lanes": lanes, "is_oneway": oneway}


def feature_row(instant: datetime, edge: Mapping[str, float], rain_mm: float,
                temperature_2m: float) -> list:
    """One model input row in FEATURE_ORDER."""
    hour, day_of_week, peak = time_features(instant)
    values = {
        "hour": hour,
        "day_of_week": day_of_week,
        "is_peak_hour": peak,
        "road_type": edge["road_type"],
        "speed_limit_kmh": edge["speed_limit_kmh"],
        "lanes": edge["lanes"],
        "is_oneway": edge["is_oneway"],
        "rain_mm": float(rain_mm),
        "temperature_2m": float(temperature_2m),
    }
    return [values[name] for name in FEATURE_ORDER]


def feature_rows(instant: datetime, edges: Sequence[Mapping[str, float]], rain_mm: float,
                 temperature_2m: float) -> list:
    return [feature_row(instant, edge, rain_mm, temperature_2m) for edge in edges]
