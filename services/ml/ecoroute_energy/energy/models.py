"""Phase 6 learned models (LightGBM), saved as immutable directories with checksummed manifests.

Surrogate  per powertrain family and energy carrier: mean + p10/p50/p90 of energy per km on
           serving-time features + profile parameters, trained ONLY on the physics generator's
           output (labels from real speed traces). It is a "surrogate": it reproduces the generator
           and carries no real energy measurement.
Residual   per comparison group with real measurements: the expected ratio measured / calibrated
           physics (target real/physics, weighted by physics energy, so a constant model equals
           sum(real) / sum(physics)), on serving-time features only. Applied as a multiplier.

Early stopping: surrogate on spatial blocks of the training cells (transfer to unseen roads);
residual on whole held-back training vehicles (transfer to unseen vehicles).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from ..traces import holdout as H
from ..traffic.model import _spatial_valid_mask
from . import features as F
from .calibrate import FUEL_SOURCES_FIT, by_group, calibrated_fuel
from .vehicles import CARRIERS

SURROGATE_SCHEMA = "ecoroute.energy-surrogate/1"
RESIDUAL_SCHEMA = "ecoroute.energy-residual/1"
QUANTILES = {"p10": 0.1, "p50": 0.5, "p90": 0.9}
STATS = ("mean",) + tuple(QUANTILES)
SURROGATE_PARAMS = dict(learning_rate=0.1, num_leaves=63, min_data_in_leaf=500, feature_fraction=0.8,
                        bagging_fraction=0.8, bagging_freq=1, lambda_l2=10.0, max_bin=255, cat_smooth=10,
                        max_cat_to_onehot=8, seed=7, deterministic=True, force_row_wise=True, verbose=-1)
RESIDUAL_PARAMS = dict(learning_rate=0.05, num_leaves=15, min_data_in_leaf=2000, feature_fraction=0.8,
                       bagging_fraction=0.8, bagging_freq=1, lambda_l2=50.0, max_bin=255, cat_smooth=10,
                       max_cat_to_onehot=8, seed=7, deterministic=True, force_row_wise=True, verbose=-1,
                       objective="regression")
MAX_ROUNDS, EARLY_STOP = 3000, 100
RATIO_CLIP = (0.0, 5.0)          # residual target clip (per traversal)
MULTIPLIER_CLIP = (0.3, 3.0)     # residual output clip
MIN_PHYS_MJ = 1e-3               # residual rows need positive physics energy
RESIDUAL_VALID_VEHICLES = 0.2
SURROGATE_STATUS = "surrogate: trained on physics-generator output (real speed traces), no real energy labels"


def _fit(lgb, params, x, y, w, tr, va, cats, max_rounds=MAX_ROUNDS):
    dtr = lgb.Dataset(x.loc[tr], y[tr], weight=w[tr], categorical_feature=cats, free_raw_data=True)
    dva = lgb.Dataset(x.loc[va], y[va], weight=w[va], categorical_feature=cats, reference=dtr)
    b = lgb.train(params, dtr, num_boost_round=max_rounds, valid_sets=[dva],
                  callbacks=[lgb.early_stopping(EARLY_STOP, verbose=False)])
    text = b.model_to_string(num_iteration=b.best_iteration)
    info = {"best_iteration": int(b.best_iteration), "valid_score": float(list(b.best_score["valid_0"].values())[0]),
            "sha256": hashlib.sha256(text.encode()).hexdigest(),
            "gain": dict(zip(b.feature_name(), map(float, b.feature_importance("gain"))))}
    return text, info


def _new_dir(out_dir) -> tuple[Path, Path]:
    out = Path(out_dir)
    if out.exists() and any(out.iterdir()):
        raise FileExistsError(f"{out} exists and is not empty; model directories are immutable")
    tmp = out.parent / f".{out.name}.tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    return out, tmp


def _finish_dir(out: Path, tmp: Path, body: dict, keys: tuple) -> dict:
    body["version"] = hashlib.sha256(json.dumps({k: body[k] for k in keys} | {
        "models": {k: v["sha256"] for k, v in body["models"].items()}}, sort_keys=True, default=str).encode()).hexdigest()[:16]
    (tmp / "manifest.json").write_text(json.dumps(body, indent=2, sort_keys=True, default=str) + "\n")
    if out.exists():
        out.rmdir()
    tmp.rename(out)
    return body


def _load_boosters(root: Path, man: dict) -> dict:
    import lightgbm as lgb
    out = {}
    for key, info in man["models"].items():
        buf = (root / info["file"]).read_bytes()
        if hashlib.sha256(buf).hexdigest() != info["sha256"]:
            raise ValueError(f"checksum mismatch for {info['file']}")
        out[key] = lgb.Booster(model_str=buf.decode())
    return out


def _check_enums(man: dict, graph_meta: dict | None) -> None:
    if graph_meta is not None:
        from ..traffic.features import graph_enums
        if graph_enums(graph_meta) != man["graph_enums"]:
            raise ValueError("graph enum codes differ from the ones the model was trained with")


# ---------------------------------------------------------------------------------------------- surrogate

def train_surrogate(generator_path, holdout_path, out_dir, *, families=tuple(CARRIERS), threads: int = 0,
                    params: dict | None = None, max_rounds: int | None = None, log=print) -> dict:
    import lightgbm as lgb
    out, tmp = _new_dir(out_dir)
    summary = json.loads(Path(generator_path).with_suffix(".json").read_text())
    manifest = H.load_manifest(holdout_path)
    if manifest["id"] != summary["holdout_id"]:
        raise ValueError("generator set was split with a different holdout manifest")
    df = pd.read_parquet(generator_path)
    df = df[(df["split"] == "train") & df["family"].isin(families)].reset_index(drop=True)
    H.assert_no_leakage(manifest, df)
    p0 = dict(SURROGATE_PARAMS, **(params or {}), num_threads=threads)
    cats = list(F.CATEGORICAL)
    models, rows = {}, {}
    for fam in families:
        d = df[df["family"] == fam].reset_index(drop=True)
        valid = _spatial_valid_mask(d, manifest, p0["seed"])
        x, w = d[list(F.SURROGATE_FEATURES)], d["weight"].to_numpy()
        rows[fam] = {"train": int((~valid).sum()), "early_stopping": int(valid.sum()),
                     "profiles": sorted(d["profile_id"].unique())}
        for carrier in CARRIERS[fam]:
            y = d[f"gen_{carrier}"].to_numpy() / d["match_length_m"].to_numpy() * 1000.0  # MJ/km
            ok = np.isfinite(y)
            for s in STATS:
                p = dict(p0)
                if s == "mean":
                    p["objective"] = "regression"
                else:
                    p.update(objective="quantile", alpha=QUANTILES[s])
                text, info = _fit(lgb, p, x, y, w, ok & ~valid, ok & valid, cats, max_rounds or MAX_ROUNDS)
                key = f"{fam}/{carrier}_{s}"
                fname = f"{fam}__{carrier}_{s}.txt"
                (tmp / fname).write_text(text)
                models[key] = {"file": fname, "objective": p["objective"], "alpha": p.get("alpha"), **info}
                log(f"surrogate {key}: {info['best_iteration']} rounds, valid {info['valid_score']:.5g}")
    body = {"schema": SURROGATE_SCHEMA, "features": list(F.SURROGATE_FEATURES), "categorical": cats,
            "carriers": {f: list(CARRIERS[f]) for f in families}, "stats": list(STATS), "quantiles": QUANTILES,
            "unit": "MJ per km (fuel LHV / net battery terminal energy)", "graph_enums": summary["graph_enums"],
            "params": {k: v for k, v in p0.items() if k != "num_threads"},
            "early_stopping_split": "spatial blocks: 20% of the training grid cells",
            "validation_status": SURROGATE_STATUS,
            "training": {"generator_sha256": summary["sha256"], "holdout_id": manifest["id"],
                         "graph_version": summary["graph_version"], "rows": rows, "lightgbm": lgb.__version__},
            "models": models}
    return _finish_dir(out, tmp, body, ("features", "params", "training"))


class Surrogate:
    def __init__(self, boosters: dict, manifest: dict):
        self.boosters, self.manifest = boosters, manifest

    @classmethod
    def load(cls, model_dir, graph_meta: dict | None = None) -> "Surrogate":
        root = Path(model_dir)
        man = json.loads((root / "manifest.json").read_text())
        if man.get("schema") != SURROGATE_SCHEMA:
            raise ValueError(f"unsupported surrogate schema {man.get('schema')!r}")
        _check_enums(man, graph_meta)
        return cls(_load_boosters(root, man), man)

    def predict(self, family: str, x: pd.DataFrame, stats=STATS) -> pd.DataFrame:
        """MJ per edge: columns <carrier>_<stat> for the family's carriers (quantiles sorted when
        all of them are requested)."""
        x = x.reset_index(drop=True)
        xf = x[list(F.SURROGATE_FEATURES)]
        km = x["length_m"].to_numpy() / 1000.0
        out = pd.DataFrame(index=range(len(x)))
        for carrier in self.manifest["carriers"][family]:
            for s in stats:
                out[f"{carrier}_{s}"] = self.boosters[f"{family}/{carrier}_{s}"].predict(xf, num_threads=0) * km
            if set(QUANTILES) <= set(stats):
                q = np.sort(out[[f"{carrier}_{s}" for s in QUANTILES]].to_numpy(), axis=1)
                for i, s in enumerate(QUANTILES):
                    out[f"{carrier}_{s}"] = q[:, i]
        return out


# ----------------------------------------------------------------------------------------------- residual

def residual_rows(df: pd.DataFrame, calib: dict, warm_s: float) -> pd.DataFrame:
    """Usable real rows: warm, energy measured for every carrier of the group, fuel measured by OBD
    fuel rate or MAF; adds cal_fuel_mj, phys_total_mj, meas_total_mj."""
    df = df.assign(cal_fuel_mj=calibrated_fuel(df, calib))
    grp = df["group"].to_numpy()
    fuel_needed = np.isin(grp, ["ice", "hev", "phev_cd", "phev_cs"])
    batt_needed = np.isin(grp, ["bev", "phev_cd", "phev_cs"])
    ok = (df["elapsed_s"] >= warm_s).to_numpy().copy()
    ok &= ~fuel_needed | (np.isfinite(df["meas_fuel_mj"]) & df["fuel_source"].isin(FUEL_SOURCES_FIT)).to_numpy()
    ok &= ~batt_needed | np.isfinite(df["meas_battery_mj"]).to_numpy()
    d = df[ok].reset_index(drop=True)
    # charge-sustaining groups: physics fuel is SOC-neutral, so physics battery energy does not count
    cs = d["group"].isin(["hev", "phev_cs"]).to_numpy()
    d["phys_total_mj"] = d["cal_fuel_mj"].fillna(0) + np.where(cs, 0.0, d["phys_battery_mj"].fillna(0))
    d["meas_total_mj"] = d["meas_fuel_mj"].fillna(0) + d["meas_battery_mj"].fillna(0)
    return d


def train_residual(reality_path, holdout_path, calibration: dict, out_dir, *, groups=None, threads: int = 0,
                   params: dict | None = None, log=print) -> dict:
    import lightgbm as lgb
    out, tmp = _new_dir(out_dir)
    summary = json.loads(Path(reality_path).with_suffix(".json").read_text())
    manifest = H.load_manifest(holdout_path)
    if manifest["id"] != summary["holdout_id"]:
        raise ValueError("reality table was split with a different holdout manifest")
    calib = by_group(calibration)
    df = pd.read_parquet(reality_path)
    df = df[df["split"] == "train"].reset_index(drop=True)
    H.assert_no_leakage(manifest, df)
    d = residual_rows(df, calib, calibration["warm_after_s"])
    groups = groups or sorted(d["group"].unique())
    p0 = dict(RESIDUAL_PARAMS, **(params or {}), num_threads=threads)
    rng = np.random.default_rng(p0["seed"])
    cats = list(F.CATEGORICAL)
    models, info_rows = {}, {}
    for g in groups:
        dg = d[(d["group"] == g) & (d["phys_total_mj"] > MIN_PHYS_MJ)].reset_index(drop=True)
        vehs = np.sort(dg["veh_id"].unique())
        held = rng.choice(vehs, size=max(1, int(round(RESIDUAL_VALID_VEHICLES * len(vehs)))), replace=False)
        valid = dg["veh_id"].isin(held).to_numpy()
        if valid.all() or not valid.any():
            log(f"residual {g}: {len(vehs)} training vehicle(s), no vehicle-grouped early stopping possible; skipped")
            continue
        y = np.clip(dg["meas_total_mj"].to_numpy() / dg["phys_total_mj"].to_numpy(), *RATIO_CLIP)
        w = dg["phys_total_mj"].to_numpy()
        text, info = _fit(lgb, p0, dg[list(F.RESIDUAL_FEATURES)], y, w, ~valid, valid, cats)
        fname = f"{g}.txt"
        (tmp / fname).write_text(text)
        const = float(np.sum(dg["meas_total_mj"]) / np.sum(dg["phys_total_mj"]))
        models[g] = {"file": fname, **info, "constant_ratio_train": const}
        info_rows[g] = {"rows": int(len(dg)), "vehicles": int(len(vehs)), "early_stopping_vehicles": int(len(held)),
                        "km": float(dg["match_length_m"].sum() / 1e3)}
        log(f"residual {g}: {info['best_iteration']} rounds, sum(real)/sum(physics) {const:.3f}, {len(vehs)} vehicles")
    body = {"schema": RESIDUAL_SCHEMA, "features": list(F.RESIDUAL_FEATURES), "categorical": cats,
            "target": "measured / calibrated physics energy per traversal (fuel LHV + battery terminal), "
                      f"clipped to {list(RATIO_CLIP)}, weight = physics energy",
            "multiplier_clip": list(MULTIPLIER_CLIP), "graph_enums": summary["graph_enums"],
            "params": {k: v for k, v in p0.items() if k != "num_threads"},
            "early_stopping_split": f"whole vehicles: {RESIDUAL_VALID_VEHICLES:.0%} of the training vehicles",
            "training": {"reality_sha256": summary["sha256"], "holdout_id": manifest["id"],
                         "calibration_id": calibration["id"], "warm_after_s": calibration["warm_after_s"],
                         "graph_version": summary["graph_version"], "groups": info_rows, "lightgbm": lgb.__version__},
            "models": models}
    return _finish_dir(out, tmp, body, ("features", "params", "training"))


class Residual:
    def __init__(self, boosters: dict, manifest: dict):
        self.boosters, self.manifest = boosters, manifest

    @classmethod
    def load(cls, model_dir, graph_meta: dict | None = None) -> "Residual":
        root = Path(model_dir)
        man = json.loads((root / "manifest.json").read_text())
        if man.get("schema") != RESIDUAL_SCHEMA:
            raise ValueError(f"unsupported residual schema {man.get('schema')!r}")
        _check_enums(man, graph_meta)
        return cls(_load_boosters(root, man), man)

    def groups(self) -> list[str]:
        return list(self.boosters)

    def multiplier(self, group: str, x: pd.DataFrame) -> np.ndarray:
        b = self.boosters[group]
        return np.clip(b.predict(x.reset_index(drop=True)[list(F.RESIDUAL_FEATURES)], num_threads=0), *MULTIPLIER_CLIP)
