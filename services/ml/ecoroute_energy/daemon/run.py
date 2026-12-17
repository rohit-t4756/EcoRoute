"""One energy-daemon cycle (Phase 7): graph snapshot + time -> immutable energy snapshot.

  1. read the graph snapshot;
  2. weather for a coarse grid over the graph (daemon.weather), one hour, flagged fallback;
  3. traffic descriptors per edge (TrafficProvider; the learned model by default);
  4. per edge: time_s (mean, p10, p90), expected stops (display only); per (profile, carrier)
     channel: energy (mean, p10, p90) from the serving path chosen by the Phase 6 gate (the
     surrogate); per turn: the turn-class time and energy deltas; per profile: the trip-level
     cold-start table;
  5. write the snapshot (daemon.snapshot): manifest.json + float32 arrays.

Turns. Both models take the turn out of the edge as a feature. Edge arrays assume the vehicle
leaves straight on; a turn's delta is the in-edge value when leaving through that turn minus the
straight-on value (0 for straight turns). A route's total is the sum of its edges plus the deltas of
the turns it takes. Junction stops are in the edge traversal only, so nothing is counted twice.

Energy channels. A channel is one energy carrier of one profile, in MJ:
  fuel  fuel energy (LHV), tank-to-wheel; CO2 = MJ x the fuel's factor (none for LPG: not sourced);
  grid  electricity at the plug: the models' net battery-terminal energy -> cell energy with the
        one-way battery efficiency at the edge's temperature (thermal.battery_efficiency; division
        when discharging, multiplication when charging) -> / charger efficiency (as simulate()
        does); CO2 = MJ x the configured grid factor (none if not configured). Can be negative
        (net regeneration).
Charge-sustaining hybrids (HEV, PHEV-CS) have one fuel channel (SOC-neutral fuel); PHEV-CD has fuel
and grid; BEV has grid.

Quantiles are per-edge marginals (not additive along a route). Nothing here schedules cycles,
publishes snapshots or serves metrics: that is infrastructure (docs/redesign/plan.md, Phase 7).
"""
from __future__ import annotations

import time
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from ..energy import coldstart
from ..energy.features import add_physical
from ..energy.vehicles import family_of, profile_features
from ..fuels import BOUNDARY_ELECTRICITY, BOUNDARY_FUEL, get_fuel
from ..profiles import load_profile, profile_ids, validation
from ..thermal import battery_efficiency
from ..traffic.features import FEATURES as TRAFFIC_FEATURES, edge_table, feature_frame, local_hour_of_week
from . import snapshot, weather as W

STATS = ("mean", "p10", "p90")
TIME_SIGMA_SPATIAL = 0.10
TIME_SIGMA_SOURCE = ("traffic model card (Phase 5): +9.5 % total travel-time bias on the spatial holdout "
                     "(unseen roads), +2-3 % on new vehicles and months; transfer beyond the recorded region unvalidated")
DEFAULT_TEMP_C = 15.0   # where the weather has no temperature (as energy.features.add_physical does)


def parse_time(s: str | None) -> float:
    """ISO 8601 (Z, offset or naive = UTC) -> unix seconds; None -> now."""
    if s is None:
        return time.time()
    d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()


def battery_to_grid_mj(terminal_mj: np.ndarray, p, temp_c: np.ndarray) -> np.ndarray:
    eb = battery_efficiency(p, temp_c)
    cell = np.where(terminal_mj > 0, terminal_mj / eb, terminal_mj * eb)
    return cell / p.charger_eff


