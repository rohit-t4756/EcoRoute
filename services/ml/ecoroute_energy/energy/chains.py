"""Physics on real traces: one matched chain (consecutive traversals of one trip) -> per-traversal
physics energy, split exactly the way Phase 4 split the measured energy.

A chain's 1 Hz samples (the traversals' `speed_1hz`, sample k at `speed_t0_utc + k`) form one
continuous trace; the physics runs on it once (so inertia, fuel cut and the hybrid's state carry
across edge boundaries). Interval j covers [tau_j, tau_j + 1); its energy is accumulated at sample
times and the cumulative is interpolated at each traversal's fractional entry and exit times, as
Phase 4 does for the measured signals. Before the first and after the last sample the first/last
interval's power is held (the chain's partial seconds at its ends).

Per interval the grade, altitude, bearing and surface are those of the edge holding the interval's
later sample (the Phase 5 convention); the grade is the edge's mean grade (the graph stores no
finer profile). The hybrid's SOC-neutral fuel correction is spread over the chain in proportion to
positive wheel energy, and its battery energy is reported as 0 (charge sustaining). Battery energy is the net energy at the pack terminals (what VED measures,
V x I); simulate()'s cell energy is converted back with the one-way battery efficiency.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from ..physics import Trace, Weather
from ..profiles import Profile
from ..simulate import simulate
from ..traffic.descriptors import chain_links

OUTPUTS = ("fuel_mj", "battery_mj", "engine_on_s", "shaft_mj", "pos_wheel_mj")


@dataclass
class EdgeGeometry:
    """Per-edge physics inputs from a graph snapshot."""
    grade: np.ndarray
    altitude_m: np.ndarray
    bearing_deg: np.ndarray
    surface: np.ndarray          # class names

    @classmethod
    def from_snapshot(cls, meta: dict, arrays: dict) -> "EdgeGeometry":
        f, t = arrays["edge_from"].astype(np.int64), arrays["edge_to"].astype(np.int64)
        elev = arrays["node_elevation_m"].astype(np.float64)
        b0 = np.radians(arrays["edge_bearing_start_deg"].astype(np.float64))
        b1 = np.radians(arrays["edge_bearing_end_deg"].astype(np.float64))
        bearing = np.degrees(np.arctan2(np.sin(b0) + np.sin(b1), np.cos(b0) + np.cos(b1))) % 360
        names = np.array(meta["enums"]["edge_surface"], dtype=object)
        return cls(arrays["edge_mean_grade"].astype(np.float64), (elev[f] + elev[t]) / 2, bearing,
                   names[arrays["edge_surface"].astype(np.int64)])


def weather_of(row) -> Weather:
    """Weather from a traversal row's Open-Meteo columns (wx_*; wind in m/s, pressure in hPa)."""
    def g(k, default):
        v = row.get(k, None)
        return float(v) if v is not None and np.isfinite(v) else default
    hpa = g("wx_surface_pressure", None)
    return Weather(temp_c=g("wx_temperature_2m", 20.0), pressure_pa=hpa * 100 if hpa is not None else None,
                   rel_humidity=g("wx_relative_humidity_2m", 0.0) / 100, wind_ms=g("wx_wind_speed_10m", 0.0),
                   wind_from_deg=g("wx_wind_direction_10m", 0.0), precip_mm_h=g("wx_precipitation", 0.0),
                   snowfall_cm_h=g("wx_snowfall", 0.0), solar_w_m2=g("wx_shortwave_radiation", 0.0))


def chain_samples(rows: pd.DataFrame) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(times, speeds, owner row position) of a chain's 1 Hz samples, duplicates removed."""
    n = rows["speed_1hz"].map(len).to_numpy()
    if n.sum() == 0:
        return np.zeros(0), np.zeros(0), np.zeros(0, np.int64)
    v = np.concatenate([np.asarray(s, np.float64) for s in rows["speed_1hz"]])
    owner = np.repeat(np.arange(len(rows)), n)
    first = np.r_[0, np.cumsum(n)[:-1]]
    t = np.repeat(rows["speed_t0_utc"].to_numpy(np.float64), n) + (np.arange(len(v)) - np.repeat(first, n))
    keep = np.r_[True, np.diff(t) > 0.5]
    return t[keep], v[keep], owner[keep]


