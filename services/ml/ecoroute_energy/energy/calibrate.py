"""Calibration of the Willans engine parameters on real fuel measurements (training split only).

The physics fuel of a fuel-burning profile is, per traversal,
    fuel = idle_fuel_kw_per_l * displacement * engine_on_s + shaft_equiv / eta_indicated
where shaft_equiv is the engine shaft energy (for hybrids including the SOC-neutral correction,
which also scales with 1 / eta_indicated). Neither engine_on_s nor shaft_equiv depends on the two
Willans parameters, so a linear fit of measured fuel on (displacement x engine_on_s, shaft_equiv)
calibrates them without re-running the physics, and the calibrated fuel is that linear form.

The fit runs on chain sums (per-traversal fuel is too noisy at second-level alignment) of warm
traversals (after the cold-start period, found from the data as the elapsed time at which the
decline of the measured/physics ratio ends; one threshold, the largest over the groups, is used
everywhere), with fuel measured by the OBD fuel
rate or MAF (the absolute-load estimate is excluded), by iteratively reweighted least squares with
Huber weights on relative residuals. Vehicle-cluster bootstrap gives the confidence intervals.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..profiles import load_profile

GROUP_POWERTRAIN = {"ice": "petrol", "hev": "hev"}   # comparison group -> calibrated powertrain template
CALIBRATED_CLASSES = ("car_small", "car_medium", "car_large", "suv", "light_truck")  # light duty only
FUEL_SOURCES_FIT = (1, 2)       # fuel_rate, maf (traces.ved.FUEL_SOURCES)
ELAPSED_BINS_S = np.r_[np.arange(0, 1800, 60), 2400, 3600, np.inf]
WARM_WINDOW = 6         # bins (minutes): a bin is warm once its ratio is within WARM_TOL of the
WARM_TOL = 0.03         # median of itself and the next WARM_WINDOW - 1 bins (the decline has ended)
MIN_CHAIN_M = 200.0
HUBER_K = 1.345


def _template(group: str) -> tuple[float, float]:
    p = load_profile(f"car_medium_{GROUP_POWERTRAIN[group]}", calibrated=False)
    return p.idle_fuel_kw_per_l, p.eta_indicated


def decompose(df: pd.DataFrame, group: str) -> tuple[np.ndarray, np.ndarray]:
    """(idle regressor in MJ per (kW/L), shaft-equivalent MJ) per row of the reality table."""
    idle0, eta0 = _template(group)
    x_idle = df["displacement_l"].to_numpy() * df["phys_engine_on_s"].to_numpy() / 1000.0
    shaft_eq = eta0 * (df["phys_fuel_mj"].to_numpy() - idle0 * x_idle)
    return x_idle, shaft_eq


def warmup_curve(df: pd.DataFrame, group: str) -> pd.DataFrame:
    """Measured / physics fuel per elapsed-time bin (training split, fit fuel sources)."""
    d = _fit_rows(df, group)
    b = pd.cut(d["elapsed_s"], ELAPSED_BINS_S, right=False)
    g = d.groupby(b, observed=True).agg(meas=("meas_fuel_mj", "sum"), phys=("phys_fuel_mj", "sum"),
                                        km=("match_length_m", lambda x: x.sum() / 1e3))
    g["ratio"] = g["meas"] / g["phys"]
    g["from_s"] = [iv.left for iv in g.index]
    return g.reset_index(drop=True)


def warm_threshold(curve: pd.DataFrame) -> float:
    """Start of the first elapsed-time bin where the cold-start decline of measured/physics has
    ended. Compared with a local window, not a late-trip plateau: long trips are mostly highway
    driving, so late bins differ in regime as well as in engine temperature."""
    r = curve["ratio"].to_numpy()
    for i in range(len(r) - WARM_WINDOW + 1):
        if r[i] <= (1 + WARM_TOL) * np.median(r[i:i + WARM_WINDOW]):
            return float(curve["from_s"].iloc[i])
    raise ValueError("no end of the cold-start decline found")


def _fit_rows(df: pd.DataFrame, group: str) -> pd.DataFrame:
    return df[(df["group"] == group) & (df["split"] == "train") & df["fuel_source"].isin(FUEL_SOURCES_FIT)
              & np.isfinite(df["meas_fuel_mj"]) & np.isfinite(df["phys_fuel_mj"])]


def _chains(df: pd.DataFrame, group: str, warm_s: float) -> pd.DataFrame:
    d = _fit_rows(df, group)
    d = d[d["elapsed_s"] >= warm_s]
    x_idle, shaft = decompose(d, group)
    c = d.assign(x_idle=x_idle, shaft=shaft).groupby("chain").agg(
        veh_id=("veh_id", "first"), y=("meas_fuel_mj", "sum"), x_idle=("x_idle", "sum"),
        shaft=("shaft", "sum"), m=("match_length_m", "sum"))
    return c[c["m"] >= MIN_CHAIN_M]


def _irls(c: pd.DataFrame, iters: int = 30) -> np.ndarray:
    X = c[["x_idle", "shaft"]].to_numpy()
    y = c["y"].to_numpy()
    w = 1.0 / np.maximum(y, 1e-6)           # relative errors
    beta = np.linalg.lstsq(X * np.sqrt(w)[:, None], y * np.sqrt(w), rcond=None)[0]
    for _ in range(iters):
        pred = X @ beta
        r = (y - pred) / np.maximum(pred, 1e-6)
        s = 1.4826 * np.median(np.abs(r - np.median(r)))
        u = np.abs(r) / max(s, 1e-9)
        hub = np.where(u <= HUBER_K, 1.0, HUBER_K / u)
        ww = hub / np.maximum(pred, 1e-6)
        new = np.linalg.lstsq(X * np.sqrt(ww)[:, None], y * np.sqrt(ww), rcond=None)[0]
        if np.allclose(new, beta, rtol=1e-8):
            break
        beta = new
    return beta


def fit_willans(df: pd.DataFrame, group: str, warm_s: float, *, n_boot: int = 200, seed: int = 3) -> dict:
    c = _chains(df, group, warm_s)
    if len(c) < 50:
        raise ValueError(f"too few chains to calibrate {group}: {len(c)}")
    a, b = _irls(c)
    rng = np.random.default_rng(seed)
    vehs = c["veh_id"].unique()
    by = {v: g for v, g in c.groupby("veh_id")}
    boot = []
    for _ in range(n_boot):
        pick = rng.choice(vehs, len(vehs))
        boot.append(_irls(pd.concat([by[v] for v in pick])))
    boot = np.array(boot)
    idle0, eta0 = _template(group)
    per_veh = c.assign(pred=c["x_idle"] * a + c["shaft"] * b).groupby("veh_id")[["y", "pred"]].sum()
    vb = per_veh["y"] / per_veh["pred"] - 1
    return {
        "group": group, "powertrain": GROUP_POWERTRAIN[group], "chains": int(len(c)), "vehicles": int(len(vehs)),
        "km": float(c["m"].sum() / 1e3), "warm_after_s": warm_s,
        "idle_fuel_kw_per_l": float(a), "eta_indicated": float(1.0 / b),
        "ci90": {"idle_fuel_kw_per_l": np.quantile(boot[:, 0], [0.05, 0.95]).tolist(),
                 "eta_indicated": np.quantile(1.0 / boot[:, 1], [0.05, 0.95]).tolist()},
        "template": {"idle_fuel_kw_per_l": idle0, "eta_indicated": eta0},
        "per_vehicle_bias_std": float(vb.std(ddof=1)) if len(vb) > 1 else None,
        "fuel_sources": list(FUEL_SOURCES_FIT), "classes": list(CALIBRATED_CLASSES),
    }


def calibrated_fuel(df: pd.DataFrame, calib: dict) -> np.ndarray:
    """Physics fuel with calibrated Willans parameters (rows of calibrated groups; others unchanged)."""
    out = df["phys_fuel_mj"].to_numpy(np.float64).copy()
    for group, c in calib.items():
        m = (df["group"] == group).to_numpy()
        if not m.any():
            continue
        x_idle, shaft = decompose(df[m], group)
        out[m] = c["idle_fuel_kw_per_l"] * x_idle + shaft / c["eta_indicated"]
    return out


def by_group(calibration: dict) -> dict:
    """Calibration file -> {group: fit} (the input of calibrated_fuel)."""
    return {e[0]["fit"]["group"]: e[0]["fit"] for e in calibration["powertrains"].values()}


SCHEMA = "ecoroute.calibration/1"


def run(reality_path, out_path, *, groups=tuple(GROUP_POWERTRAIN), n_boot: int = 200, log=print) -> dict:
    """Fit every group and write the calibration file read by profiles.load_profile."""
    import hashlib
    import json
    from pathlib import Path
    summary = json.loads(Path(reality_path).with_suffix(".json").read_text())
    df = pd.read_parquet(reality_path, columns=["group", "split", "fuel_source", "meas_fuel_mj", "phys_fuel_mj",
                                                "elapsed_s", "match_length_m", "chain", "veh_id",
                                                "displacement_l", "phys_engine_on_s"])
    curves = {g: warmup_curve(df, g) for g in groups}
    thresholds = {g: warm_threshold(c) for g, c in curves.items()}
    warm_s = max(thresholds.values())
    log(f"warm-up thresholds {thresholds} -> {warm_s} s")
    fits = {}
    for g in groups:
        fits[g] = fit_willans(df, g, warm_s, n_boot=n_boot)
        log(f"{g}: eta_indicated {fits[g]['eta_indicated']:.3f}, idle {fits[g]['idle_fuel_kw_per_l']:.2f} kW/L "
            f"({fits[g]['chains']} chains, {fits[g]['vehicles']} vehicles)")
    body = {
        "schema": SCHEMA, "source": "VED training split (energy.calibrate)",
        "reality_sha256": summary["sha256"], "holdout_id": summary["holdout_id"],
        "warm_after_s": warm_s, "warm_thresholds_s": thresholds,
        "warmup_curves": {g: c[["from_s", "km", "ratio"]].round(4).to_dict("list") for g, c in curves.items()},
        "powertrains": {f["powertrain"]: [{"classes": list(CALIBRATED_CLASSES),
                                            "params": {"idle_fuel_kw_per_l": round(f["idle_fuel_kw_per_l"], 4),
                                                       "eta_indicated": round(f["eta_indicated"], 4)},
                                            "fit": f}] for f in fits.values()},
    }
    body["id"] = hashlib.sha256(json.dumps(body, sort_keys=True, default=float).encode()).hexdigest()[:12]
    Path(out_path).write_text(json.dumps(body, indent=2, default=float) + "\n")
    return body
