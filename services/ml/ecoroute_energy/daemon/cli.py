"""python -m ecoroute_energy run-once --graph <dir> --out <dir> [--at <time>]

One energy-daemon cycle: graph snapshot + time -> immutable energy snapshot directory. Progress goes
to stderr; stdout gets one JSON summary. Running it on a schedule, publishing the snapshot and
monitoring are infrastructure and are not done here.
"""
from __future__ import annotations

import argparse
import json
import sys
from functools import partial
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
DEFAULT_TRAFFIC = REPO / "data" / "models" / "traffic" / "v2"
DEFAULT_SURROGATE = REPO / "data" / "models" / "energy" / "surrogate" / "v1"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ecoroute_energy", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run-once", help="compute one immutable energy snapshot")
    r.add_argument("--graph", required=True, help="graph snapshot directory (ecoroute_graph build)")
    r.add_argument("--out", required=True, help="new energy snapshot directory (must not exist or be empty)")
    r.add_argument("--at", default=None, help="ISO 8601 time (Z/offset; naive = UTC); default: now")
    r.add_argument("--traffic", default=str(DEFAULT_TRAFFIC), help="traffic model directory (Phase 5)")
    r.add_argument("--surrogate", default=str(DEFAULT_SURROGATE), help="energy surrogate directory (Phase 6)")
    r.add_argument("--profiles", default=None, help="comma-separated profile ids; default: all")
    r.add_argument("--weather", choices=("open-meteo", "none"), default="open-meteo",
                   help="'none': standard conditions, flagged as a fallback")
    r.add_argument("--weather-json", default=None, help="weather from a file instead (see daemon.weather.from_json)")
    r.add_argument("--max-weather-points", type=int, default=400)
    r.add_argument("--grid-g-per-kwh", type=float, default=None,
                   help="CO2 factor of grid electricity; without it electric channels have no CO2 factor")
    a = ap.parse_args(argv)

    from ecoroute_graph import read_snapshot
    from ..energy.models import Surrogate
    from ..traffic.model import LearnedTraffic
    from . import weather as W
    from .run import parse_time, run_once

    meta, _ = read_snapshot(a.graph, verify=False)
    if a.weather_json:
        provider = partial(W.from_json, a.weather_json)
    elif a.weather == "none":
        def provider(points, t):
            raise RuntimeError("weather disabled (--weather none)")
    else:
        provider = W.open_meteo
    body = run_once(a.graph, a.out, traffic=LearnedTraffic.load(a.traffic, meta),
                    surrogate=Surrogate.load(a.surrogate, meta), at=parse_time(a.at),
                    profiles=a.profiles.split(",") if a.profiles else None, weather_provider=provider,
                    grid_g_per_kwh=a.grid_g_per_kwh, max_weather_points=a.max_weather_points,
                    log=lambda m: print(m, file=sys.stderr, flush=True))
    print(json.dumps({"energy_version": body["energy_version"], "out": a.out,
                      "valid_from_utc": body["valid_from_utc"], "valid_until_utc": body["valid_until_utc"],
                      "weather_fallback": body["weather"]["fallback"], "channels": len(body["channels"])}, indent=2))
    return 0
