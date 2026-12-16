"""Holdout evaluation of traffic providers (learned model vs free-flow and per-class baselines).

Each holdout (vehicle, month, space) is reported separately, plus all held-out rows together.
Metrics are weighted by the dataset's sample weight (edge length, clipped):
  mean models   MAE and bias (prediction - actual)
  quantiles     pinball loss per quantile; coverage of [p10, p90] (nominal 0.80)
  time total    sum of predicted mean travel time over all rows / measured - 1 (the bias that
                matters for expected route time)
  chain time    per matched chain (>= CHAIN_MIN_M): total-time bias, RMSE / mean chain time, and
                median and p90 of |relative error|. The median relative error rewards predicting
                the *typical* trip (often near free-flow), not the *expected* time; a mean model
                is the right estimand for route weights, so read it with the bias and RMSE.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from .descriptors import TARGETS
from .features import FEATURES
from .model import QUANTILES, ClassAverageTraffic, FreeFlowTraffic, LearnedTraffic

SPLITS = ("vehicle", "month", "space")
CHAIN_MIN_M = 500.0


def pinball(y, q_pred, q, w) -> float:
    d = y - q_pred
    return float(np.average(np.maximum(q * d, (q - 1) * d), weights=w))


def target_metrics(df: pd.DataFrame, pred: pd.DataFrame) -> dict:
    out = {}
    w_all = df["weight"].to_numpy()
    for t in TARGETS:
        y = df[t].to_numpy()
        m = np.isfinite(y)
        y, w = y[m], w_all[m]
        mean = pred[f"{t}_mean"].to_numpy()[m]
        lo, hi = pred[f"{t}_p10"].to_numpy()[m], pred[f"{t}_p90"].to_numpy()[m]
        out[t] = {
            "rows": int(m.sum()),
            "actual_mean": float(np.average(y, weights=w)),
            "mae": float(np.average(np.abs(mean - y), weights=w)),
            "bias": float(np.average(mean - y, weights=w)),
            "pinball": {s: pinball(y, pred[f"{t}_{s}"].to_numpy()[m], q, w) for s, q in QUANTILES.items()},
            "coverage_p10_p90": float(np.average((y >= lo) & (y <= hi), weights=w)),
        }
    return out


def chain_metrics(df: pd.DataFrame, pred: pd.DataFrame) -> dict:
    g = pd.DataFrame({"chain": df["chain"].to_numpy(), "len": df["match_length_m"].to_numpy(),
                      "t": df["duration_s"].to_numpy(), "p": pred["time_s_mean"].to_numpy()
                      * df["match_length_m"].to_numpy() / df["length_m"].to_numpy()}).groupby("chain").sum()
    g = g[g["len"] >= CHAIN_MIN_M]
    rel = (g["p"] - g["t"]) / g["t"]
    return {"chains": int(len(g)), "km": float(g["len"].sum() / 1000),
            "time_total_bias": float(g["p"].sum() / g["t"].sum() - 1),
            "rmse_rel": float(np.sqrt(np.mean((g["p"] - g["t"]) ** 2)) / g["t"].mean()),
            "abs_rel_err_median": float(np.median(np.abs(rel))),
            "abs_rel_err_p90": float(np.quantile(np.abs(rel), 0.9)),
            "bias_length_weighted": float(np.average(rel, weights=g["len"]))}


def _time_total_bias(df: pd.DataFrame, pred: pd.DataFrame) -> float:
    p = pred["time_s_mean"].to_numpy() * df["match_length_m"].to_numpy() / df["length_m"].to_numpy()
    return float(p.sum() / df["duration_s"].sum() - 1)


def evaluate(dataset_path, model_dir, out_dir=None) -> dict:
    df = pd.read_parquet(dataset_path)
    df = df[df["split"] != "train"].reset_index(drop=True)
    model = LearnedTraffic.load(model_dir)
    providers = {"learned": model, "class_average": ClassAverageTraffic(model.manifest["class_baseline"]),
                 "free_flow": FreeFlowTraffic()}
    preds = {k: p.predict(df[list(FEATURES)]) for k, p in providers.items()}
    report = {"model_version": model.manifest["version"], "validation_status": model.validation_status,
              "holdout_id": model.manifest["training"]["holdout_id"], "splits": {}}
    for split in SPLITS + ("all_holdout",):
        m = np.ones(len(df), bool) if split == "all_holdout" else (df["split"] == split).to_numpy()
        if not m.any():
            continue
        d = df[m].reset_index(drop=True)
        report["splits"][split] = {
            "rows": int(m.sum()), "vehicles": int(d["veh_id"].nunique()),
            "providers": {k: {"targets": target_metrics(d, p[m].reset_index(drop=True)),
                              "time_total_bias": _time_total_bias(d, p[m].reset_index(drop=True)),
                              "chain_time": chain_metrics(d, p[m].reset_index(drop=True))}
                          for k, p in preds.items()},
        }
    if out_dir:
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        (out / "report.json").write_text(json.dumps(report, indent=2) + "\n")
        (out / "MODEL_CARD.md").write_text(model_card(model.manifest, report))
    return report


def _fmt(v: float) -> str:
    return f"{v:.3g}" if abs(v) < 1000 else f"{v:.0f}"


def model_card(man: dict, report: dict) -> str:
    tr = man["training"]
    L = [f"# Traffic-state model card ({man['version']})", "",
         f"**Validation status:** {man['validation_status']}.", "",
         "Vehicle-independent traffic descriptors per directed edge, conditioned on the turn taken "
         "out of the edge, the local hour of week and the weather. LightGBM: a mean model and "
         "p10/p50/p90 quantile models per descriptor.", "",
         "## Data", "",
         f"- Real VED traversals (Phase 4) on graph `{tr['graph_version']}`, holdout manifest `{tr['holdout_id']}`.",
         f"- Training rows {tr['rows_train']:,} ({tr['vehicles_train']} vehicles); early stopping on "
         f"{tr['rows_early_stopping']:,} rows ({man['early_stopping_split']}).",
         f"- Dataset sha256 `{tr['dataset_sha256'][:16]}…`, LightGBM {tr['lightgbm']}.", "",
         "## Targets", "",
         "| descriptor | meaning | mean objective |", "|---|---|---|"]
    meaning = {"pace_ratio": "travel time / free-flow time (free-flow = edge maxspeed)",
               "stops": "stop events (< 0.5 m/s) starting on the edge",
               "idle_s": "seconds below 0.5 m/s on the edge",
               "pke_per_m": "positive kinetic energy per metre [m/s²]",
               "speed_spread": "std of 1 Hz speed / free-flow speed"}
    for t in man["targets"]:
        L.append(f"| `{t}` | {meaning[t]} | {man['models'][f'{t}_mean']['objective']} |")
    L += ["", "## Holdout results", "",
          "Weighted by edge length (clipped 5–500 m). Lower is better for MAE and pinball; coverage "
          "of [p10, p90] should be near 0.80. MAE of a *mean* model is not its target loss (MAE is "
          "minimised by the median), so free-flow can score a lower MAE while being strongly biased.", "",
          "**Travel time.** *Total bias*: Σ predicted mean time ÷ Σ measured time − 1 over all rows "
          "(what matters for expected route time). Chains: matched chains of at least "
          f"{CHAIN_MIN_M:.0f} m; RMSE ÷ mean chain time; the median |relative error| rewards predicting "
          "the typical (often near-free-flow) trip rather than the expected time.", ""]
    for split, r in report["splits"].items():
        L += [f"### {split} ({r['rows']:,} rows, {r['vehicles']} vehicles)", "",
              "| descriptor | provider | MAE | bias | pinball p10 / p50 / p90 | coverage |",
              "|---|---|---|---|---|---|"]
        for t in man["targets"]:
            for k, pr in r["providers"].items():
                m = pr["targets"][t]
                pb = " / ".join(_fmt(m["pinball"][s]) for s in QUANTILES)
                L.append(f"| `{t}` | {k} | {_fmt(m['mae'])} | {_fmt(m['bias'])} | {pb} | {m['coverage_p10_p90']:.2f} |")
        L += ["", "| travel time | total bias (all rows) | chains | chain total bias | chain RMSE / mean | "
              "median abs rel err | p90 abs rel err |", "|---|---|---|---|---|---|---|"]
        for k, pr in r["providers"].items():
            c = pr["chain_time"]
            L.append(f"| {k} | {pr['time_total_bias']:+.3f} | {c['chains']:,} | {c['time_total_bias']:+.3f} | "
                     f"{c['rmse_rel']:.3f} | {c['abs_rel_err_median']:.3f} | {c['abs_rel_err_p90']:.3f} |")
        L.append("")
    gain = man["models"]["pace_ratio_mean"]["gain"]
    total = sum(gain.values()) or 1.0
    top = sorted(gain.items(), key=lambda kv: -kv[1])[:10]
    L += ["## Feature importance (pace_ratio mean, share of gain)", "",
          ", ".join(f"`{k}` {v / total:.0%}" for k, v in top), "",
          "## Limitations", "",
          "- Labels come from one recorded region (VED's), so transfer to other road networks, "
          "driving cultures and traffic levels is **unvalidated**. A live-feed `TrafficProvider` can replace it.",
          "- Free-flow speed is the OSM maxspeed or the graph builder's global default table "
          "(an unsourced assumption), so `pace_ratio` inherits any maxspeed error.",
          "- The conditioning turn is the turn out of the edge; the turn into it is not a feature.",
          "- Hour-of-week patterns ignore public holidays and events. Rows at the end of a matched "
          "chain have an unknown turn; serving should always give the turn.",
          "- Quantile crossing is removed by sorting; quantiles are per traversal, not per route.", ""]
    return "\n".join(L)
