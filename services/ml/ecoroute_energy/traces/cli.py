"""python -m ecoroute_energy.traces <command>

  convert  --ved data/ved --out data/ved/parquet
  holdout  --ved data/ved --parquet data/ved/parquet --seed N --out <manifest.json>
  build    --ved data/ved --parquet data/ved/parquet --graph <snapshot> --holdout <manifest.json>
           --weather-cache data/weather --out data/ved/traversals [--vehicles N] [--workers N]
"""
from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

from . import holdout as H
from .matching import GraphIndex, MatchParams, match, odometer
from .traversals import traversals
from .ved import FUEL_SOURCES, convert, load_static, local_timezone, resample_trip
from .weather import VARIABLES, WeatherTable


def _extent(parquet_dir) -> tuple[list[float], list[str], tuple[float, float]]:
    lo, hi, months, days = np.array([90.0, 180.0]), np.array([-90.0, -180.0]), set(), []
    files = sorted(Path(parquet_dir).glob("veh*.parquet"))
    for f in files:
        d = pd.read_parquet(f, columns=["lat", "lon", "day_num"])
        a = d[["lat", "lon"]].to_numpy()
        lo, hi = np.minimum(lo, a.min(0)), np.maximum(hi, a.max(0))
        days.append(d["day_num"].to_numpy())
    days = np.unique(np.floor(np.concatenate(days)))
    for dn in days:
        months.add((pd.Timestamp(2017, 11, 1) + pd.to_timedelta(dn - 1, unit="D")).strftime("%Y-%m"))
    return [float(lo[0]), float(lo[1]), float(hi[0]), float(hi[1])], sorted(months), ((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2)


_W = {}


def _init(graph_dir, params):
    from ecoroute_graph import read_snapshot
    meta, arrays = read_snapshot(graph_dir)
    off = arrays["edge_geom_offset"]
    mid = (off[:-1] + off[1:]) // 2
    _W.update(index=GraphIndex(arrays, MatchParams(**params)), meta=meta, arrays=arrays,
              mid_lat=arrays["geom_lat"][mid], mid_lon=arrays["geom_lon"][mid])


def _vehicle(job):
    path, static_row, tz_name = job
    from zoneinfo import ZoneInfo
    tz = ZoneInfo(tz_name)
    df = pd.read_parquet(path)
    a, meta, index = _W["arrays"], _W["meta"], _W["index"]
    out, stats = [], {"rows": len(df), "segments": 0, "fixes": 0, "matched_fixes": 0, "chains": 0}
    for _, g in df.groupby("trip"):
        for seg in resample_trip(g, static_row, tz):
            stats["segments"] += 1
            fixes = np.flatnonzero(seg.gps_fix)
            stats["fixes"] += len(fixes)
            if len(fixes) < 3:
                continue
            for chain in match(index, seg.lon[fixes], seg.lat[fixes], fixes, odometer(seg.speed_ms)):
                stats["chains"] += 1
                stats["matched_fixes"] += len(chain.fix_index)
                tv = traversals(chain, seg, a["edge_length_m"], meta["graph_version"])
                if len(tv):
                    out.append(tv)
    tv = pd.concat(out, ignore_index=True) if out else pd.DataFrame()
    return path.name, static_row.name, tv, stats


def build(args) -> int:
    static = load_static(Path(args.ved) / "raw")
    manifest = H.load_manifest(args.holdout)
    bbox, months, centre = _extent(args.parquet)
    tz = local_timezone(*centre)
    weather = WeatherTable.for_extent(bbox, f"{months[0]}-01",
                                      (pd.Timestamp(months[-1] + "-01") + pd.offsets.MonthEnd(0)).strftime("%Y-%m-%d"),
                                      args.weather_cache)
    files = sorted(Path(args.parquet).glob("veh*.parquet"))
    if args.vehicles:
        files = files[: args.vehicles]
    jobs = [(f, static.loc[int(f.name[3:8])], tz.key) for f in files if int(f.name[3:8]) in static.index]
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    params = MatchParams().__dict__
    t0 = time.time()
    totals = {}
    with mp.Pool(args.workers, initializer=_init, initargs=(args.graph, params)) as pool:
        for name, veh, tv, stats in pool.imap_unordered(_vehicle, jobs):
            for k, v in stats.items():
                totals[k] = totals.get(k, 0) + v
            if tv.empty:
                continue
            e = tv["edge"].to_numpy()
            tv["powertrain"] = static.loc[veh, "powertrain"]
            tv["mid_lat"], tv["mid_lon"] = _mid(args.graph, e)
            local = pd.to_datetime(tv["t_entry_utc"], unit="s", utc=True).dt.tz_convert(tz)
            tv["month"] = local.dt.strftime("%Y-%m")
            tv["local_hour_of_week"] = local.dt.dayofweek * 24 + local.dt.hour
            tv["split"] = H.split_of(manifest, tv["veh_id"], tv["month"], tv["mid_lat"], tv["mid_lon"])
            w = weather.lookup(tv["mid_lat"], tv["mid_lon"], (tv["t_entry_utc"] + tv["t_exit_utc"]) / 2)
            for c in VARIABLES:
                tv[f"wx_{c}"] = w[c].to_numpy()
            totals["traversals"] = totals.get("traversals", 0) + len(tv)
            totals["weather_missing"] = totals.get("weather_missing", 0) + int(w["temperature_2m"].isna().sum())
            tv.to_parquet(out / name, index=False)
            print(f"{name}: {len(tv)} traversals ({time.time() - t0:.0f}s)", flush=True)
    summary = {"graph": str(args.graph), "holdout_id": manifest["id"], "timezone": tz.key, "bbox_swne": bbox,
               "vehicles": len(jobs), "match_params": params, "fuel_sources": list(FUEL_SOURCES), **totals,
               "match_rate": totals.get("matched_fixes", 0) / max(1, totals.get("fixes", 0)),
               "seconds": round(time.time() - t0, 1)}
    if totals.get("weather_missing", 0) > 0.01 * max(1, totals.get("traversals", 0)):
        print(f"warning: {totals['weather_missing']} traversals without weather", file=sys.stderr)
    (out / "SUMMARY.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary))
    return 0


_MID = {}


def _mid(graph_dir, edges):
    if graph_dir not in _MID:
        from ecoroute_graph import read_snapshot
        _, a = read_snapshot(graph_dir)
        off = a["edge_geom_offset"]
        m = (off[:-1] + off[1:]) // 2
        _MID[graph_dir] = (a["geom_lat"][m], a["geom_lon"][m])
    lat, lon = _MID[graph_dir]
    return lat[edges], lon[edges]


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="ecoroute_energy.traces", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("convert"); c.add_argument("--ved", required=True); c.add_argument("--out", required=True)
    h = sub.add_parser("holdout")
    for k in ("--ved", "--parquet", "--out"):
        h.add_argument(k, required=True)
    h.add_argument("--seed", type=int, required=True)
    b = sub.add_parser("build")
    for k in ("--ved", "--parquet", "--graph", "--holdout", "--weather-cache", "--out"):
        b.add_argument(k, required=True)
    b.add_argument("--vehicles", type=int, default=0, help="only the first N vehicles (0 = all)")
    b.add_argument("--workers", type=int, default=max(1, mp.cpu_count() - 2))
    args = p.parse_args(argv)
    if args.cmd == "convert":
        paths = convert(Path(args.ved) / "csv", args.out)
        print(f"{len(paths)} vehicle files in {args.out}")
        return 0
    if args.cmd == "holdout":
        if Path(args.out).exists():
            print(f"error: {args.out} exists; the holdout manifest is fixed once created", file=sys.stderr)
            return 2
        static = load_static(Path(args.ved) / "raw")
        bbox, months, _ = _extent(args.parquet)
        m = H.create_manifest(static, bbox, months, seed=args.seed)
        Path(args.out).write_text(json.dumps(m, indent=2, sort_keys=True) + "\n")
        print(json.dumps({k: m[k] for k in ("id", "months")} | {"vehicles": len(m["vehicles"]), "cells": len(m["cells"])}))
        return 0
    return build(args)
