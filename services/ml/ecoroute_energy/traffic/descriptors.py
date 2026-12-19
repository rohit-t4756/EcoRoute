"""Traffic descriptors (training labels) from real matched edge traversals (Phase 4 output).

Per traversal:
  pace_ratio     duration_s * v_free / length    (1 = free-flow; v_free = the edge's maxspeed,
                                                  tagged or the graph's default; > 1 = slower)
  stops          stop events starting inside the traversal: speed falls below STOP_MS after
                 having been at or above MOVE_MS (hysteresis; VED speed is whole km/h, so a
                 creeping queue would otherwise flicker across STOP_MS)
  idle_s         seconds with speed < STOP_MS (counted from the 1 Hz samples inside the traversal)
  pke_per_m      positive kinetic energy per metre: sum max(0, v_k^2 - v_{k-1}^2) / length  [m/s^2]
  speed_spread   standard deviation of the 1 Hz speeds inside the traversal / v_free
                 (NaN with fewer than MIN_SPREAD_SAMPLES samples)

A pair of consecutive 1 Hz samples (k-1, k) belongs to the traversal that holds sample k, so a
stop or an acceleration spanning an edge boundary is counted once. Consecutive traversals of one
matched chain are recognised by vehicle/trip/segment, route position + 1 and touching times
(the Phase 4 output carries no chain id). The turn taken out of each traversal (`turn_out`, a
graph turn-class code) comes from the next traversal of the chain; NaN at the end of a chain.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

STOP_MS = 0.5             # below this a vehicle counts as stopped [m/s]
MOVE_MS = 2.0             # a new stop needs the vehicle to have reached this since the last one
DWELL_MAX_S = 300.0       # idle beyond this on one edge = non-traffic dwell (parking, drive-through): dropped
MIN_SPREAD_SAMPLES = 3
PACE_RATIO_MAX = 100.0    # clip: e.g. a parked minute on a short edge (recorded in the dataset summary)
PACE_RATIO_MIN = 0.2      # faster than 5x the limit -> treated as a map-matching error, row dropped
TOUCH_S = 1e-3            # consecutive traversals of one chain share entry/exit time

TARGETS = ("pace_ratio", "stops", "idle_s", "pke_per_m", "speed_spread")


def chain_links(df: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """For a frame sorted by veh_id, trip, segment, t_entry_utc: (chain id per row,
    True where the row continues the previous row's chain)."""
    same = (df["veh_id"].to_numpy()[1:] == df["veh_id"].to_numpy()[:-1]) \
        & (df["trip"].to_numpy()[1:] == df["trip"].to_numpy()[:-1]) \
        & (df["segment"].to_numpy()[1:] == df["segment"].to_numpy()[:-1]) \
        & (np.diff(df["route_pos"].to_numpy()) == 1) \
        & (np.abs(df["t_entry_utc"].to_numpy()[1:] - df["t_exit_utc"].to_numpy()[:-1]) < TOUCH_S)
    linked = np.r_[False, same]
    return np.cumsum(~linked) - 1, linked


def turn_codes(arrays: dict) -> tuple[np.ndarray, np.ndarray]:
    """Sorted (in_edge * E + out_edge) keys and their turn-class codes, for lookups."""
    n_e = len(arrays["edge_length_m"])
    key = arrays["turn_in_edge"].astype(np.int64) * n_e + arrays["turn_out_edge"].astype(np.int64)
    order = np.argsort(key)
    return key[order], arrays["turn_class"][order].astype(np.float64)


def lookup_turn(keys: np.ndarray, codes: np.ndarray, n_edges: int, e_in, e_out) -> np.ndarray:
    q = np.asarray(e_in, dtype=np.int64) * n_edges + np.asarray(e_out, dtype=np.int64)
    if len(keys) == 0:
        return np.full(len(q), np.nan)
    i = np.minimum(np.searchsorted(keys, q), len(keys) - 1)
    return np.where(keys[i] == q, codes[i], np.nan)


def descriptors(df: pd.DataFrame, arrays: dict) -> pd.DataFrame:
    """Add chain, turn_out, v_free_ms and the TARGETS columns to a traversal frame.

    Dropped: pace ratio below PACE_RATIO_MIN (mismatch) and idle above DWELL_MAX_S (dwell).
    Pace is clipped at PACE_RATIO_MAX.
    """
    df = df.sort_values(["veh_id", "trip", "segment", "t_entry_utc"], kind="stable").reset_index(drop=True)
    chain, linked = chain_links(df)
    edge = df["edge"].to_numpy()
    n_e = len(arrays["edge_length_m"])
    keys, codes = turn_codes(arrays)
    nxt_linked = np.r_[linked[1:], False]
    turn = np.full(len(df), np.nan)
    if nxt_linked.any():
        i = np.flatnonzero(nxt_linked)
        turn[i] = lookup_turn(keys, codes, n_e, edge[i], edge[i + 1])
    v_free = arrays["edge_maxspeed_kmh"][edge].astype(np.float64) / 3.6
    length = df["match_length_m"].to_numpy()

    # flatten the 1 Hz samples in chain order; sample k is at speed_t0_utc + k
    n = df["speed_1hz"].map(len).to_numpy()
    owner = np.repeat(np.arange(len(df)), n)
    v = np.concatenate([np.asarray(s, dtype=np.float64) for s in df["speed_1hz"]]) if n.sum() else np.zeros(0)
    first = np.r_[0, np.cumsum(n)[:-1]]
    k = np.arange(len(v)) - np.repeat(first, n)
    t = np.repeat(df["speed_t0_utc"].to_numpy(), n) + k
    ch = chain[owner]
    prev_ok = np.r_[False, (ch[1:] == ch[:-1]) & (np.abs(np.diff(t) - 1.0) < 1e-6)]
    stopped = v < STOP_MS
    # last decisive state before each sample (1 moving, 0 stopped), within a run of continuous samples
    run = np.cumsum(~prev_ok)
    state = np.where(v >= MOVE_MS, 1.0, np.where(stopped, 0.0, np.nan))
    idx = np.where(np.isfinite(state), np.arange(len(v)), -1)
    last = np.maximum.accumulate(np.r_[-1, idx[:-1]]) if len(v) else idx
    run_start = np.r_[0, np.flatnonzero(np.diff(run)) + 1] if len(v) else idx
    first_of_run = np.repeat(run_start, np.diff(np.r_[run_start, len(v)]))
    before = np.where(last >= first_of_run, state[np.maximum(last, 0)], 1.0)  # run start: unknown -> moving
    stop_start = stopped & (before == 1.0)
    dke = np.where(prev_ok, np.maximum(0.0, v ** 2 - np.r_[0.0, v[:-1]] ** 2), 0.0)

    def per_row(x):
        return np.bincount(owner, weights=x.astype(np.float64), minlength=len(df))

    s1, s2 = per_row(v), per_row(v ** 2)
    mean = np.divide(s1, n, out=np.zeros(len(df)), where=n > 0)
    var = np.divide(s2, n, out=np.zeros(len(df)), where=n > 0) - mean ** 2
    spread = np.where(n >= MIN_SPREAD_SAMPLES, np.sqrt(np.maximum(var, 0.0)) / v_free, np.nan)

    pace = df["duration_s"].to_numpy() * v_free / length
    out = df.drop(columns=["speed_1hz"])
    out["chain"] = chain
    out["turn_out"] = turn
    out["v_free_ms"] = v_free
    out["pace_ratio"] = np.minimum(pace, PACE_RATIO_MAX)
    out["pace_clipped"] = pace > PACE_RATIO_MAX
    out["stops"] = per_row(stop_start)
    out["idle_s"] = per_row(stopped)
    out["pke_per_m"] = per_row(dke) / length
    out["speed_spread"] = spread
    keep = np.isfinite(pace) & (pace >= PACE_RATIO_MIN) & (length > 0) & (out["idle_s"].to_numpy() <= DWELL_MAX_S)
    return out[keep].reset_index(drop=True)
