"""One trace x one profile x one weather -> energy, fuel, CO2 (the physics generator)."""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .fuels import BOUNDARY_ELECTRICITY, BOUNDARY_FUEL, get_fuel
from .physics import Trace, Weather, road_load
from .powertrains import run_powertrain
from .profiles import Profile, environment
from .thermal import battery_efficiency, coolant_warmup, hvac_power


@dataclass
class SimResult:
    profile_id: str
    validation_status: str
    distance_m: float
    duration_s: float
    fuel_mj: float                 # fuel energy (LHV), incl. SOC correction and cold start if requested
    fuel_units: float              # L or kg (see fuel_unit)
    fuel_unit: str | None
    battery_kwh: float             # net energy out of the cells (negative: net charged)
    grid_kwh: float                # battery_kwh / charger efficiency (PHEV-CD, BEV)
    co2_g: float | None
    co2_note: str
    cold_start_mj: float
    power_clipped_s: int
    regen_spilled_kj: float
    boundary: dict
    per_interval: dict = field(repr=False)

    def per_km(self, value: float) -> float:
        return value / (self.distance_m / 1000)


def simulate(p: Profile, trace: Trace, weather: Weather | None = None, *, cold_start: bool = False,
             grid_g_per_kwh: float | None = None, hvac: bool = True) -> SimResult:
    w = weather or Weather()
    iv = trace.intervals()
    surface = trace.surface
    if not isinstance(surface, str):
        surface = np.asarray(surface)[1:]  # an interval takes the surface of its later sample
    rl = road_load(p, iv, w, surface)
    v = iv["v"]

    aux_e = float(p.base_aux_w)
    aux_m = 0.0
    if hvac:
        hv = hvac_power(p, w.temp_c, w.solar_w_m2, waste_heat=p.kind in ("ice", "hev"))
        aux_e += hv["electric_w"]
        aux_m += hv["mechanical_w"]
    if p.kind == "bev" and w.temp_c < 0:
        aux_e += p.battery_heater_w

    pt = run_powertrain(p, rl["p_wheel"], v, aux_e, aux_m, w.temp_c)
    fuel_w = pt.fuel_w
    cold_j = 0.0
    if cold_start and p.kind != "bev":
        mult, _ = coolant_warmup(p, fuel_w, pt.shaft_w, w.temp_c, pt.engine_on)
        cold_j = float(((mult - 1.0) * fuel_w).sum())
    fuel_j = float(fuel_w.sum()) + pt.fuel_soc_correction_j + cold_j
    fuel_mj = fuel_j / 1e6
    battery_kwh = float(pt.cell_w.sum()) / 3.6e6
    grid_kwh = battery_kwh / p.charger_eff if p.kind in ("bev", "phev_cd") else 0.0

    notes, co2 = [], 0.0
    fuel = None
    if p.fuel != "electricity":
        fuel = get_fuel(p.fuel)
        c = fuel.co2_g(fuel_mj)
        if c is None:
            co2 = None
            notes.append(f"no sourced CO2 factor for {p.fuel}")
        else:
            co2 += c
    if p.kind in ("bev", "phev_cd"):
        if grid_g_per_kwh is None:
            co2 = None
            notes.append("grid factor not set")
        elif co2 is not None:
            co2 += grid_kwh * grid_g_per_kwh
    return SimResult(
        profile_id=p.id, validation_status=p.validation_status,
        distance_m=float(v.sum()), duration_s=float(len(v)),
        fuel_mj=fuel_mj, fuel_units=fuel.units_from_mj(fuel_mj) if fuel else 0.0,
        fuel_unit=fuel.unit if fuel else None,
        battery_kwh=battery_kwh, grid_kwh=grid_kwh, co2_g=co2, co2_note="; ".join(notes) or "ok",
        cold_start_mj=cold_j / 1e6, power_clipped_s=pt.clipped_s, regen_spilled_kj=pt.regen_spilled_j / 1e3,
        boundary={"fuel": BOUNDARY_FUEL, "electricity": BOUNDARY_ELECTRICITY, "grid_g_per_kwh": grid_g_per_kwh},
        per_interval={"v": v, "p_wheel": rl["p_wheel"], "fuel_w": fuel_w, "cell_w": pt.cell_w,
                      "shaft_w": pt.shaft_w, "engine_on": pt.engine_on,
                      "battery_eff": battery_efficiency(p, w.temp_c) if p.kind != "ice" else 1.0},
    )


def cold_start_table(p: Profile, trace: Trace, temps_c, weather: Weather | None = None) -> list[dict]:
    """Per-trip cold-start excess fuel (MJ) for a trace at each ambient temperature."""
    base = weather or Weather()
    rows = []
    for t in temps_c:
        w = Weather(**{**base.__dict__, "temp_c": float(t)})
        r = simulate(p, trace, w, cold_start=True)
        rows.append({"temp_c": float(t), "excess_mj": r.cold_start_mj,
                     "excess_units": get_fuel(p.fuel).units_from_mj(r.cold_start_mj) if p.fuel != "electricity" else 0.0})
    return rows
