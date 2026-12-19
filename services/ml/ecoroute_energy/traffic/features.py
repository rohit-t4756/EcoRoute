"""Serving-time features of the traffic-state model.

Every feature can be computed for any OSM graph snapshot anywhere in the world, plus a time and
the weather. No location, edge id or region-specific value is used, so a model trained on one
recorded region can be applied elsewhere (with transfer unvalidated, see the model card).

Categorical features are the graph's own enum codes (checked against the snapshot's metadata).
"""
from __future__ import annotations

from datetime import datetime, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

GRAPH_ENUMS = ("edge_highway", "edge_maxspeed_source", "edge_surface", "node_control", "turn_class")

CATEGORICAL = ("highway", "maxspeed_source", "surface", "control_to", "control_from", "turn_out")
NUMERIC = (
    "maxspeed_kmh", "lanes", "oneway", "length_m", "min_radius_m", "curvature_change",
    "mean_grade", "grade_var", "climb_up_per_m", "climb_down_per_m",
    "deg_out_to", "deg_in_to", "deg_out_from",
    "hour_of_week", "hour_of_day", "weekend",
    "temp_c", "precip_mm_h", "snowfall_cm_h", "wind_ms",
)
FEATURES = CATEGORICAL + NUMERIC
RADIUS_CAP_M = 10_000.0   # straight edges (inf radius) are encoded as this
CONTEXT = ("hour_of_week", "temp_c", "precip_mm_h", "snowfall_cm_h", "wind_ms")

# Open-Meteo hourly names -> feature names (wind requested in m/s)
WEATHER_COLUMNS = {"temperature_2m": "temp_c", "precipitation": "precip_mm_h",
                   "snowfall": "snowfall_cm_h", "wind_speed_10m": "wind_ms"}


def graph_enums(meta: dict) -> dict:
    return {k: list(meta["enums"][k]) for k in GRAPH_ENUMS}


def edge_table(arrays: dict) -> pd.DataFrame:
    """Static per-edge features, indexed by edge id."""
    f, t = arrays["edge_from"].astype(np.int64), arrays["edge_to"].astype(np.int64)
    n_nodes = len(arrays["node_lat"])
    out_deg = np.bincount(f, minlength=n_nodes)
    in_deg = np.bincount(t, minlength=n_nodes)
    length = arrays["edge_length_m"].astype(np.float64)
    radius = arrays["edge_min_radius_m"].astype(np.float64)
    ctrl = arrays["node_control"]
    return pd.DataFrame({
        "highway": arrays["edge_highway"].astype(np.float64),
        "maxspeed_source": arrays["edge_maxspeed_source"].astype(np.float64),
        "surface": arrays["edge_surface"].astype(np.float64),
        "control_to": ctrl[t].astype(np.float64),
        "control_from": ctrl[f].astype(np.float64),
        "maxspeed_kmh": arrays["edge_maxspeed_kmh"].astype(np.float64),
        "lanes": arrays["edge_lanes"].astype(np.float64),
        "oneway": arrays["edge_oneway"].astype(np.float64),
        "length_m": length,
        "min_radius_m": np.where(np.isfinite(radius), np.minimum(radius, RADIUS_CAP_M), RADIUS_CAP_M),
        "curvature_change": arrays["edge_curvature_change"].astype(np.float64),
        "mean_grade": arrays["edge_mean_grade"].astype(np.float64),
        "grade_var": arrays["edge_grade_var"].astype(np.float64),
        "climb_up_per_m": arrays["edge_climb_up_m"] / np.maximum(length, 1.0),
        "climb_down_per_m": arrays["edge_climb_down_m"] / np.maximum(length, 1.0),
        "deg_out_to": out_deg[t].astype(np.float64),
        "deg_in_to": in_deg[t].astype(np.float64),
        "deg_out_from": out_deg[f].astype(np.float64),
    })


def feature_frame(edges: pd.DataFrame, edge_ids, turn_out, hour_of_week, weather: pd.DataFrame) -> pd.DataFrame:
    """Rows of FEATURES: static edge features of `edge_ids` + the turn taken out of each edge
    (graph turn-class code, NaN = unknown) + local hour of week (0 = Monday 00:00) + weather with
    columns temp_c, precip_mm_h, snowfall_cm_h, wind_ms (NaN allowed)."""
    x = edges.iloc[np.asarray(edge_ids, dtype=np.int64)].reset_index(drop=True)
    how = np.asarray(hour_of_week, dtype=np.float64)
    x["turn_out"] = np.asarray(turn_out, dtype=np.float64)
    x["hour_of_week"] = how
    x["hour_of_day"] = how % 24
    x["weekend"] = (how >= 5 * 24).astype(np.float64)
    for c in ("temp_c", "precip_mm_h", "snowfall_cm_h", "wind_ms"):
        x[c] = np.asarray(weather[c], dtype=np.float64) if c in weather else np.nan
    return x[list(FEATURES)]


@lru_cache(maxsize=4096)
def _tz_at(lat_r: float, lon_r: float) -> str:  # grid point -> IANA zone name
    name = _finder().timezone_at(lng=lon_r, lat=lat_r)
    return name or "Etc/GMT%+d" % -round(lon_r / 15)  # open sea: nautical offset


@lru_cache(maxsize=1)
def _finder():
    from timezonefinder import TimezoneFinder
    return TimezoneFinder()


def local_hour_of_week(lat, lon, t_utc: float, grid_deg: float = 0.05) -> np.ndarray:
    """Local hour of week (0 = Monday 00:00 local) at each location for one UTC instant.
    Time zones are looked up on a grid of `grid_deg` (zones are coarse; this keeps it fast)."""
    lat, lon = np.atleast_1d(lat).astype(float), np.atleast_1d(lon).astype(float)
    keys = np.c_[np.round(lat / grid_deg) * grid_deg, np.round(lon / grid_deg) * grid_deg]
    uniq, inv = np.unique(keys, axis=0, return_inverse=True)
    instant = datetime.fromtimestamp(t_utc, tz=timezone.utc)
    how = np.empty(len(uniq))
    for i, (a, o) in enumerate(uniq):
        local = instant.astimezone(ZoneInfo(_tz_at(float(a), float(o))))
        how[i] = local.weekday() * 24 + local.hour
    return how[inv.ravel()]
