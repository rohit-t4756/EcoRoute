"""Traffic-state model: LightGBM mean + quantile (p10/p50/p90) models per descriptor, trained
on real traversals, plus the two baselines (free-flow, per-road-class average) and the
TrafficProvider interface that a live traffic feed can implement later.

Predictions are vehicle-independent traffic descriptors per (edge, turn out of it, local hour,
weather). Quantile crossing is removed by sorting each row's quantiles (rearrangement;
Chernozhukov, Fernandez-Val & Galichon 2010, Econometrica 78(3)).
"""
from __future__ import annotations

import hashlib
import json
from abc import ABC, abstractmethod
from pathlib import Path

import numpy as np
import pandas as pd

from ..traces import holdout as H
from .descriptors import PACE_RATIO_MIN, TARGETS
from .features import CATEGORICAL, FEATURES, graph_enums

SCHEMA = "ecoroute.traffic-model/1"
QUANTILES = {"p10": 0.1, "p50": 0.5, "p90": 0.9}
STATS = ("mean",) + tuple(QUANTILES)
MEAN_OBJECTIVE = {"pace_ratio": "regression", "stops": "poisson", "idle_s": "poisson",
                  "pke_per_m": "regression", "speed_spread": "regression"}
NONNEG = ("stops", "idle_s", "pke_per_m", "speed_spread")
VALIDATION_STATUS = ("real labels (VED, one recorded region); holdout-validated there; "
                     "transfer to other regions unvalidated")

# Regularised for transfer to unseen roads: with early stopping on spatial blocks, a v1 run with
# 63 leaves / 200 rows per leaf / lr 0.05 (vehicle-grouped early stopping) memorised edges
# (+11.5 % travel-time bias on the spatial holdout vs +9.5 % with these settings).
PARAMS = dict(learning_rate=0.1, num_leaves=31, min_data_in_leaf=2000, feature_fraction=0.8,
              bagging_fraction=0.8, bagging_freq=1, lambda_l2=10.0, max_bin=255, cat_smooth=10,
              max_cat_to_onehot=8, seed=7, deterministic=True, force_row_wise=True, verbose=-1)
MAX_ROUNDS, EARLY_STOP = 3000, 100
VALID_CELL_SHARE = 0.2   # early stopping on this share of the TRAINING grid cells (spatial blocks)


def output_columns() -> list[str]:
    return [f"{t}_{s}" for t in TARGETS for s in STATS] + [f"time_s_{s}" for s in STATS]


def _finish(out: pd.DataFrame, x: pd.DataFrame) -> pd.DataFrame:
    """Rearrange quantiles, clamp ranges, add time_s_* = length / v_free * pace_ratio_*."""
    for t in TARGETS:
        q = np.sort(out[[f"{t}_{s}" for s in QUANTILES]].to_numpy(), axis=1)
        for i, s in enumerate(QUANTILES):
            out[f"{t}_{s}"] = q[:, i]
        lo = 0.0 if t in NONNEG else PACE_RATIO_MIN
        for s in STATS:
            out[f"{t}_{s}"] = np.maximum(out[f"{t}_{s}"].to_numpy(), lo)
    free_s = x["length_m"].to_numpy() / (x["maxspeed_kmh"].to_numpy() / 3.6)
    for s in STATS:
        out[f"time_s_{s}"] = free_s * out[f"pace_ratio_{s}"].to_numpy()
    return out[output_columns()]


class TrafficProvider(ABC):
    """Per-edge traffic descriptors. `x` holds FEATURES rows; `edge_ids`/`t_utc` let a live-feed
    provider look up observed conditions instead. Returns output_columns()."""

    name: str = "abstract"
    validation_status: str = "unvalidated"

    @abstractmethod
    def predict(self, x: pd.DataFrame, edge_ids=None, t_utc: float | None = None) -> pd.DataFrame: ...


class FreeFlowTraffic(TrafficProvider):
    """Baseline: every edge at its free-flow speed, no stops, no accelerations."""

    name = "free_flow"
    validation_status = "baseline"

    def predict(self, x, edge_ids=None, t_utc=None):
        out = pd.DataFrame(index=range(len(x)))
        for t in TARGETS:
            for s in STATS:
                out[f"{t}_{s}"] = 1.0 if t == "pace_ratio" else 0.0
        return _finish(out, x.reset_index(drop=True))


