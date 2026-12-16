"""Vehicles for Phase 6: VED vehicles as profiles, powertrain families, profile features and the
parameter jitter used to make the generator set cover a range of vehicles.

A VED vehicle becomes a profile of the nearest class template (EPA Test Car List class rules on
equivalent test weight) with its own mass and displacement as overrides. VED's "Generalized_Weight"
is taken as curb weight (rounded to 500 lb); the EPA templates use equivalent test weight
(ETW is set from loaded vehicle weight = curb + 300 lb, 40 CFR 86.1803-01), so the same convention is applied here.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..profiles import Profile, load_profile, profile_ids

LB_KG = 0.45359237
ETW_ADD_LB = 300.0
# EPA class rules on ETW (lb), as in data/epa_light_duty.json "class_rules_lb_etw" for cars
CAR_CLASS_ETW_LB = ((3500.0, "car_small"), (4500.0, "car_medium"), (np.inf, "car_large"))

# Serving-time powertrain families of the surrogate, by profile kind; and the energy carriers each
# family's models predict (MJ per edge): fuel energy (LHV) and/or net battery terminal energy.
FAMILIES = {"ice": ("ice",), "hev": ("hev",), "phev_cd": ("phev_cd",), "bev": ("bev",)}
CARRIERS = {"ice": ("fuel_mj",), "hev": ("fuel_mj",), "phev_cd": ("fuel_mj", "battery_mj"), "bev": ("battery_mj",)}

# Profile parameters used as surrogate features (0 when a powertrain lacks the parameter)
PROFILE_FEATURES = (
    "mass_kg", "cda_m2", "crr0", "crr1_s_per_m", "rated_kw", "rotating_mass_factor", "eta_drivetrain",
    "eta_indicated", "idle_fuel_kw", "start_stop", "base_aux_w", "cabin_ua_w_per_k", "motor_eff",
    "regen_eff", "regen_fraction", "regen_max_kw_per_t", "batt_eff_25c", "ev_max_kw", "ev_max_ms",
    "buffer_kwh", "motor_max_kw", "heat_pump",
)
# Multiplicative jitter (uniform, +-) on template parameters for the generator set
JITTER = {"mass_kg": 0.25, "cda_m2": 0.15, "crr0": 0.2, "rated_kw": 0.3, "eta_indicated": 0.1,
          "idle_fuel_kw_per_l": 0.25, "displacement_l": 0.3, "base_aux_w": 0.4, "motor_eff": 0.04,
          "regen_eff": 0.05}
CLIP = {"eta_indicated": (0.15, 0.55), "motor_eff": (0.5, 0.98), "regen_eff": (0.3, 0.98)}


def family_of(p: Profile) -> str:
    for fam, kinds in FAMILIES.items():
        if p.kind in kinds:
            return fam
    raise ValueError(f"no family for kind {p.kind!r}")


def family_profiles(family: str) -> list[str]:
    return [pid for pid in profile_ids() if family_of(load_profile(pid)) == family]


def profile_features(p: Profile) -> dict:
    g = p.params.get
    return {
        "mass_kg": p.mass_kg, "cda_m2": p.cda_m2, "crr0": p.crr0, "crr1_s_per_m": p.crr1_s_per_m,
        "rated_kw": p.rated_kw, "rotating_mass_factor": p.rotating_mass_factor,
        "eta_drivetrain": p.eta_drivetrain, "eta_indicated": g("eta_indicated", 0.0),
        "idle_fuel_kw": g("idle_fuel_kw_per_l", 0.0) * g("displacement_l", 0.0),
        "start_stop": float(bool(g("start_stop", False))), "base_aux_w": p.base_aux_w,
        "cabin_ua_w_per_k": p.cabin_ua_w_per_k, "motor_eff": g("motor_eff", 0.0),
        "regen_eff": g("regen_eff", 0.0), "regen_fraction": g("regen_fraction", 0.0),
        "regen_max_kw_per_t": g("regen_max_kw_per_t", 0.0), "batt_eff_25c": g("batt_eff_25c", 0.0),
        "ev_max_kw": g("ev_max_kw", 0.0), "ev_max_ms": g("ev_max_ms", 0.0), "buffer_kwh": g("buffer_kwh", 0.0),
        "motor_max_kw": g("motor_max_kw", 0.0), "heat_pump": float(bool(g("heat_pump", False))),
    }


def jittered(pid: str, rng: np.random.Generator) -> Profile:
    """Profile `pid` (calibrated where available) with JITTER applied, all draws from `rng`."""
    base = load_profile(pid)
    over = {}
    for k, s in JITTER.items():
        if k in base.params:
            v = base.params[k] * rng.uniform(1 - s, 1 + s)
            lo, hi = CLIP.get(k, (-np.inf, np.inf))
            over[k] = float(np.clip(v, lo, hi))
    return load_profile(pid, over)


def car_class(etw_lb: float) -> str:
    for upper, cls in CAR_CLASS_ETW_LB:
        if etw_lb < upper:
            return cls
    return CAR_CLASS_ETW_LB[-1][1]


VED_POWERTRAIN = {"ICE": "petrol", "HEV": "hev", "PHEV": "phev", "EV": "bev"}


def ved_profile(static: pd.Series, mode: str | None = None, *, calibrated: bool = True) -> Profile:
    """Profile for one VED vehicle (row of traces.ved.load_static). PHEVs need mode 'cd' or 'cs'.
    calibrated=False: template parameters only (the reality table's physics columns)."""
    pt = VED_POWERTRAIN[static["powertrain"]]
    if pt == "phev":
        if mode not in ("cd", "cs"):
            raise ValueError("a PHEV profile needs mode 'cd' or 'cs'")
        pt = f"phev_{mode}"
    weight = float(static["weight_lb"]) if np.isfinite(static["weight_lb"]) else np.nan
    cls = "suv" if str(static.get("vehicle_class", "")).upper() == "SUV" else \
        car_class(weight + ETW_ADD_LB) if np.isfinite(weight) else "car_medium"
    over = {}
    if np.isfinite(weight):
        over["mass_kg"] = (weight + ETW_ADD_LB) * LB_KG
    disp = static.get("displacement_l", np.nan)
    if pt != "bev" and disp is not None and np.isfinite(disp):
        over["displacement_l"] = float(disp)
    return load_profile(f"{cls}_{pt}", over, calibrated=calibrated)