def _integrate(t: np.ndarray, per_interval: np.ndarray, t_in: np.ndarray, t_out: np.ndarray) -> np.ndarray:
    """Integral of a per-interval quantity (interval j = [t_j, t_j + 1)) between t_in and t_out."""
    c = np.r_[0.0, np.cumsum(per_interval)]

    def at(x):
        y = np.interp(x, t, c)
        y = np.where(x < t[0], c[0] - (t[0] - x) * per_interval[0], y)
        return np.where(x > t[-1], c[-1] + (x - t[-1]) * per_interval[-1], y)

    return at(t_out) - at(t_in)


def simulate_chain(rows: pd.DataFrame, p: Profile, w: Weather, geom: EdgeGeometry) -> dict[str, np.ndarray] | None:
    """Per-traversal OUTPUTS for one chain (rows in chain order), or None if it has < 2 samples."""
    t, v, owner = chain_samples(rows)
    if len(t) < 2:
        return None
    if np.any(np.abs(np.diff(t) - 1.0) > 1e-6):
        raise ValueError("chain samples are not contiguous at 1 Hz")
    e = rows["edge"].to_numpy(np.int64)[owner]
    tr = Trace(v, grade=geom.grade[e], bearing_deg=geom.bearing_deg[e], altitude_m=geom.altitude_m[e],
               surface=geom.surface[e])
    r = simulate(p, tr, w)
    pi = r.per_interval
    fuel = pi["fuel_w"].astype(np.float64)
    correction = r.fuel_mj * 1e6 - fuel.sum()
    if abs(correction) > 0:
        pos = np.maximum(pi["p_wheel"], 0.0)
        share = pos / pos.sum() if pos.sum() > 0 else np.full(len(pos), 1.0 / len(pos))
        fuel = fuel + correction * share
    eb = pi["battery_eff"]
    cell = pi["cell_w"]
    terminal = np.where(cell > 0, cell * eb, cell / eb)
    if p.kind == "hev":
        terminal = np.zeros_like(terminal)  # charge sustaining: the SOC change is already in the fuel
    t_in = rows["t_entry_utc"].to_numpy(np.float64)
    t_out = rows["t_exit_utc"].to_numpy(np.float64)
    return {
        "fuel_mj": _integrate(t, fuel, t_in, t_out) / 1e6,
        "battery_mj": _integrate(t, terminal, t_in, t_out) / 1e6,
        "engine_on_s": _integrate(t, pi["engine_on"].astype(np.float64), t_in, t_out),
        "shaft_mj": _integrate(t, pi["shaft_w"], t_in, t_out) / 1e6,
        "pos_wheel_mj": _integrate(t, np.maximum(pi["p_wheel"], 0.0), t_in, t_out) / 1e6,
    }


def sort_traversals(df: pd.DataFrame) -> pd.DataFrame:
    df = df.sort_values(["veh_id", "trip", "segment", "t_entry_utc"], kind="stable").reset_index(drop=True)
    df["chain_local"] = chain_links(df)[0]
    return df


def simulate_frame(df: pd.DataFrame, choose, geom: EdgeGeometry, prefix: str = "phys_") -> pd.DataFrame:
    """Add `prefix + OUTPUTS` columns to a traversal frame sorted by sort_traversals.

    choose(chain_rows) -> (Profile, Weather) or None (chain skipped, NaN)."""
    out = {k: np.full(len(df), np.nan) for k in OUTPUTS}
    bounds = np.r_[0, np.flatnonzero(np.diff(df["chain_local"].to_numpy())) + 1, len(df)]
    for a, b in zip(bounds[:-1], bounds[1:]):
        rows = df.iloc[a:b]
        pw = choose(rows)
        if pw is None:
            continue
        res = simulate_chain(rows, pw[0], pw[1], geom)
        if res is None:
            continue
        for k in OUTPUTS:
            out[k][a:b] = res[k]
    for k in OUTPUTS:
        df[prefix + k] = out[k]
    return df
