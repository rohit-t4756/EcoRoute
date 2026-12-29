"""Direct generator: the physics serving path from predicted traffic descriptors (no surrogate).

Per edge, from the traffic model's expected travel time T, stops s and idle time I:
  cruise speed  v_c solves  L / v_c + s k v_c = T - I,  k = (1/a + 1/d) / 2   (a stop-and-go cycle from
                v_c costs k v_c seconds more than cruising its distance; a, d = profile accel/decel),
                capped at 1.2 x the speed limit and the curve limit, at least 1 m/s;
  energy        E = P_cruise(v_c) L / v_c + s (E_cycle(v_c) - P_cruise D_cycle / v_c) + I P_idle,
the expected energy of cruising plus s stop-and-go cycles plus idling (linear in s, so fractional
expected stops are exact in expectation). One synthesized 1 Hz trace per edge holds all three parts
(cruise, a full stop cycle with idle, cruise); the physics runs on it once with the edge's grade,
altitude, bearing, surface and the weather. Stops are attributed to the edge they start on, so the
re-acceleration is charged to the stopping edge and per-edge energies add up along a route.
"""
from __future__ import annotations

import math

import numpy as np

from ..physics import Trace, Weather
from ..profiles import Profile, environment
from ..simulate import simulate

CRUISE_N, IDLE_N = 5, 5
SPEED_CAP_FACTOR = 1.2
MIN_SPEED_MS = 1.0


def cruise_speed(length_m, time_s, idle_s, stops, a, d, v_cap):
    """Vectorised v_c (see module docstring)."""
    length_m, stops = np.asarray(length_m, float), np.maximum(np.asarray(stops, float), 0.0)
    k = 0.5 * (1.0 / a + 1.0 / d)
    t_move = np.maximum(np.asarray(time_s, float) - np.maximum(np.asarray(idle_s, float), 0.0),
                        length_m / np.maximum(v_cap, MIN_SPEED_MS))
    sk = stops * k
    disc = t_move ** 2 - 4.0 * sk * length_m
    with np.errstate(divide="ignore", invalid="ignore"):
        root = (t_move - np.sqrt(np.maximum(disc, 0.0))) / (2.0 * sk)
        v = np.where(sk > 1e-9, np.where(disc >= 0, root, t_move / (2.0 * sk)), length_m / t_move)
    return np.clip(v, MIN_SPEED_MS, np.maximum(v_cap, MIN_SPEED_MS))


def _ramp(v_from: float, step: float) -> list[float]:
    out, v = [], v_from
    while v - step > 0:
        v -= step
        out.append(v)
    return out


def edge_trace(v_c: float, a: float, d: float) -> tuple[np.ndarray, slice, slice, np.ndarray]:
    """(speeds, cruise intervals, idle intervals, cycle-interval mask) of the per-edge trace."""
    down = _ramp(v_c, d)
    up = _ramp(v_c, a)[::-1]
    v = [v_c] * CRUISE_N + down + [0.0] * IDLE_N + up + [v_c] * CRUISE_N
    n_int = len(v) - 1
    c0 = CRUISE_N + len(down)               # index of the first idle sample
    idle = slice(c0, c0 + IDLE_N - 1)
    cycle = np.zeros(n_int, bool)
    cycle[CRUISE_N - 1:c0] = True           # v_c -> ... -> 0
    cycle[c0 + IDLE_N - 1:c0 + IDLE_N + len(up)] = True  # 0 -> ... -> v_c
    return np.array(v), slice(0, CRUISE_N - 1), idle, cycle


def edge_energy(p: Profile, w: Weather, *, length_m: float, time_s: float, stops: float, idle_s: float,
                v_limit_ms: float, min_radius_m: float, grade: float, altitude_m: float, bearing_deg: float,
                surface: str) -> dict:
    """Expected fuel_mj and battery_mj (net terminal) on one edge."""
    a, d = p.accel_ms2, p.decel_ms2
    cap = SPEED_CAP_FACTOR * v_limit_ms
    if math.isfinite(min_radius_m):
        cap = min(cap, math.sqrt(environment()["trace"]["lateral_accel_ms2"] * min_radius_m))
    v_c = float(cruise_speed(length_m, time_s, idle_s, stops, a, d, cap))
    v, cruise, idle, cycle = edge_trace(v_c, a, d)
    r = simulate(p, Trace(v, grade=grade, bearing_deg=bearing_deg, altitude_m=altitude_m, surface=surface), w)
    pi = r.per_interval
    fuel = pi["fuel_w"].astype(float)
    corr = r.fuel_mj * 1e6 - fuel.sum()
    if corr:
        pos = np.maximum(pi["p_wheel"], 0.0)
        fuel = fuel + corr * (pos / pos.sum() if pos.sum() > 0 else 1.0 / len(pos))
    eb = pi["battery_eff"]
    batt = np.where(pi["cell_w"] > 0, pi["cell_w"] * eb, pi["cell_w"] / eb)
    if p.kind == "hev":
        batt = np.zeros_like(batt)  # charge sustaining: the SOC change is already in the fuel
    dist_cycle = float(pi["v"][cycle].sum())
    out = {}
    for name, e in (("fuel_mj", fuel), ("battery_mj", batt)):
        p_cruise = float(e[cruise].mean())
        e_cycle = float(e[cycle].sum())
        p_idle = float(e[idle].mean())
        total = p_cruise * length_m / v_c + max(stops, 0.0) * (e_cycle - p_cruise * dist_cycle / v_c) \
            + max(idle_s, 0.0) * p_idle
        out[name] = total / 1e6
    out["cruise_ms"] = v_c
    return out


def predict_frame(p_of_row, w_of_row, x, traffic, geom, edge_ids) -> dict[str, np.ndarray]:
    """Direct-generator energy for feature rows `x` with traffic predictions `traffic`
    (columns time_s_mean, stops_mean, idle_s_mean). p_of_row(i) / w_of_row(i) give the profile and
    weather of row i."""
    n = len(x)
    fuel, batt = np.empty(n), np.empty(n)
    L = x["length_m"].to_numpy(float)
    vlim = x["maxspeed_kmh"].to_numpy(float) / 3.6
    rad = x["min_radius_m"].to_numpy(float)
    t, s, idle = (traffic[c].to_numpy(float) for c in ("time_s_mean", "stops_mean", "idle_s_mean"))
    e = np.asarray(edge_ids, np.int64)
    for i in range(n):
        r = edge_energy(p_of_row(i), w_of_row(i), length_m=L[i], time_s=t[i], stops=s[i], idle_s=idle[i],
                        v_limit_ms=vlim[i], min_radius_m=rad[i], grade=geom.grade[e[i]],
                        altitude_m=geom.altitude_m[e[i]], bearing_deg=geom.bearing_deg[e[i]],
                        surface=geom.surface[e[i]])
        fuel[i], batt[i] = r["fuel_mj"], r["battery_mj"]
    return {"fuel_mj": fuel, "battery_mj": batt}
