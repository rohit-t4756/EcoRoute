"""Derive light-duty vehicle-class parameters from US EPA "Test Car List" data.

Source: https://www.epa.gov/compliance-and-fuel-economy-data/data-cars-used-testing-fuel-economy
(XLSX per model year). Each vehicle's coastdown target road load F = A + B*v + C*v^2
(lbf, mph) and equivalent test weight (ETW) are converted to:

    mass_kg = ETW                     (test mass: curb mass plus a standard load)
    crr0    = A / (m g)               (effective: includes non-driven driveline drag)
    crr1    = B / (m g)  [s/m]        (speed-linear rolling/driveline term)
    cda_m2  = 2 C / rho_ref

rho_ref is the air density at the coastdown standard conditions (see RHO_REF).

    python -m ecoroute_energy.tools.epa_testcar --out ecoroute_energy/data/epa_light_duty.json FILE.xlsx ...
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np

from ..constants import G, LB_KG, LBF_N, MPH_MS, R_DRY_AIR

# ASSUMPTION (verify): SAE J1263/J2263 standard conditions of 20 degC and 98.21 kPa.
RHO_REF = 98_210.0 / (R_DRY_AIR * 293.15)

# Class boundaries are definitions chosen for EcoRoute, applied to the EPA data.
CAR_TYPES = {"Car", "Both"}
CLASS_RULES = (
    ("car_small", CAR_TYPES, 0, 3500),
    ("car_medium", CAR_TYPES, 3500, 4500),
    ("car_large", CAR_TYPES, 4500, 99999),
    ("suv", {"Truck"}, 0, 5500),
    ("light_truck", {"Truck"}, 5500, 99999),
)
STATS = ("mass_kg", "crr0", "crr1_s_per_m", "cda_m2", "rated_kw")
MIN_N = 15  # a powertrain-specific median needs at least this many vehicles

COLS = {
    "make": "Represented Test Veh Make", "model": "Represented Test Veh Model",
    "vid": "Test Vehicle ID", "type": "Vehicle Type", "etw": "Equivalent Test Weight (lbs.)",
    "hp": "Rated Horsepower", "fuel": "Test Fuel Type Description", "police": "Police - Emergency Vehicle?",
    "A": "Target Coef A (lbf)", "B": "Target Coef B (lbf/mph)", "C": "Target Coef C (lbf/mph**2)",
    "year": "Model Year",
}


def coastdown_to_physics(a_lbf: float, b_lbf_mph: float, c_lbf_mph2: float, etw_lb: float) -> dict:
    m = etw_lb * LB_KG
    return {
        "mass_kg": m,
        "crr0": a_lbf * LBF_N / (m * G),
        "crr1_s_per_m": b_lbf_mph * LBF_N / MPH_MS / (m * G),
        "cda_m2": 2.0 * c_lbf_mph2 * LBF_N / MPH_MS**2 / RHO_REF,
    }


def vehicle_class(vehicle_type: str, etw_lb: float) -> str | None:
    for name, types, lo, hi in CLASS_RULES:
        if vehicle_type in types and lo < etw_lb <= hi:
            return name
    return None


def powertrain_group(fuel_description: str) -> str | None:
    f = (fuel_description or "").lower()
    if f == "electricity":
        return "bev"
    if "diesel" in f:
        return "ice_diesel"
    if "gasoline" in f or f.startswith("cold co"):
        return "ice_gasoline"
    return None  # hydrogen, E85: not used


def read_rows(path: Path):
    import openpyxl
    ws = openpyxl.load_workbook(path, read_only=True).worksheets[0]
    it = ws.iter_rows(values_only=True)
    header = next(it)
    missing = [c for c in COLS.values() if c not in header]
    if missing:
        raise ValueError(f"{path.name}: missing columns {missing}")
    ix = {k: header.index(c) for k, c in COLS.items()}
    for r in it:
        yield {k: r[i] for k, i in ix.items()}


def vehicles(paths):
    """Unique tested vehicles (one per make/model/vehicle id/road-load set), non-police."""
    seen = {}
    for p in paths:
        for r in read_rows(Path(p)):
            if r["police"] == "Y" or any(r[k] in (None, "") for k in ("etw", "A", "B", "C", "type")):
                continue
            if r["A"] <= 0 or r["C"] <= 0:
                continue
            key = (r["make"], r["model"], r["vid"], r["etw"], r["A"], r["B"], r["C"])
            seen.setdefault(key, r)
    for r in seen.values():
        cls = vehicle_class(r["type"], float(r["etw"]))
        group = powertrain_group(r["fuel"])
        if cls is None or group is None:
            continue
        rec = coastdown_to_physics(float(r["A"]), float(r["B"]), float(r["C"]), float(r["etw"]))
        rec["rated_kw"] = float(r["hp"]) * 0.745699872 if r["hp"] not in (None, "", 0) else np.nan
        rec.update(vehicle_class=cls, group=group, year=r["year"])
        yield rec


def _summary(recs) -> dict:
    out = {"n": len(recs)}
    for k in STATS:
        x = np.array([r[k] for r in recs], float)
        x = x[np.isfinite(x)]
        if len(x):
            out[k] = {"median": float(np.median(x)), "p25": float(np.percentile(x, 25)),
                      "p75": float(np.percentile(x, 75)), "n": int(len(x))}
    return out


def derive(paths) -> dict:
    recs = list(vehicles(paths))
    table = {}
    for name, *_ in CLASS_RULES:
        cls = [r for r in recs if r["vehicle_class"] == name]
        entry = {"all": _summary(cls)}
        for group in ("ice_gasoline", "ice_diesel", "bev"):
            g = [r for r in cls if r["group"] == group]
            if len(g) >= MIN_N:
                entry[group] = _summary(g)
        table[name] = entry
    return {
        "source": "US EPA Test Car List data (Data on Cars used for Testing Fuel Economy)",
        "source_url": "https://www.epa.gov/compliance-and-fuel-economy-data/data-cars-used-testing-fuel-economy",
        "files": [{"name": Path(p).name, "sha256": hashlib.sha256(Path(p).read_bytes()).hexdigest()} for p in paths],
        "model_years": sorted({int(r["year"]) for r in recs}),
        "method": {
            "mass_kg": "equivalent test weight (curb mass plus a standard load)",
            "crr0": "A/(m g): effective, includes non-driven driveline drag",
            "crr1_s_per_m": "B/(m g)",
            "cda_m2": "2C/rho_ref",
            "rho_ref_kg_m3": RHO_REF,
            "rho_ref_note": "ASSUMPTION (verify): SAE J1263/J2263 standard conditions 20 degC, 98.21 kPa",
            "class_rules_lb_etw": [[n, sorted(t), lo, hi] for n, t, lo, hi in CLASS_RULES],
            "dedupe": "one record per make/model/test vehicle id/ETW/A/B/C; police vehicles excluded",
            "min_n_per_powertrain": MIN_N,
        },
        "classes": table,
    }


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("files", nargs="+")
    p.add_argument("--out", required=True)
    args = p.parse_args(argv)
    result = derive(args.files)
    Path(args.out).write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    for name, e in result["classes"].items():
        a = e["all"]
        print(f"{name:12s} n={a['n']:4d} mass={a['mass_kg']['median']:.0f} crr0={a['crr0']['median']:.4f} "
              f"cda={a['cda_m2']['median']:.3f} groups={sorted(k for k in e if k != 'all')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
