"""Road-load physics on 1 Hz traces.

A trace has n speed samples one second apart; the physics runs on its n-1
intervals with the mid-interval speed v = (v0 + v1)/2 and a = v1 - v0. With
this pairing the inertial work sums exactly to the kinetic-energy change.

    F = m (1 + delta) a + m g (Crr cos(theta) + sin(theta)) + 1/2 rho CdA v_air |v_air|
    Crr = (crr0 + crr1 v) x surface x wet x snow x tyre-temperature factors
    v_air = v + headwind,   headwind = wind * cos(wind_from - heading)
    P_wheel = F v
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .atmosphere import air_density, pressure_from_altitude
from .constants import G
from .profiles import Profile, environment


@dataclass
class Trace:
    speed_ms: np.ndarray
    grade: np.ndarray | float = 0.0          # rise/run
    bearing_deg: np.ndarray | float = 0.0    # direction of travel, clockwise from north
    altitude_m: np.ndarray | float = 0.0
    surface: str | np.ndarray = "unknown"   # ecoroute.graph/1 surface class, or one per sample

    def intervals(self) -> dict:
        v = np.asarray(self.speed_ms, float)
        if v.ndim != 1 or len(v) < 2 or (v < 0).any():
            raise ValueError("speed_ms must be a 1-D array of >= 2 non-negative samples")
        n = len(v)

        def mid(x):
            x = np.broadcast_to(np.asarray(x, float), (n,))
            return (x[:-1] + x[1:]) / 2

        return {"v": (v[:-1] + v[1:]) / 2, "a": np.diff(v), "grade": mid(self.grade),
                "bearing": np.broadcast_to(np.asarray(self.bearing_deg, float), (n,))[:-1],
                "altitude": mid(self.altitude_m)}


@dataclass
class Weather:
    temp_c: float = 20.0
    pressure_pa: float | None = None         # surface pressure; None -> ISA from altitude
    rel_humidity: float = 0.0
    wind_ms: float = 0.0
    wind_from_deg: float = 0.0               # meteorological: direction the wind blows from
    precip_mm_h: float = 0.0
    snowfall_cm_h: float = 0.0
    solar_w_m2: float = 0.0


def surface_factor(surface) -> float | np.ndarray:
    """Rolling-resistance multiplier of a surface class name, or of an array of names."""
    table = environment()["road"]["surface_crr_factor"]
    if isinstance(surface, str):
        if surface not in table:
            raise ValueError(f"unknown surface class {surface!r}")
        return table[surface]
    names, inv = np.unique(np.asarray(surface, dtype=str), return_inverse=True)
    unknown = [n for n in names if n not in table]
    if unknown:
        raise ValueError(f"unknown surface class {unknown[0]!r}")
    return np.array([table[n] for n in names], float)[inv.ravel()]


def crr_factor(surface, w: Weather) -> float | np.ndarray:
    road = environment()["road"]
    f = surface_factor(surface)
    if w.precip_mm_h >= road["wet_precip_mm_h"]:
        f *= road["wet_crr_factor"]
    if w.snowfall_cm_h >= road["snow_cm_h"]:
        f *= road["snow_crr_factor"]
    tyre = 1.0 + road["tyre_temp_coeff_per_k"] * max(0.0, 20.0 - w.temp_c)
    return f * min(tyre, road["tyre_temp_factor_max"])


def headwind(w: Weather, bearing_deg) -> np.ndarray:
    return w.wind_ms * np.cos(np.radians(w.wind_from_deg - np.asarray(bearing_deg, float)))


def road_load(p: Profile, iv: dict, w: Weather, surface="unknown") -> dict:
    """`surface`: one class name, or one per interval."""
    v, a, grade = iv["v"], iv["a"], iv["grade"]
    theta = np.arctan(grade)
    pressure = w.pressure_pa if w.pressure_pa is not None else pressure_from_altitude(iv["altitude"])
    rho = air_density(w.temp_c, pressure, w.rel_humidity)
    moving = v > 0
    m = p.mass_kg
    crr = (p.crr0 + p.crr1_s_per_m * v) * crr_factor(surface, w)
    v_air = v + headwind(w, iv["bearing"])
    f_roll = np.where(moving, m * G * np.cos(theta) * crr, 0.0)
    f_aero = np.where(moving, 0.5 * rho * p.cda_m2 * v_air * np.abs(v_air), 0.0)
    f_grade = np.where(moving, m * G * np.sin(theta), 0.0)
    f_inertia = m * (1.0 + p.rotating_mass_factor) * a
    force = f_roll + f_aero + f_grade + f_inertia
    return {"force": force, "p_wheel": force * v, "f_roll": f_roll, "f_aero": f_aero,
            "f_grade": f_grade, "f_inertia": f_inertia, "rho": np.broadcast_to(rho, v.shape)}