def _wquantile(v: np.ndarray, w: np.ndarray, q: float) -> float:
    o = np.argsort(v)
    c = np.cumsum(w[o])
    return float(v[o][min(np.searchsorted(c, q * c[-1]), len(v) - 1)])


class ClassAverageTraffic(TrafficProvider):
    """Baseline: weighted mean and quantiles of each descriptor per road class (from training)."""

    name = "class_average"
    validation_status = "baseline"

    def __init__(self, table: dict):
        self.table = table  # {"<highway code>" | "all": {"<target>_<stat>": value}}

    @classmethod
    def fit(cls, df: pd.DataFrame) -> "ClassAverageTraffic":
        table = {}
        for key, g in [("all", df)] + [(str(int(k)), g) for k, g in df.groupby("highway")]:
            row = {}
            for t in TARGETS:
                m = np.isfinite(g[t].to_numpy())
                v, w = g[t].to_numpy()[m], g["weight"].to_numpy()[m]
                if len(v) == 0:
                    continue
                row[f"{t}_mean"] = float(np.average(v, weights=w))
                for s, q in QUANTILES.items():
                    row[f"{t}_{s}"] = _wquantile(v, w, q)
            table[key] = row
        return cls(table)

    def predict(self, x, edge_ids=None, t_utc=None):
        x = x.reset_index(drop=True)
        cols = [f"{t}_{s}" for t in TARGETS for s in STATS]
        allrow = self.table["all"]
        keys = x["highway"].map(lambda h: str(int(h)) if np.isfinite(h) else "all")
        rows = [{c: self.table.get(k, allrow).get(c, allrow[c]) for c in cols} for k in keys.unique()]
        lut = pd.DataFrame(rows, index=keys.unique())
        return _finish(lut.loc[keys].reset_index(drop=True), x)


class LearnedTraffic(TrafficProvider):
    name = "learned"
    validation_status = VALIDATION_STATUS

    def __init__(self, boosters: dict, manifest: dict):
        self.boosters, self.manifest = boosters, manifest

    @classmethod
    def load(cls, model_dir, graph_meta: dict | None = None) -> "LearnedTraffic":
        import lightgbm as lgb
        root = Path(model_dir)
        man = json.loads((root / "manifest.json").read_text())
        if man.get("schema") != SCHEMA:
            raise ValueError(f"unsupported traffic model schema {man.get('schema')!r}")
        if graph_meta is not None and graph_enums(graph_meta) != man["graph_enums"]:
            raise ValueError("graph enum codes differ from the ones the traffic model was trained with")
        boosters = {}
        for key, info in man["models"].items():
            buf = (root / info["file"]).read_bytes()
            if hashlib.sha256(buf).hexdigest() != info["sha256"]:
                raise ValueError(f"checksum mismatch for {info['file']}")
            boosters[key] = lgb.Booster(model_str=buf.decode())
        return cls(boosters, man)

    def predict(self, x, edge_ids=None, t_utc=None):
        x = x.reset_index(drop=True)[list(FEATURES)]
        out = pd.DataFrame({k: b.predict(x, num_threads=0) for k, b in self.boosters.items()})
        return _finish(out, x)


def _spatial_valid_mask(df: pd.DataFrame, manifest: dict, seed: int) -> np.ndarray:
    """Early-stopping rows: whole grid cells (the holdout manifest's grid) drawn from the training
    cells, so validation measures transfer to unseen roads rather than to unseen vehicles."""
    c = H.cell_of(manifest, df["mid_lat"], df["mid_lon"])
    key = c[:, 0].astype(np.int64) * 1_000_003 + c[:, 1]
    cells = np.unique(key)
    rng = np.random.default_rng(seed)
    held = rng.choice(cells, size=max(1, int(round(VALID_CELL_SHARE * len(cells)))), replace=False)
    return np.isin(key, held)


