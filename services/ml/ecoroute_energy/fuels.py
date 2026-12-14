"""Fuel energy and CO2 conversions from the sourced raw values in data/fuels.yaml."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

from .constants import BTU_J, GAL_L, LB_KG, M_C, M_CO2, M_H

BOUNDARY_FUEL = "tank-to-wheel (combustion CO2 only)"
BOUNDARY_ELECTRICITY = "plug-to-wheel energy (charging losses included) x configured grid factor"


@dataclass(frozen=True)
class Fuel:
    name: str
    unit: str                     # L or kg: the unit the fuel is sold in
    lhv_mj_per_unit: float        # central value
    lhv_range: tuple[float, float]
    co2_g_per_mj: float | None    # None: not sourced
    co2_g_per_mj_range: tuple[float, float] | None
    co2_basis: str | None

    def units_from_mj(self, mj: float) -> float:
        return mj / self.lhv_mj_per_unit

    def co2_g(self, mj: float) -> float | None:
        return None if self.co2_g_per_mj is None else mj * self.co2_g_per_mj


def _mj(btu: float) -> float:
    return btu * BTU_J / 1e6


@lru_cache(maxsize=None)
def fuel_table() -> dict[str, Fuel]:
    raw = yaml.safe_load((Path(__file__).parent / "data" / "fuels.yaml").read_text())["fuels"]
    out = {}
    for name, f in raw.items():
        if "lhv_btu_per_gal" in f:
            lo, hi = (_mj(x) / GAL_L for x in f["lhv_btu_per_gal"])
        else:
            lo, hi = (_mj(x) / LB_KG for x in f["lhv_btu_per_lb"])
        mid = (lo + hi) / 2
        co2 = co2_rng = None
        if "co2_g_per_gal" in f:
            g_per_unit = f["co2_g_per_gal"] / GAL_L
            co2, co2_rng = g_per_unit / mid, (g_per_unit / hi, g_per_unit / lo)
        elif f.get("co2_kg_per_kg_ideal_ch4"):
            g_per_kg = 1000 * M_CO2 / (M_C + 4 * M_H)
            co2, co2_rng = g_per_kg / mid, (g_per_kg / hi, g_per_kg / lo)
        out[name] = Fuel(name, f["unit"], mid, (lo, hi), co2, co2_rng, f.get("co2_basis"))
    return out


def get_fuel(name: str) -> Fuel:
    try:
        return fuel_table()[name]
    except KeyError:
        raise KeyError(f"unknown fuel {name!r}; known: {sorted(fuel_table())}") from None
