"""Edge traversals from a matched chain and a 1 Hz trip.

The route coordinate s(t) is known at matched fixes. Between fixes it follows the
vehicle's own odometer (integrated speed), rescaled to the route distance, so it is
monotone and keeps the measured speed shape. Every route edge whose entry and exit both
fall inside the chain is a full traversal; the partial first/last edges are dropped.
Integrals over fractional entry/exit times interpolate cumulative sums, so splitting
conserves distance, time and energy exactly.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .matching import MatchedChain, odometer
from .ved import Trip1Hz


SMOOTH_FIXES = 5          # running-median window over fix residuals (~25 s at VED's GPS rate)
SCALE_LIMITS = (0.9, 1.1)  # speedometer scale relative to the matched route
DISAGREE_M, DISAGREE_FRAC = 50.0, 0.5  # route vs odometer between fixes: beyond max(m, frac*odo) = mismatch


def mismatched_spans(chain: MatchedChain, speed_ms: np.ndarray) -> list[tuple[float, float]]:
    """Route-coordinate spans between consecutive fixes where the matched route length and the
    vehicle's driven distance disagree by more than max(DISAGREE_M, DISAGREE_FRAC * driven):
    a wrong route or a bad fix. Edges overlapping them are not reported as traversals."""
    o = odometer(speed_ms)[chain.fix_index.astype(int)]
    out = []
    for k in range(len(chain.fix_s) - 1):
        d_s, d_o = chain.fix_s[k + 1] - chain.fix_s[k], o[k + 1] - o[k]
        if np.isfinite(d_o) and abs(d_s - d_o) > max(DISAGREE_M, DISAGREE_FRAC * d_o):
            out.append((float(chain.fix_s[k]), float(chain.fix_s[k + 1])))
    return out


def route_position(chain: MatchedChain, speed_ms: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(sample times, route coordinate) for 1 Hz samples between the chain's first and last fix.

    s(t) = c * odo(t) + offset(odo(t)): the vehicle's own distance (speed integral) scaled by
    c, plus an offset interpolated over odometer distance from running-median-smoothed fix
    residuals. One jittery or stale fix can't then create a speed spike, the offset can't
    change while the vehicle is stopped, and the long-run position still follows the fixes.
    Without a usable speed signal it falls back to linear-in-time between fixes."""
    t_fix = chain.fix_index.astype(int)
    s_fix = np.asarray(chain.fix_s, float)
    t = np.arange(t_fix[0], t_fix[-1] + 1, dtype=float)
    odo_all = odometer(speed_ms)
    o = odo_all[t.astype(int)]
    o_fix = odo_all[t_fix]
    span_s, span_o = s_fix[-1] - s_fix[0], (o_fix[-1] - o_fix[0]) if np.all(np.isfinite(o_fix)) else np.nan
    if not np.isfinite(span_o) or not np.all(np.isfinite(o)) or span_o < 0.5 * span_s or span_s <= 0:
        s = np.interp(t, t_fix, s_fix)
        return t, np.maximum.accumulate(s)
    d_s, d_o = np.diff(s_fix), np.diff(o_fix)
    ok = d_o > 20.0
    c = float(np.clip(np.sum(d_s[ok]) / np.sum(d_o[ok]), *SCALE_LIMITS)) if ok.any() else 1.0
    r = s_fix - c * o_fix
    r_s = pd.Series(r).rolling(SMOOTH_FIXES, center=True, min_periods=1).median().to_numpy(copy=True)
    r_s[0], r_s[-1] = r[0], r[-1]  # chain ends stay on their fixes
    o_k, keep = np.unique(o_fix, return_index=True)  # interp needs increasing x; stops repeat o
    offset = np.interp(o, o_k, r_s[keep])
    s = np.clip(np.maximum.accumulate(c * o + offset), s_fix[0], s_fix[-1])
    return t, s


def _cum(per_second: np.ndarray, t: np.ndarray) -> np.ndarray:
    """Cumulative of a per-second quantity at sample times t (value i covers [i, i+1))."""
    x = np.nan_to_num(per_second[t.astype(int)], nan=0.0)
    return np.r_[0.0, np.cumsum(x[:-1])]


