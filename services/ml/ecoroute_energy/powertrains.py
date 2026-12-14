"""Powertrain models: from wheel power to fuel power and battery power, per 1 s interval.

ICE uses a Willans line: fuel power = idle intercept + shaft power / eta_indicated, with
fuel cut while braking above a speed and optional start-stop. HEV/PHEV-CS are charge
sustaining, with the final SOC change converted to equivalent fuel. BEV and PHEV-CD
draw from the battery, with regeneration limited by power and braking share.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .profiles import Profile
from .thermal import battery_efficiency

STOPPED_MS = 0.1


@dataclass
class PowertrainResult:
    fuel_w: np.ndarray            # fuel power (LHV), per interval
    shaft_w: np.ndarray           # engine shaft power, per interval
    engine_on: np.ndarray
    cell_w: np.ndarray            # battery cell power (+ discharge), per interval
    clipped_s: int                # intervals where demand exceeded rated power
    fuel_soc_correction_j: float = 0.0
    regen_spilled_j: float = 0.0


def _ice(p: Profile, pw, v, aux_e, aux_m) -> PowertrainResult:
    rated = p.rated_kw * 1000
    shaft = np.maximum(pw, 0.0) / p.eta_drivetrain + aux_e / p.alternator_eff + aux_m
    clipped = int((shaft > rated + aux_e / p.alternator_eff + aux_m).sum())
    shaft = np.minimum(shaft, rated + aux_e / p.alternator_eff + aux_m)
    idle = p.idle_fuel_kw_per_l * p.displacement_l * 1000
    stopped = v < STOPPED_MS
    fuel_cut = (pw < 0) & (v > p.fuel_cut_min_ms)
    engine_off = stopped & bool(p.start_stop)
    fuel = idle + shaft / p.eta_indicated
    fuel = np.where(fuel_cut, 0.0, fuel)
    # with start-stop, auxiliaries run from the battery and are recharged later by the engine
    fuel = np.where(engine_off, (aux_e / p.alternator_eff + aux_m) / p.eta_indicated, fuel)
    on = ~engine_off & ~fuel_cut
    return PowertrainResult(fuel, np.where(on, shaft, 0.0), on, np.zeros_like(v), clipped)


def _regen_w(p: Profile, pw, mass_kg):
    """Battery-side regenerative power (<= 0) and the braking power spilled to friction."""
    limit = p.regen_max_kw_per_t * mass_kg  # kW/t x kg = W
    at_motor = np.minimum(pw, 0.0) * p.eta_drivetrain * p.regen_fraction
    captured = np.maximum(at_motor, -limit)
    return captured * p.regen_eff, float((captured - at_motor).sum())


def _bev(p: Profile, pw, v, aux_e, temp_c) -> PowertrainResult:
    rated = p.rated_kw * 1000
    motor = np.maximum(pw, 0.0) / p.eta_drivetrain
    clipped = int((motor > rated).sum())
    motor = np.minimum(motor, rated)
    regen, spilled = _regen_w(p, pw, p.mass_kg)
    batt = motor / p.motor_eff + regen + aux_e
    eb = battery_efficiency(p, temp_c)
    cell = np.where(batt > 0, batt / eb, batt * eb)
    zeros = np.zeros_like(v)
    return PowertrainResult(zeros, zeros, np.zeros(len(v), bool), cell, clipped, regen_spilled_j=spilled)


def _phev_cd(p: Profile, pw, v, aux_e, temp_c) -> PowertrainResult:
    motor_max = p.motor_max_kw * 1000
    rated = p.rated_kw * 1000
    demand = np.maximum(pw, 0.0) / p.eta_drivetrain
    clipped = int((demand > rated).sum())
    demand = np.minimum(demand, rated)
    motor = np.minimum(demand, motor_max)
    engine = demand - motor                      # blended: the engine covers the excess
    on = engine > 0
    idle = p.idle_fuel_kw_per_l * p.displacement_l * 1000
    fuel = np.where(on, idle + engine / p.eta_indicated, 0.0)
    regen, spilled = _regen_w(p, pw, p.mass_kg)
    batt = motor / p.motor_eff + regen + aux_e
    eb = battery_efficiency(p, temp_c)
    cell = np.where(batt > 0, batt / eb, batt * eb)
    return PowertrainResult(fuel, engine, on, cell, clipped, regen_spilled_j=spilled)


def _hev(p: Profile, pw, v, aux_e, temp_c) -> PowertrainResult:
    """Rule-based charge-sustaining hybrid; returns SOC-neutral equivalent fuel."""
    n = len(v)
    rated = p.rated_kw * 1000
    eb = battery_efficiency(p, temp_c)
    idle = p.idle_fuel_kw_per_l * p.displacement_l * 1000
    buf = p.buffer_kwh * 3.6e6
    soc0 = soc = buf / 2
    charge_w = 0.25 * p.ev_max_kw * 1000  # engine-driven recharge when the buffer runs low
    regen, spilled = _regen_w(p, pw, p.mass_kg)
    fuel, shaft, cell = np.zeros(n), np.zeros(n), np.zeros(n)
    on = np.zeros(n, bool)
    clipped = 0
    for i in range(n):
        demand = max(pw[i], 0.0) / p.eta_drivetrain
        if demand > rated:
            clipped += 1
            demand = rated
        if pw[i] <= 0 or v[i] < STOPPED_MS:
            stored = -regen[i] * eb                 # cell-side gain offered by regeneration
            gain = min(stored, buf - soc)
            spilled += (stored - gain) / eb
            cell[i] = -gain + aux_e[i] / eb
            soc += gain - aux_e[i] / eb
            continue
        need = (demand / p.motor_eff + aux_e[i]) / eb
        if v[i] <= p.ev_max_ms and demand <= p.ev_max_kw * 1000 and soc >= need:
            cell[i] = need
            soc -= need
            continue
        extra = charge_w if soc < 0.3 * buf else 0.0
        on[i] = True
        shaft[i] = demand + extra
        fuel[i] = idle + shaft[i] / p.eta_indicated
        gained = extra * p.motor_eff * eb - aux_e[i] / eb
        cell[i] = -gained
        soc += gained
    # SOC-neutral correction: net depletion is repaid by the engine via the generator
    delta = soc - soc0
    correction = -delta / (p.eta_indicated * p.motor_eff * eb)
    return PowertrainResult(fuel, shaft, on, cell, clipped, fuel_soc_correction_j=correction,
                            regen_spilled_j=spilled)


def run_powertrain(p: Profile, p_wheel, v, aux_electric_w, aux_mechanical_w, temp_c: float) -> PowertrainResult:
    aux_e = np.broadcast_to(np.asarray(aux_electric_w, float), v.shape)
    aux_m = np.broadcast_to(np.asarray(aux_mechanical_w, float), v.shape)
    if p.kind == "ice":
        return _ice(p, p_wheel, v, aux_e, aux_m)
    if p.kind == "bev":
        return _bev(p, p_wheel, v, aux_e + aux_m, temp_c)
    if p.kind == "phev_cd":
        return _phev_cd(p, p_wheel, v, aux_e + aux_m, temp_c)
    if p.kind == "hev":
        return _hev(p, p_wheel, v, aux_e + aux_m, temp_c)
    raise ValueError(f"unknown powertrain kind {p.kind!r}")
