"""python -m ecoroute_energy.traffic <command>

  dataset   --traversals data/ved/traversals --graph <snapshot> --holdout <manifest.json>
            --out data/traffic/dataset.parquet
  train     --dataset data/traffic/dataset.parquet --holdout <manifest.json> --out <new model dir>
            [--threads N] [--max-rounds N]
  evaluate  --dataset data/traffic/dataset.parquet --model <model dir> [--out <dir>]
            (default out: <model dir>/evaluation)
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="ecoroute_energy.traffic", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("dataset")
    for k in ("--traversals", "--graph", "--holdout", "--out"):
        d.add_argument(k, required=True)
    t = sub.add_parser("train")
    for k in ("--dataset", "--holdout", "--out"):
        t.add_argument(k, required=True)
    t.add_argument("--threads", type=int, default=0, help="0 = LightGBM default")
    t.add_argument("--max-rounds", type=int, default=None)
    e = sub.add_parser("evaluate")
    e.add_argument("--dataset", required=True)
    e.add_argument("--model", required=True)
    e.add_argument("--out", default=None)
    args = p.parse_args(argv)
    if args.cmd == "dataset":
        from .dataset import build_dataset
        s = build_dataset(args.traversals, args.graph, args.holdout, args.out)
        print(json.dumps({k: v for k, v in s.items() if k not in ("graph_enums", "features")}))
        return 0
    if args.cmd == "train":
        from .model import MAX_ROUNDS, train
        m = train(args.dataset, args.holdout, args.out, threads=args.threads,
                  max_rounds=args.max_rounds or MAX_ROUNDS)
        print(json.dumps({"version": m["version"], "out": args.out}))
        return 0
    from .evaluate import evaluate
    out = args.out or str(Path(args.model) / "evaluation")
    r = evaluate(args.dataset, args.model, out)
    print(json.dumps({s: {k: round(v["time_total_bias"], 4) for k, v in r["splits"][s]["providers"].items()}
                      for s in r["splits"]}))
    return 0