def _channel(pid: str, p, carrier: str, row: int, grid_g_per_kwh: float | None) -> dict:
    if carrier == "fuel_mj":
        f = get_fuel(p.fuel)
        return {"row": row, "profile": pid, "carrier": "fuel", "fuel": p.fuel, "unit": "MJ", "boundary": BOUNDARY_FUEL,
                "co2_g_per_mj": f.co2_g_per_mj, "co2_basis": f.co2_basis,
                "co2_note": "ok" if f.co2_g_per_mj is not None else f"no sourced CO2 factor for {p.fuel}",
                "sale_unit": f.unit, "lhv_mj_per_sale_unit": f.lhv_mj_per_unit}
    return {"row": row, "profile": pid, "carrier": "grid", "fuel": "electricity", "unit": "MJ",
            "boundary": BOUNDARY_ELECTRICITY,
            "co2_g_per_mj": None if grid_g_per_kwh is None else grid_g_per_kwh / 3.6,
            "co2_basis": None if grid_g_per_kwh is None else f"configured grid factor {grid_g_per_kwh} g/kWh",
            "co2_note": "ok" if grid_g_per_kwh is not None else "grid factor not set",
            "kwh_per_mj": 1 / 3.6, "charger_eff": p.charger_eff,
            "battery_cell_mj_per_mj": p.charger_eff}


