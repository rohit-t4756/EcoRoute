"""python -m ecoroute_energy.energy reality|generator|calibrate|surrogate|residual|evaluate|coldstart"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

DEFAULT_HOLDOUT = Path(__file__).resolve().parent.parent / "data" / "ved_holdout.json"
DEFAULT_CALIBRATION = Path(__file__).resolve().parent.parent / "data" / "calibration_ved.json"
DEFAULT_COLD_START = Path(__file__).resolve().parent.parent / "data" / "cold_start_ved.json"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ecoroute_energy.energy", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("reality", help="reality table: measured energy + physics on the real trace")
    r.add_argument("--traversals", required=True)
    r.add_argument("--graph", required=True)
    r.add_argument("--ved-raw", required=True, help="directory with the VED static-data workbooks")
    r.add_argument("--holdout", default=str(DEFAULT_HOLDOUT))
    r.add_argument("--out", required=True)

    g = sub.add_parser("generator", help="generator set: physics on real traces x sampled profiles/weather")
    g.add_argument("--traversals", required=True)
    g.add_argument("--graph", required=True)
    g.add_argument("--holdout", default=str(DEFAULT_HOLDOUT))
    g.add_argument("--out", required=True)
    g.add_argument("--chain-share", type=float, default=0.35)
    g.add_argument("--seed", type=int, default=11)

    c = sub.add_parser("calibrate", help="fit Willans parameters on the reality table (training split)")
    c.add_argument("--reality", required=True)
    c.add_argument("--out", default=str(DEFAULT_CALIBRATION))

    s = sub.add_parser("surrogate", help="train the surrogate on the generator set")
    s.add_argument("--generator", required=True)
    s.add_argument("--holdout", default=str(DEFAULT_HOLDOUT))
    s.add_argument("--out", required=True, help="new, immutable model directory")
    s.add_argument("--threads", type=int, default=0)

    q = sub.add_parser("residual", help="train the residual on the reality table (training split)")
    q.add_argument("--reality", required=True)
    q.add_argument("--calibration", default=str(DEFAULT_CALIBRATION))
    q.add_argument("--holdout", default=str(DEFAULT_HOLDOUT))
    q.add_argument("--out", required=True, help="new, immutable model directory")
    q.add_argument("--threads", type=int, default=0)

    e = sub.add_parser("evaluate", help="vs generator / vs reality reports, decision gate, model card")
    e.add_argument("--reality", required=True)
    e.add_argument("--generator", required=True)
    e.add_argument("--calibration", default=str(DEFAULT_CALIBRATION))
    e.add_argument("--surrogate", required=True)
    e.add_argument("--residual", required=True)
    e.add_argument("--traffic", required=True)
    e.add_argument("--graph", required=True)
    e.add_argument("--ved-raw", required=True)
    e.add_argument("--out", required=True)
    e.add_argument("--direct-rows", type=int, default=20000)

    k = sub.add_parser("coldstart", help="calibrate the trip-level cold-start table on measured trip starts")
    k.add_argument("--reality", required=True)
    k.add_argument("--calibration", default=str(DEFAULT_CALIBRATION))
    k.add_argument("--out", default=str(DEFAULT_COLD_START))

    a = ap.parse_args(argv)
    if a.cmd == "reality":
        from .dataset import build_reality
        res = build_reality(a.traversals, a.graph, a.holdout, a.ved_raw, a.out)
    elif a.cmd == "generator":
        from .dataset import build_generator
        res = build_generator(a.traversals, a.graph, a.holdout, a.out, chain_share=a.chain_share, seed=a.seed)
    elif a.cmd == "calibrate":
        from .calibrate import run
        res = run(a.reality, a.out)
    elif a.cmd == "surrogate":
        from .models import train_surrogate
        res = train_surrogate(a.generator, a.holdout, a.out, threads=a.threads)
    elif a.cmd == "residual":
        from .models import train_residual
        res = train_residual(a.reality, a.holdout, json.loads(Path(a.calibration).read_text()), a.out, threads=a.threads)
    elif a.cmd == "coldstart":
        from .coldstart import calibrate
        res = calibrate(a.reality, a.calibration, a.out)
        res = {"id": res["id"], "curves": {g: dict(zip(map(str, c["temp_c"]), c["excess_mj"]))
                                           for g, c in res["curves"].items()}}
    else:
        from .evaluate import evaluate
        res = evaluate(a.reality, a.generator, a.calibration, a.surrogate, a.residual, a.traffic, a.graph,
                       a.ved_raw, a.out, direct_rows=a.direct_rows)
        res = {"gate": res["gate"]}
    print(json.dumps({k: v for k, v in res.items() if k in ("rows", "version", "id", "gate", "sha256", "curves")},
                     indent=2, default=float))
    return 0
