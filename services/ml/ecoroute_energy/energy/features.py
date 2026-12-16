"""Serving-time features of the Phase 6 energy models.

The traffic model's features (static edge features, turn out, local hour of week, weather; no
location and no edge id) plus the physical weather terms the energy depends on: air density (from
temperature, surface pressure and humidity; ISA pressure from the edge's altitude when no pressure
is given), the headwind component along the edge, and solar radiation. The surrogate adds the
profile's parameters (vehicles.PROFILE_FEATURES).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..atmosphere import air_density, pressure_from_altitude
from ..traffic.features import CATEGORICAL, FEATURES as TRAFFIC_FEATURES
from .vehicles import PROFILE_FEATURES

PHYSICAL = ("rho_kg_m3", "headwind_ms", "solar_w_m2")
FEATURES = TRAFFIC_FEATURES + PHYSICAL
SURROGATE_FEATURES = FEATURES + PROFILE_FEATURES
RESIDUAL_FEATURES = FEATURES
__all__ = ["CATEGORICAL", "FEATURES", "PHYSICAL", "SURROGATE_FEATURES", "RESIDUAL_FEATURES", "add_physical"]


def add_physical(x: pd.DataFrame, geom, edge_ids: np.ndarray, wx: dict) -> pd.DataFrame:
    """x: traffic feature frame; wx: arrays temp_c, pressure_pa (NaN/None -> ISA at the edge's
    altitude), rel_humidity (0..1), wind_ms, wind_from_deg, solar_w_m2."""
    n = len(x)

    def arr(k, default):
        v = wx.get(k)
        a = np.full(n, default, np.float64) if v is None else np.asarray(v, np.float64).copy()
        return np.where(np.isfinite(a), a, default)

    alt = geom.altitude_m[edge_ids]
    p = np.asarray(wx.get("pressure_pa", np.full(n, np.nan)), np.float64)
    p = np.where(np.isfinite(p), p, pressure_from_altitude(alt))
    rho = air_density(arr("temp_c", 15.0), p, arr("rel_humidity", 0.0))
    head = arr("wind_ms", 0.0) * np.cos(np.radians(arr("wind_from_deg", 0.0) - geom.bearing_deg[edge_ids]))
    x = x.copy()
    x["rho_kg_m3"] = rho
    x["headwind_ms"] = head
    x["solar_w_m2"] = arr("solar_w_m2", 0.0)
    return x