def run_once(graph_dir, out_dir, *, traffic, surrogate, at: float | None = None, profiles=None,
             weather_provider=W.open_meteo, grid_g_per_kwh: float | None = None, max_weather_points: int = 400,
             validation_table: dict | None = None, cold_start_cal: dict | None = None, log=print) -> dict:
    from ecoroute_graph import read_snapshot
    from ..energy.chains import EdgeGeometry
    t0 = time.perf_counter()
    timing, last = {}, [t0]

    def lap(name):
        now = time.perf_counter()
        timing[name] = round(now - last[0], 3)
        last[0] = now
        log(f"{name}: {timing[name]:.1f} s")

    t_utc = time.time() if at is None else float(at)
    hour = int(np.floor(t_utc / 3600) * 3600)
    profiles = list(profiles or profile_ids())
    val = validation_table if validation_table is not None else validation()
    cal = cold_start_cal if cold_start_cal is not None else coldstart.load()
    sur_version = surrogate.manifest.get("version")
    val_matches = val.get("surrogate_version") == sur_version
    for pid in profiles:
        v = val.get("profiles", {}).get(pid)
        if v is None:
            raise KeyError(f"{pid}: no entry in the validation table (energy_validation.json)")
        if v["serving_path"] != "surrogate" or v.get("residual_group"):
            raise NotImplementedError(f"{pid}: serving path {v['serving_path']!r} / residual {v.get('residual_group')!r}"
                                      " is not implemented in run-once (the Phase 6 gate chose the surrogate, no residual)")

    # 1. graph
    meta, A = read_snapshot(graph_dir)
    n_e, n_t = len(A["edge_from"]), len(A["turn_in_edge"])
    straight = meta["enums"]["turn_class"].index("straight")
    edges = edge_table(A)
    geom = EdgeGeometry.from_snapshot(meta, A)
    f, to = A["edge_from"].astype(np.int64), A["edge_to"].astype(np.int64)
    mid_lat = (A["node_lat"][f] + A["node_lat"][to]) / 2.0
    mid_lon = (A["node_lon"][f] + A["node_lon"][to]) / 2.0
    how = local_hour_of_week(mid_lat, mid_lon, t_utc)
    lap("graph")

    # 2. weather
    grid = W.grid_for(mid_lat, mid_lon, max_points=max_weather_points)
    wres = W.fetch(weather_provider, grid.points, t_utc, log)
    wx = W.edge_weather(wres, grid, geom.altitude_m)
    lap("weather")

    # features: every edge left straight on, and every distinct (edge, non-straight turn class)
    ids = np.arange(n_e)
    wx_traffic = pd.DataFrame({k: wx[k] for k in ("temp_c", "precip_mm_h", "snowfall_cm_h", "wind_ms")})
    xb = add_physical(feature_frame(edges, ids, np.full(n_e, straight, float), how, wx_traffic), geom, ids, wx)
    t_in, t_cls = A["turn_in_edge"].astype(np.int64), A["turn_class"].astype(np.int64)
    turned = t_cls != straight
    keys, inv = np.unique(t_in[turned] * 256 + t_cls[turned], return_inverse=True)
    p_edge, p_cls = keys // 256, keys % 256
    xp = xb.iloc[p_edge].reset_index(drop=True)
    xp["turn_out"] = p_cls.astype(float)

    def per_turn(pair_values: np.ndarray) -> np.ndarray:
        out = np.zeros(n_t)
        out[turned] = pair_values[inv.ravel()]
        return out

    # 3. traffic
    tb = traffic.predict(xb[list(TRAFFIC_FEATURES)], edge_ids=ids, t_utc=t_utc)
    tp = traffic.predict(xp[list(TRAFFIC_FEATURES)], edge_ids=p_edge, t_utc=t_utc)
    arrays = {f"edge_time_s_{s}": tb[f"time_s_{s}"].to_numpy() for s in STATS}
    arrays["edge_time_s_p10"] = np.minimum(arrays["edge_time_s_p10"], arrays["edge_time_s_mean"])
    arrays["edge_time_s_p90"] = np.maximum(arrays["edge_time_s_p90"], arrays["edge_time_s_mean"])
    arrays["edge_stops_mean"] = tb["stops_mean"].to_numpy()
    arrays["turn_time_delta_s"] = per_turn(tp["time_s_mean"].to_numpy() - tb["time_s_mean"].to_numpy()[p_edge])
    lap("traffic")

    # 4. energy per (profile, carrier) channel
    temp_e = np.where(np.isfinite(xb["temp_c"].to_numpy()), xb["temp_c"].to_numpy(), DEFAULT_TEMP_C)
    arrays["edge_temp_c"] = temp_e   # ambient used by the models; the router picks the cold-start value with it
    channels, prof_out = [], {}
    e_rows = {s: [] for s in STATS}
    d_rows = []
    for pid in profiles:
        p = load_profile(pid)
        fam = family_of(p)
        pf = profile_features(p)
        pb = surrogate.predict(fam, xb.assign(**pf))
        pp = surrogate.predict(fam, xp.assign(**pf), stats=("mean",))
        rows = []
        for carrier in surrogate.manifest["carriers"][fam]:
            if carrier == "fuel_mj":
                conv = lambda e, t: np.maximum(np.asarray(e, float), 0.0)  # noqa: E731  (fuel is never negative)
            else:
                conv = lambda e, t, p=p: battery_to_grid_mj(np.asarray(e, float), p, t)  # noqa: E731
            raw_mean = pb[f"{carrier}_mean"].to_numpy()
            st = {s: conv(pb[f"{carrier}_{s}"].to_numpy(), temp_e) for s in STATS}
            widened = int(np.sum((st["p10"] > st["mean"]) | (st["p90"] < st["mean"])))
            st["p10"], st["p90"] = np.minimum(st["p10"], st["mean"]), np.maximum(st["p90"], st["mean"])
            for s in STATS:
                e_rows[s].append(st[s])
            # the models see only the braking part of a turn (re-acceleration is on the next edge,
            # averaged over all arrivals), so a raw delta can be a net credit; slowing for a turn and
            # speeding up again never yields energy, and credits create negative-energy loops that
            # break shortest paths (e.g. u-turns at both ends of a short edge). Clip at 0, counted.
            delta = per_turn(conv(pp[f"{carrier}_mean"].to_numpy(), temp_e[p_edge])
                             - conv(raw_mean[p_edge], temp_e[p_edge]))
            turns_clipped = int(np.sum(delta < 0))
            d_rows.append(np.maximum(delta, 0.0))
            rows.append(len(channels))
            channels.append(_channel(pid, p, carrier, len(channels), grid_g_per_kwh) | {
                "edges_clipped_negative_fuel": int(np.sum(raw_mean < 0)) if carrier == "fuel_mj" else 0,
                "edges_interval_widened_to_mean": widened, "turns_clipped_negative_delta": turns_clipped})
        v = val["profiles"][pid]
        status = v["validation_status"]
        if not val_matches:
            status = f"NOT VALIDATED FOR THIS SURROGATE VERSION (validated: {val.get('surrogate_version')}); {status}"
        prof_out[pid] = {"vehicle_class": p.vehicle_class, "powertrain": p.powertrain, "kind": p.kind, "family": fam,
                         "channels": rows, "validation_status": status, "sigma_sys": v["sigma_sys"],
                         "sigma_sys_source": v["sigma_sys_source"], "serving_path": v["serving_path"],
                         "co2_available": all(channels[r]["co2_g_per_mj"] is not None for r in rows),
                         "charge_sustaining": p.kind == "hev"}
        log(f"energy {pid}: {len(rows)} channel(s)")
    for s in STATS:
        arrays[f"edge_energy_mj_{s}"] = np.vstack(e_rows[s])
    arrays["turn_energy_delta_mj"] = np.vstack(d_rows)
    lap("energy")
    cold = coldstart.table(profiles, cal)
    lap("cold_start")

    # 5. write
    valid_from, valid_until = W.hour_window(hour)
    tm = getattr(traffic, "manifest", {}) or {}
    manifest = {
        "graph": {"graph_version": meta["graph_version"], "edges": n_e, "turns": n_t,
                  "edge_order_sha256": snapshot.order_sha256(A["edge_from"], A["edge_to"]),
                  "turn_order_sha256": snapshot.order_sha256(A["turn_in_edge"], A["turn_out_edge"]),
                  "enums": {"turn_class": meta["enums"]["turn_class"]}},
        "requested_time_utc": W.iso(t_utc), "valid_from_utc": valid_from, "valid_until_utc": valid_until,
        "validity_note": "the inputs are hourly (local hour of week per edge, weather hour); the window is that hour",
        "computed_at_utc": W.iso(time.time()),
        "weather": wres.summary() | {"grid_spacing_deg": grid.spacing_deg, "max_points": max_weather_points},
        "time": {"unit": "s", "vehicle_independent": True, "sigma_sys_spatial": TIME_SIGMA_SPATIAL,
                 "sigma_sys_source": TIME_SIGMA_SOURCE},
        "models": {"serving_path": "surrogate",
                   "traffic": {"provider": getattr(traffic, "name", type(traffic).__name__), "version": tm.get("version"),
                               "validation_status": getattr(traffic, "validation_status", None)},
                   "surrogate": {"version": sur_version, "validation_status": surrogate.manifest.get("validation_status")},
                   "calibration_id": val.get("calibration_id"), "residual": None,
                   "cold_start_id": cal["id"]},
        "validation": {"surrogate_version_validated": val.get("surrogate_version"), "surrogate_version_used": sur_version,
                       "matches": val_matches, "source": "Phase 6 gate (energy_validation.json)"},
        "channels": channels,
        "profiles": prof_out,
        "cold_start": cold | {"ranking": "trip-level term: added to route totals, never to edge weights"},
        "options": {"grid_g_per_kwh": grid_g_per_kwh},
        "conventions": {
            "edge_arrays": "graph edge order; shape (edges,) or (channels, edges) in C order",
            "turn_arrays": "graph turn-table order; shape (turns,) or (channels, turns)",
            "turn_base": "edge values assume the vehicle leaves the edge straight on",
            "turn_delta": "in-edge value leaving through this turn minus the straight-on value (0 for straight turns); "
                          "route total = sum of its edges + sum of the deltas of the turns taken",
            "quantiles": "per-edge marginal p10/p90 (mean and quantiles are separate models; the interval is "
                         "widened to contain the mean where it did not), not additive along a route",
            "fuel_floor": "fuel channels are clipped at 0 MJ (surrogate noise near zero; counts per channel)",
            "turn_energy_floor": "turn energy deltas are clipped at 0 MJ (a turn is never a net energy credit; "
                                 "counts per channel)",
            "turn_energy_limitation": "the models know only the turn OUT of an edge: a turn delta holds the in-edge "
                                      "part (braking for the turn, often negative); re-acceleration on the next edge "
                                      "is averaged over all arrivals, so the energy cost of turns is understated",
            "stops": "expected stop count per edge: display only, never a weight",
            "temperature": "edge_temp_c: the ambient temperature (degC) the models used per edge; "
                           "selects the cold-start value at the trip origin",
            "energy_sign": "grid channels can be negative (net regeneration)",
        },
        "timing_s": timing,
    }
    body = snapshot.write(out_dir, arrays, manifest, version_keys=(
        "graph", "valid_from_utc", "weather", "models", "channels", "profiles", "cold_start", "options"))
    log(f"energy snapshot {body['energy_version']} -> {out_dir} ({time.perf_counter() - t0:.1f} s)")
    return body
