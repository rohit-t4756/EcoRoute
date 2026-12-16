"""Phase 6 tables from the Phase 4 traversals.

reality table  one row per usable traversal (same filters as the Phase 5 traffic table) with
               measured energy, the physics energy of the vehicle's own profile on its own real
               trace (uncalibrated template parameters: the table does not depend on calibration;
               energy.calibrate derives calibrated fuel from it), serving-time features and the
               holdout split.
generator set  the physics generator on real traces only: sampled chains of every split x one
               jittered profile per powertrain family x sampled weather; labels are physics energy.
               Holdout chains are generated too (for "vs generator" evaluation) and keep their split.

Energy columns are MJ per traversal: fuel energy (LHV) and net battery terminal energy.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from ..physics import Weather
from ..traces import holdout as H
from ..traffic.dataset import ODO_RATIO_RANGE, WEIGHT_RANGE_M
from ..traffic.descriptors import descriptors
from ..traffic.features import WEATHER_COLUMNS, edge_table, feature_frame, graph_enums
from . import features as F
from .chains import OUTPUTS, EdgeGeometry, simulate_frame, sort_traversals, weather_of
from .vehicles import FAMILIES, family_profiles, jittered, ved_profile

REALITY_SCHEMA = "ecoroute.energy-reality/1"
GENERATOR_SCHEMA = "ecoroute.energy-generator/1"
PHEV_CD_SHARE = 0.5     # a PHEV chain is charge-depleting if battery energy > this share of the total
KEEP = ("veh_id", "trip", "segment", "chain", "edge", "route_pos", "t_entry_utc", "duration_s",
        "match_length_m", "odo_ratio", "powertrain", "month", "mid_lat", "mid_lon", "split", "elapsed_s")
# Sampled weather for the generator set (ASSUMPTION: wide uniform ranges so the surrogate covers
# climates beyond the recorded region; precipitation and snowfall stay as recorded because they
# also shaped the real traffic in the trace)
WEATHER_SAMPLING = {"temp_c": (-25.0, 42.0), "pressure_kpa": (70.0, 104.0), "rel_humidity": (0.0, 1.0),
                    "wind_ms": (0.0, 12.0), "solar_w_m2": (0.0, 1000.0), "solar_zero_share": 0.4}


def _traversal_files(traversal_dir) -> list[Path]:
    files = sorted(Path(traversal_dir).glob("veh*.parquet"))
    if not files:
        raise FileNotFoundError(f"no veh*.parquet in {traversal_dir}")
    return files


def global_chain_ids(df: pd.DataFrame) -> np.ndarray:
    """Chain ids unique across vehicles (descriptors() numbers chains per vehicle file)."""
    return pd.MultiIndex.from_arrays([df["veh_id"], df["chain"]]).factorize()[0]


def _elapsed(df: pd.DataFrame) -> np.ndarray:
    """Seconds since the first traversal entry of the same trip (a proxy for time since engine start)."""
    start = df.groupby(["veh_id", "trip"])["t_entry_utc"].transform("min")
    return (df["t_entry_utc"] - start).to_numpy()


def _features(d: pd.DataFrame, edges: pd.DataFrame, geom: EdgeGeometry, wx: dict[str, np.ndarray] | None = None):
    """Serving-time features (energy.features.FEATURES) for traversal rows `d`.
    wx: weather columns overriding the recorded weather (generator set)."""
    rec = d[[f"wx_{k}" for k in WEATHER_COLUMNS]].set_axis(list(WEATHER_COLUMNS.values()), axis=1)
    if wx is not None:
        rec = rec.assign(temp_c=wx["temp_c"], wind_ms=wx["wind_ms"])
    x = feature_frame(edges, d["edge"], d["turn_out"], d["local_hour_of_week"], rec)
    if wx is None:
        hpa = d["wx_surface_pressure"].to_numpy(np.float64)
        wx = {"temp_c": d["wx_temperature_2m"].to_numpy(np.float64), "pressure_pa": hpa * 100,
              "rel_humidity": d["wx_relative_humidity_2m"].to_numpy(np.float64) / 100,
              "wind_ms": d["wx_wind_speed_10m"].to_numpy(np.float64),
              "wind_from_deg": d["wx_wind_direction_10m"].to_numpy(np.float64),
              "solar_w_m2": d["wx_shortwave_radiation"].to_numpy(np.float64)}
    return F.add_physical(x, geom, d["edge"].to_numpy(np.int64), wx)


def _measured(d: pd.DataFrame) -> pd.DataFrame:
    fuel = d["fuel_mj"].to_numpy(np.float64)
    batt = d["battery_kwh"].to_numpy(np.float64) * 3.6
    pt = d["powertrain"].to_numpy()
    fuel = np.where(pt == "EV", 0.0, fuel)
    batt = np.where(np.isin(pt, ["ICE", "HEV"]), 0.0, batt)
    return pd.DataFrame({"meas_fuel_mj": fuel, "meas_battery_mj": batt, "fuel_source": d["fuel_source"].to_numpy()})


def _phev_modes(df: pd.DataFrame) -> dict[int, str]:
    """Charge-depleting / charge-sustaining per chain of a PHEV, from the measured energy split."""
    g = df.assign(b=df["battery_kwh"].fillna(0) * 3.6, f=df["fuel_mj"].fillna(0)).groupby("chain_local")[["b", "f"]].sum()
    tot = g["b"] + g["f"]
    return {int(c): ("cd" if t > 0 and b > PHEV_CD_SHARE * t else "cs") for c, b, t in zip(g.index, g["b"], tot)}


def _filter(tv: pd.DataFrame, arrays: dict) -> pd.DataFrame:
    d = descriptors(tv, arrays)
    return d[d["odo_ratio"].between(*ODO_RATIO_RANGE)].reset_index(drop=True)


def _check_split(manifest: dict, df: pd.DataFrame) -> None:
    split = H.split_of(manifest, df["veh_id"], df["month"], df["mid_lat"], df["mid_lon"])
    if not np.array_equal(split.astype(str), df["split"].to_numpy().astype(str)):
        raise ValueError("traversal split column disagrees with the holdout manifest")


def _write(df: pd.DataFrame, out_path, summary: dict) -> dict:
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(out, index=False)
    summary["sha256"] = hashlib.sha256(out.read_bytes()).hexdigest()
    out.with_suffix(".json").write_text(json.dumps(summary, indent=2) + "\n")
    return summary


def build_reality(traversal_dir, graph_dir, holdout_path, static_dir, out_path, log=print) -> dict:
    from ecoroute_graph import read_snapshot
    from ..traces.ved import load_static
    meta, arrays = read_snapshot(graph_dir)
    manifest = H.load_manifest(holdout_path)
    static = load_static(static_dir)
    edges, geom = edge_table(arrays), EdgeGeometry.from_snapshot(meta, arrays)
    parts, n_in = [], 0
    for i, f in enumerate(_traversal_files(traversal_dir)):
        tv = pd.read_parquet(f)
        if tv.empty:
            continue
        if set(tv["graph_version"]) != {meta["graph_version"]}:
            raise ValueError(f"{f.name}: traversals were matched on another graph version")
        n_in += len(tv)
        tv = sort_traversals(tv)
        st = static.loc[int(tv["veh_id"].iloc[0])]
        modes = _phev_modes(tv) if st["powertrain"] == "PHEV" else {}

        def choose(rows, st=st, modes=modes):
            mode = modes.get(int(rows["chain_local"].iloc[0])) if modes else None
            return ved_profile(st, mode, calibrated=False), weather_of(rows.iloc[0])

        tv = simulate_frame(tv, choose, geom, prefix="phys_")
        tv["elapsed_s"] = _elapsed(tv)
        tv["group"] = _groups(tv, st["powertrain"], modes)
        tv["displacement_l"] = st["displacement_l"]
        tv["mass_kg"] = ved_profile(st, "cs" if st["powertrain"] == "PHEV" else None, calibrated=False).mass_kg
        d = _filter(tv, arrays)
        x = _features(d, edges, geom)
        cols = list(KEEP) + ["group", "displacement_l", "mass_kg"] + [f"phys_{k}" for k in OUTPUTS]
        parts.append(pd.concat([d[cols], _measured(d), x], axis=1))
        if (i + 1) % 50 == 0:
            log(f"  {i + 1} vehicles")
    df = pd.concat(parts, ignore_index=True)
    df["chain"] = global_chain_ids(df)
    _check_split(manifest, df)
    df["weight"] = df["match_length_m"].clip(*WEIGHT_RANGE_M)
    summary = {"schema": REALITY_SCHEMA, "rows": len(df), "traversals_in": n_in,
               "rows_by_group_split": {f"{a}/{b}": int(n) for (a, b), n in df.groupby(["group", "split"]).size().items()},
               "graph_version": meta["graph_version"], "graph_enums": graph_enums(meta),
               "holdout_id": manifest["id"], "features": list(F.FEATURES),
               "phev_cd_share": PHEV_CD_SHARE, "filters": {"odo_ratio": list(ODO_RATIO_RANGE)}}
    return _write(df, out_path, summary)


def _groups(tv: pd.DataFrame, powertrain: str, modes: dict) -> np.ndarray:
    """Comparison group per traversal: ice, hev, phev_cd, phev_cs, bev."""
    if powertrain == "PHEV":
        return np.array([f"phev_{modes.get(int(c), 'cs')}" for c in tv["chain_local"]], dtype=object)
    return np.full(len(tv), {"ICE": "ice", "HEV": "hev", "EV": "bev"}[powertrain], dtype=object)


def sample_weather(rng: np.random.Generator, recorded: Weather) -> Weather:
    s = WEATHER_SAMPLING
    solar = 0.0 if rng.random() < s["solar_zero_share"] else rng.uniform(*s["solar_w_m2"])
    return Weather(temp_c=rng.uniform(*s["temp_c"]), pressure_pa=rng.uniform(*s["pressure_kpa"]) * 1000,
                   rel_humidity=rng.uniform(*s["rel_humidity"]), wind_ms=rng.uniform(*s["wind_ms"]),
                   wind_from_deg=rng.uniform(0, 360), precip_mm_h=recorded.precip_mm_h,
                   snowfall_cm_h=recorded.snowfall_cm_h, solar_w_m2=solar)


def build_generator(traversal_dir, graph_dir, holdout_path, out_path, *, chain_share=0.35, seed=11,
                    families=tuple(FAMILIES), log=print) -> dict:
    """Generator set: per sampled chain and family, one jittered profile of the family (calibrated
    parameters where available) and one sampled weather; rows are the chain's usable traversals
    with physics labels."""
    from ecoroute_graph import read_snapshot
    from .vehicles import PROFILE_FEATURES, profile_features
    meta, arrays = read_snapshot(graph_dir)
    manifest = H.load_manifest(holdout_path)
    edges, geom = edge_table(arrays), EdgeGeometry.from_snapshot(meta, arrays)
    pids = {fam: family_profiles(fam) for fam in families}
    rng = np.random.default_rng(seed)
    parts = []
    for i, f in enumerate(_traversal_files(traversal_dir)):
        tv = pd.read_parquet(f)
        if tv.empty:
            continue
        tv = sort_traversals(tv)
        n_chains = int(tv["chain_local"].max()) + 1
        picked = rng.random(n_chains) < chain_share
        tv = tv[picked[tv["chain_local"].to_numpy()]].reset_index(drop=True)
        if tv.empty:
            continue
        for fam in families:
            draws = {}

            def choose(rows, fam=fam, draws=draws):
                c = int(rows["chain_local"].iloc[0])
                p = jittered(pids[fam][rng.integers(len(pids[fam]))], rng)
                w = sample_weather(rng, weather_of(rows.iloc[0]))
                draws[c] = (p, w)
                return p, w

            g = simulate_frame(tv.copy(), choose, geom, prefix="gen_")
            g["elapsed_s"] = 0.0
            d = _filter(g, arrays)
            if d.empty:
                continue
            c = d["chain_local"].to_numpy()
            ok = np.array([int(k) in draws for k in c])
            d = d[ok].reset_index(drop=True)
            c = d["chain_local"].to_numpy()
            ws = [draws[int(k)][1] for k in c]
            wx = {"temp_c": np.array([w.temp_c for w in ws]), "pressure_pa": np.array([w.pressure_pa for w in ws]),
                  "rel_humidity": np.array([w.rel_humidity for w in ws]), "wind_ms": np.array([w.wind_ms for w in ws]),
                  "wind_from_deg": np.array([w.wind_from_deg for w in ws]), "solar_w_m2": np.array([w.solar_w_m2 for w in ws])}
            x = _features(d, edges, geom, wx)
            pf = pd.DataFrame([profile_features(draws[int(k)][0]) for k in c])[list(PROFILE_FEATURES)]
            prof = pd.DataFrame({"family": fam, "profile_id": [draws[int(k)][0].id for k in c]})
            labels = d[[f"gen_{k}" for k in OUTPUTS]]
            parts.append(pd.concat([d[list(KEEP)], prof, labels, x, pf], axis=1))
        if (i + 1) % 50 == 0:
            log(f"  {i + 1} vehicles")
    df = pd.concat(parts, ignore_index=True)
    df["chain"] = global_chain_ids(df)
    _check_split(manifest, df)
    df["weight"] = df["match_length_m"].clip(*WEIGHT_RANGE_M)
    summary = {"schema": GENERATOR_SCHEMA, "rows": len(df), "chain_share": chain_share, "seed": seed,
               "rows_by_family_split": {f"{a}/{b}": int(n) for (a, b), n in df.groupby(["family", "split"]).size().items()},
               "profiles": {fam: pids[fam] for fam in families}, "weather_sampling": WEATHER_SAMPLING,
               "graph_version": meta["graph_version"], "graph_enums": graph_enums(meta),
               "holdout_id": manifest["id"], "label_source": "physics generator on real VED speed traces"}
    return _write(df, out_path, summary)
