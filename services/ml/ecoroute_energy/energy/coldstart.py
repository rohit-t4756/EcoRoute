"""Trip-level cold-start excess: calibration on measured VED trip starts, and the per-profile table
that the energy snapshot carries (Phase 7). It's added to trip totals and does not affect ranking.

Calibration (`calibrate`): evaluate.cold_start gives the mean measured excess over the first
`warm_after_s` of each trip (measured energy - warm ratio x calibrated physics), per ambient
temperature bin, training split, for petrol ICE and HEV. Physics says the excess falls as the
ambient rises. The measured hot bin rises again (likely A/C pull-down or trip-start idling, not an
engine-warm-up effect; the cabin model already carries A/C per edge), so the bins are made
non-increasing in temperature by weighted isotonic regression (pool adjacent violators, weight =
trips).

Table (`table`) per profile, MJ of fuel per trip at TEMPS_C (linear in the bin mean temperatures,
held constant beyond the outermost bins):
  measured        light-duty petrol (the ICE curve), light-duty HEV and PHEV-CS (the HEV curve);
  physics-scaled  every other combustion profile: the measured petrol curve x thermal-model
                  excess(profile, T) / thermal-model excess(car_medium_petrol, T), both on the
                  reference stop-and-go trace, forced non-increasing. The thermal model warms up far
                  too slowly (energy model card), so only its ratio between vehicles is used. A
                  hybrid whose engine stays off on that trace (PHEV-CD) gets ~0. Unvalidated;
  none            BEV: no engine (battery and cabin pre-conditioning are not modelled).
"""
from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

from ..physics import Trace, Weather
from ..profiles import DATA, load_profile
from ..simulate import simulate

SCHEMA = "ecoroute.cold-start/1"
DEFAULT_PATH = DATA / "cold_start_ved.json"
TEMPS_C = (-30.0, -20.0, -10.0, 0.0, 10.0, 20.0, 30.0, 40.0)
MEASURED_CLASSES = ("car_small", "car_medium", "car_large", "suv", "light_truck")
CURVE_OF_POWERTRAIN = {"petrol": "ice", "hev": "hev", "phev_cs": "hev"}   # measured directly
REFERENCE = ("car_medium_petrol", "ice")  # physics-scaled profiles: its engine always runs, so the ratio is stable


def _reference_speed(window_s: float) -> np.ndarray:
    """SYNTHETIC urban stop-and-go (0 -> 12 m/s in 12 s, 18 s cruise, 10 s braking, 10 s idle),
    cut to the calibration window; used only for the thermal-model ratio between vehicles."""
    one = np.concatenate([np.linspace(0, 12, 12), np.full(18, 12.0), np.linspace(12, 0, 10), np.zeros(10)])
    n = int(window_s)
    return np.tile(one, n // len(one) + 1)[:n]


def isotonic_decreasing(y, w) -> np.ndarray:
    """Weighted least-squares non-increasing fit (pool adjacent violators)."""
    blocks = []  # [mean, weight, count]
    for yi, wi in zip(np.asarray(y, float), np.asarray(w, float)):
        blocks.append([yi, wi, 1])
        while len(blocks) > 1 and blocks[-2][0] < blocks[-1][0]:
            m2, w2, n2 = blocks.pop()
            m1, w1, n1 = blocks.pop()
            blocks.append([(m1 * w1 + m2 * w2) / (w1 + w2), w1 + w2, n1 + n2])
    return np.concatenate([np.full(n, m) for m, _, n in blocks])


def calibrate(reality_path, calibration_path, out_path=DEFAULT_PATH) -> dict:
    from .calibrate import by_group
    from .evaluate import cold_start
    calibration = json.loads(Path(calibration_path).read_text())
    summary = json.loads(Path(reality_path).with_suffix(".json").read_text())
    real = pd.read_parquet(reality_path)
    cs = cold_start(real, by_group(calibration), calibration["warm_after_s"])
    curves = {}
    for g, bins in cs["by_temperature"].items():
        rows = sorted(bins.items(), key=lambda kv: kv[1]["temp_c_mean"])
        y = [b["excess_mj_mean"] for _, b in rows]
        w = [b["trips"] for _, b in rows]
        curves[g] = {"bins": [{"range_c": k, **b} for k, b in rows],
                     "temp_c": [b["temp_c_mean"] for _, b in rows],
                     "excess_mj": isotonic_decreasing(y, w).tolist()}
    body = {"schema": SCHEMA, "window_s": cs["window_s"], "warm_ratio": cs["warm_ratio"],
            "calibration_id": calibration["id"], "reality_sha256": summary["sha256"],
            "holdout_id": summary["holdout_id"], "split": "train", "curves": curves,
            "method": "mean measured trip-start excess per ambient bin; isotonic non-increasing in temperature"}
    body["id"] = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:12]
    Path(out_path).write_text(json.dumps(body, indent=2, sort_keys=True) + "\n")
    return body


@lru_cache(maxsize=None)
def _model_excess(pid: str, temp_c: float, window_s: float) -> float:
    p = load_profile(pid)
    return simulate(p, Trace(_reference_speed(window_s)), Weather(temp_c=temp_c), cold_start=True).cold_start_mj


def table(profile_ids, cal: dict, temps_c=TEMPS_C) -> dict:
    """{"temps_c", "unit", "profiles": {pid: {"fuel_mj": [...], "source": ...}}}."""
    t = np.asarray(temps_c, float)
    measured = {g: np.interp(t, c["temp_c"], c["excess_mj"]) for g, c in cal["curves"].items()}
    out = {}
    for pid in profile_ids:
        p = load_profile(pid)
        if p.kind == "bev":
            out[pid] = {"fuel_mj": [0.0] * len(t), "source": "none: no engine (battery/cabin pre-conditioning not modelled)"}
            continue
        g = CURVE_OF_POWERTRAIN.get(p.powertrain)
        if g in measured and p.vehicle_class in MEASURED_CLASSES:
            out[pid] = {"fuel_mj": measured[g].tolist(),
                        "source": f"measured: VED {g} trip-start excess (first {cal['window_s']:.0f} s), cold start {cal['id']}"}
            continue
        ref, rg = REFERENCE
        ratio = np.array([_model_excess(pid, float(x), cal["window_s"]) /
                          max(_model_excess(ref, float(x), cal["window_s"]), 1e-9) for x in t])
        out[pid] = {"fuel_mj": np.minimum.accumulate(measured[rg] * ratio).tolist(),
                    "source": f"physics-scaled, unvalidated: VED {rg} curve x thermal-model ratio to {ref}"}
    return {"temps_c": t.tolist(), "unit": "MJ fuel (LHV) per trip, cold engine at ambient temperature",
            "window_s": cal["window_s"], "id": cal["id"], "profiles": out}


def load(path=DEFAULT_PATH) -> dict:
    cal = json.loads(Path(path).read_text())
    if cal.get("schema") != SCHEMA:
        raise ValueError(f"unsupported cold-start schema {cal.get('schema')!r}")
    return cal
