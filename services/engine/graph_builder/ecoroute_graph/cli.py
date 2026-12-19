"""python -m ecoroute_graph build --osm <extract> (--dem-cache <dir> | --dem-file <tif> ...) --out <dir>"""
from __future__ import annotations

import argparse
import json
import sys

from .build import build_snapshot
from .dem import CopernicusGlo30, RasterDem


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="ecoroute_graph", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="build an immutable graph snapshot directory")
    b.add_argument("--osm", required=True, help="OSM extract (.osm, .osm.pbf, ...)")
    dem = b.add_mutually_exclusive_group(required=True)
    dem.add_argument("--dem-cache", help="Copernicus GLO-30 tile cache directory (tiles downloaded as needed)")
    dem.add_argument("--dem-file", nargs="+", help="local EPSG:4326 GeoTIFF(s) instead of Copernicus")
    b.add_argument("--no-download", action="store_true", help="with --dem-cache: fail instead of downloading")
    b.add_argument("--out", required=True, help="output directory (must not exist or be empty)")
    b.add_argument("--step", type=float, default=15.0, help="grade/curvature sampling step in m (10-20)")
    b.add_argument("--maxspeed-defaults", help="JSON {highway_class: km/h} overriding the global defaults")
    b.add_argument("--allow-missing-elevation", action="store_true",
                   help="keep going when the DEM doesn't cover every node (grades become NaN there)")
    args = p.parse_args(argv)

    source = (CopernicusGlo30(args.dem_cache, download=not args.no_download) if args.dem_cache
              else RasterDem(args.dem_file))
    try:
        meta = build_snapshot(args.osm, source, args.out, step_m=args.step,
                              maxspeed_defaults=args.maxspeed_defaults,
                              require_full_elevation=not args.allow_missing_elevation)
    except (ValueError, FileExistsError, FileNotFoundError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print(json.dumps({"graph_version": meta["graph_version"], "out": args.out, "counts": meta["counts"],
                      "elevation_coverage": meta["elevation_coverage"]}))
    return 0