def traversals(chain: MatchedChain, trip: Trip1Hz, edge_length_m: np.ndarray, graph_version: str) -> pd.DataFrame:
    t, s = route_position(chain, trip.speed_ms)
    if len(t) < 2 or s[-1] - s[0] <= 0:
        return pd.DataFrame()
    idx = t.astype(int)
    odo = odometer(trip.speed_ms)[idx]
    cum_fuel = _cum(trip.fuel_mj, t)
    cum_batt = _cum(trip.battery_j, t)
    fuel_ok = _cum(np.isfinite(trip.fuel_mj).astype(float), t)
    batt_ok = _cum(np.isfinite(trip.battery_j).astype(float), t)
    rows = []
    bad = mismatched_spans(chain, trip.speed_ms)
    starts = chain.route_start
    for k, e in enumerate(chain.route):
        s0 = starts[k]
        s1 = s0 + chain.route_length[k]
        if s0 <= s[0] or s1 >= s[-1] or s1 <= s0:
            continue  # partial edge at the chain ends (or zero length)
        if any(s0 < b1 and s1 > b0 for b0, b1 in bad):
            continue  # route and odometer disagree here

        def inv(target):
            # time at which s(t) reaches target (s is non-decreasing: take the first crossing)
            i = int(np.searchsorted(s, target, side="left"))
            i = min(max(i, 1), len(s) - 1)
            ds = s[i] - s[i - 1]
            return t[i - 1] + (0.0 if ds <= 0 else (target - s[i - 1]) / ds)

        t_in, t_out = inv(s0), inv(s1)
        dur = t_out - t_in
        inside = idx[(t >= np.ceil(t_in)) & (t <= np.floor(t_out))]
        f_cover = (np.interp(t_out, t, fuel_ok) - np.interp(t_in, t, fuel_ok)) / dur if dur > 0 else 0.0
        b_cover = (np.interp(t_out, t, batt_ok) - np.interp(t_in, t, batt_ok)) / dur if dur > 0 else 0.0
        d_odo = np.interp(t_out, t, odo) - np.interp(t_in, t, odo)
        fuel = np.interp(t_out, t, cum_fuel) - np.interp(t_in, t, cum_fuel)
        batt = np.interp(t_out, t, cum_batt) - np.interp(t_in, t, cum_batt)
        rows.append({
            "veh_id": trip.veh_id, "trip": trip.trip, "segment": trip.segment,
            "edge": int(e), "route_pos": k, "graph_version": graph_version,
            "t_entry_utc": trip.t0_utc + t_in, "t_exit_utc": trip.t0_utc + t_out, "duration_s": dur,
            "match_length_m": s1 - s0, "edge_length_m": float(edge_length_m[e]),
            "odo_ratio": (s1 - s0) / d_odo if d_odo > 0 else np.nan,
            "fuel_mj": fuel if f_cover >= 0.999 else np.nan, "fuel_coverage": f_cover,
            "fuel_source": _mode(trip.fuel_source[inside]) if len(inside) else 0,
            "battery_kwh": batt / 3.6e6 if b_cover >= 0.999 else np.nan, "battery_coverage": b_cover,
            "oat_c": float(np.nanmean(trip.oat_c[inside])) if len(inside) and np.isfinite(trip.oat_c[inside]).any() else np.nan,
            "ac_w": float(np.nanmean(trip.ac_w[inside])) if len(inside) and np.isfinite(trip.ac_w[inside]).any() else np.nan,
            "heater_w": float(np.nanmean(trip.heater_w[inside])) if len(inside) and np.isfinite(trip.heater_w[inside]).any() else np.nan,
            "speed_1hz": trip.speed_ms[inside].astype(np.float32).tolist(),
            "speed_t0_utc": trip.t0_utc + float(inside[0]) if len(inside) else np.nan,
        })
    return pd.DataFrame(rows)


def _mode(x: np.ndarray) -> int:
    x = x[x > 0]
    return int(np.bincount(x).argmax()) if len(x) else 0
