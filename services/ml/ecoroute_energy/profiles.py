"""Vehicle profiles: class template x powertrain template, with explicit ids and provenance."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import yaml

DATA = Path(__file__).parent / "data"
VALIDATION_STATUS = "physics-only, unvalidated"  # default; Phase 6 results in data/energy_validation.json
EPA_GROUP = {"petrol": "ice_gasoline", "lpg": "ice_gasoline", "cng": "ice_gasoline", "hev": "ice_gasoline",
             "phev_cs": "ice_gasoline", "phev_cd": "ice_gasoline", "diesel": "ice_diesel", "bev": "bev"}


@lru_cache(maxsize=None)
def _yaml(name: str) -> dict:
    return yaml.safe_load((DATA / name).read_text())


@lru_cache(maxsize=None)
def epa_table() -> dict:
    return json.loads((DATA / "epa_light_duty.json").read_text())


@lru_cache(maxsize=None)
def calibration() -> dict:
    """Parameters calibrated on real measurements (energy.calibrate; empty if none yet)."""
    f = DATA / "calibration_ved.json"
    return json.loads(f.read_text()) if f.exists() else {}


@lru_cache(maxsize=None)
def validation() -> dict:
    """Per-profile validation status, sigma_sys and serving path from the Phase 6 evaluation."""
    f = DATA / "energy_validation.json"
    return json.loads(f.read_text()) if f.exists() else {}


def environment() -> dict:
    return _yaml("environment.yaml")


@dataclass(frozen=True)
class Profile:
    id: str
    vehicle_class: str
    powertrain: str
    kind: str                   # ice, hev, phev_cd, bev
    fuel: str                   # gasoline, diesel, cng, lpg, electricity
    params: dict = field(hash=False)
    sources: dict = field(hash=False)
    validation_status: str = VALIDATION_STATUS

    def __getattr__(self, name):
        try:
            return self.params[name]
        except KeyError:
            raise AttributeError(name) from None


def profile_ids() -> list[str]:
    return [f"{c}_{p}" for c, pts in _yaml("combos.yaml")["combos"].items() for p in pts]


def _split(pid: str) -> tuple[str, str]:
    combos = _yaml("combos.yaml")["combos"]
    for cls, pts in combos.items():
        for pt in pts:
            if pid == f"{cls}_{pt}":
                return cls, pt
    raise KeyError(f"unknown profile id {pid!r}; see profile_ids()")


def load_profile(pid: str, overrides: dict | None = None, *, calibrated: bool = True) -> Profile:
    """Profile `pid` = class template x powertrain template, then (calibrated=True) any parameters
    calibrated on real data for this class and powertrain, then user overrides."""
    cls, pt = _split(pid)
    ctpl = dict(_yaml("classes.yaml")["classes"][cls])
    ptpl = dict(_yaml("powertrains.yaml")["powertrains"][pt])
    params, sources = {}, {}
    epa_cls = ctpl.pop("epa_class", None)
    for k, v in ctpl.items():
        if v == "epa":
            entry = epa_table()["classes"][epa_cls]
            group = EPA_GROUP[pt] if EPA_GROUP[pt] in entry else "all"
            params[k] = entry[group][k]["median"]
            sources[k] = f"epa_testcar:{epa_cls}/{group}"
        else:
            params[k], sources[k] = v, "assumption"
    kind, fuel = ptpl.pop("kind"), ptpl.pop("fuel")
    for k, v in ptpl.items():
        params[k], sources[k] = v, "assumption"
    cal = calibration() if calibrated else {}
    for entry in cal.get("powertrains", {}).get(pt, []):
        if cls in entry["classes"]:
            for k, v in entry["params"].items():
                params[k], sources[k] = v, f"calibrated:{cal['id']}"
    for k, v in (overrides or {}).items():
        if k not in params:
            raise KeyError(f"override of unknown parameter {k!r}")
        params[k], sources[k] = v, "user override"
    _validate(pid, params)
    status = validation().get("profiles", {}).get(pid, {}).get("validation_status", VALIDATION_STATUS)
    return Profile(pid, cls, pt, kind, fuel, params, sources, status)


_RANGES = {
    "mass_kg": (50, 60000), "cda_m2": (0.1, 12), "crr0": (0.002, 0.05), "crr1_s_per_m": (-0.01, 0.01),
    "rated_kw": (1, 1000), "rotating_mass_factor": (0, 0.3), "eta_drivetrain": (0.5, 1.0),
    "eta_indicated": (0.15, 0.55), "motor_eff": (0.5, 1.0), "regen_eff": (0.3, 1.0),
    "regen_fraction": (0, 1), "batt_eff_25c": (0.7, 1.0), "charger_eff": (0.5, 1.0),
}


def _validate(pid: str, params: dict) -> None:
    for k, (lo, hi) in _RANGES.items():
        if k in params and not lo <= params[k] <= hi:
            raise ValueError(f"{pid}: {k}={params[k]} outside [{lo}, {hi}]")