def train(dataset_path, holdout_path, out_dir, *, targets=TARGETS, max_rounds=MAX_ROUNDS,
          threads: int = 0, params: dict | None = None, log=print) -> dict:
    import lightgbm as lgb
    out = Path(out_dir)
    if out.exists() and any(out.iterdir()):
        raise FileExistsError(f"{out} exists and is not empty; model directories are immutable")
    summary = json.loads(Path(dataset_path).with_suffix(".json").read_text())
    df = pd.read_parquet(dataset_path)
    df = df[df["split"] == "train"].reset_index(drop=True)
    manifest = H.load_manifest(holdout_path)
    if manifest["id"] != summary["holdout_id"]:
        raise ValueError("dataset was split with a different holdout manifest")
    H.assert_no_leakage(manifest, df)
    valid = _spatial_valid_mask(df, manifest, PARAMS["seed"])
    params = dict(PARAMS, **(params or {}), num_threads=threads)
    stored_params = {k: v for k, v in params.items() if k != "num_threads"}
    tmp = out.parent / f".{out.name}.tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    models, cats = {}, [c for c in CATEGORICAL]
    for t in targets:
        y = df[t].to_numpy()
        ok = np.isfinite(y)
        tr, va = ok & ~valid, ok & valid
        for s in STATS:
            p = dict(params)
            if s == "mean":
                p["objective"] = MEAN_OBJECTIVE[t]
            else:
                p.update(objective="quantile", alpha=QUANTILES[s])
            dtr = lgb.Dataset(df.loc[tr, list(FEATURES)], y[tr], weight=df["weight"].to_numpy()[tr],
                              categorical_feature=cats, free_raw_data=True)
            dva = lgb.Dataset(df.loc[va, list(FEATURES)], y[va], weight=df["weight"].to_numpy()[va],
                              categorical_feature=cats, reference=dtr)
            b = lgb.train(p, dtr, num_boost_round=max_rounds, valid_sets=[dva],
                          callbacks=[lgb.early_stopping(EARLY_STOP, verbose=False)])
            key = f"{t}_{s}"
            text = b.model_to_string(num_iteration=b.best_iteration)
            (tmp / f"{key}.txt").write_text(text)
            models[key] = {"file": f"{key}.txt", "objective": p["objective"], "alpha": p.get("alpha"),
                           "best_iteration": int(b.best_iteration), "valid_score": float(
                               list(b.best_score["valid_0"].values())[0]),
                           "sha256": hashlib.sha256(text.encode()).hexdigest(),
                           "gain": dict(zip(b.feature_name(), map(float, b.feature_importance("gain"))))}
            log(f"{key}: {b.best_iteration} rounds, valid {models[key]['valid_score']:.5g}")
    baseline = ClassAverageTraffic.fit(df[~valid])
    body = {
        "schema": SCHEMA, "features": list(FEATURES), "categorical": cats, "targets": list(targets),
        "stats": list(STATS), "quantiles": QUANTILES, "graph_enums": summary["graph_enums"],
        "params": stored_params, "max_rounds": max_rounds, "early_stopping_rounds": EARLY_STOP,
        "early_stopping_split": f"spatial blocks: {VALID_CELL_SHARE:.0%} of the training grid cells",
        "validation_status": VALIDATION_STATUS,
        "training": {"dataset_sha256": summary["sha256"], "holdout_id": manifest["id"],
                     "graph_version": summary["graph_version"], "rows_train": int((~valid).sum()),
                     "rows_early_stopping": int(valid.sum()),
                     "vehicles_train": int(df.loc[~valid, "veh_id"].nunique()),
                     "lightgbm": lgb.__version__},
        "models": models, "class_baseline": baseline.table,
    }
    body["version"] = hashlib.sha256(json.dumps(
        {k: body[k] for k in ("features", "params", "training", "early_stopping_split")} | {"models": {k: v["sha256"] for k, v in models.items()}},
        sort_keys=True).encode()).hexdigest()[:16]
    (tmp / "manifest.json").write_text(json.dumps(body, indent=2, sort_keys=True) + "\n")
    if out.exists():
        out.rmdir()
    tmp.rename(out)
    return body
