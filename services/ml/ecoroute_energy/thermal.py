"""Thermal sub-models: cabin HVAC load, engine coolant warm-up (cold start), battery temperature.

All parameters come from data/environment.yaml and the profile; they are
ASSUMPTIONS until calibrated. The cabin is modelled at steady state (no cabin
warm-up transient).
"""
from __future__ import annotations

import numpy as np

from .constants import CP_AIR
from .profiles import Profile, environment


def cabin_heat_demand_w(p: Profile, temp_c: float, solar_w_m2: float) -> float:
    """Heat the cabin needs (W): > 0 heating, < 0 cooling (steady state)."""
    h = environment()["hvac"]
    dt = h["set_point_c"] - temp_c
    conduction = p.cabin_ua_w_per_k * dt
    ventilation = p.ventilation_kg_per_s * CP_AIR * dt
    solar = p.cabin_solar_area_m2 * h["solar_transmittance"] * solar_w_m2
    return conduction + ventilation - solar


def hvac_power(p: Profile, temp_c: float, solar_w_m2: float, *, waste_heat: bool) -> dict:
    """Power drawn for climate control: {'electric_w', 'mechanical_w'}.

    waste_heat: the vehicle heats its cabin with engine waste heat (warm ICE/HEV).
    """
    if p.cabin_ua_w_per_k == 0:
        return {"electric_w": 0.0, "mechanical_w": 0.0}
    h = environment()["hvac"]
    q = cabin_heat_demand_w(p, temp_c, solar_w_m2)
    elec, mech = h["blower_w"], 0.0
    if q < -h["deadband_w"]:  # cooling
        cop = max(h["ac_cop_min"], h["ac_cop_at_25c"] + h["ac_cop_slope_per_k"] * (temp_c - 25.0))
        if p.kind == "ice":
            mech += -q / cop      # belt-driven compressor
        else:
            elec += -q / cop      # electric compressor
    elif q > h["deadband_w"]:  # heating
        if waste_heat:
            pass
        elif p.params.get("heat_pump"):
            cop = max(h["heat_pump_cop_min"], h["heat_pump_cop_at_0c"] + h["heat_pump_cop_slope_per_k"] * temp_c)
            elec += q / cop
        else:
            elec += q            # resistive heater
    return {"electric_w": elec, "mechanical_w": mech}


def battery_efficiency(p: Profile, temp_c: float) -> float:
    """One-way battery efficiency; falls linearly below 25 degC (cells assumed at ambient).
    Scalar in, float out; array in, array out."""
    eff = np.maximum(0.7, p.batt_eff_25c - p.batt_loss_cold_per_k * np.maximum(0.0, 25.0 - np.asarray(temp_c, float)))
    return float(eff) if eff.ndim == 0 else eff


def coolant_warmup(p: Profile, fuel_w: np.ndarray, shaft_w: np.ndarray, temp_c: float, engine_on: np.ndarray):
    """Cold-start fuel multiplier per interval, starting from coolant at ambient temperature.

    Returns (multiplier, coolant_c). Multiplier = 1 + k (T_warm - T_c) / (T_warm - T_ref),
    clipped at >= 1; the coolant warms with a share of fuel-power losses, loses heat to
    ambient, and is held at T_warm by the thermostat.
    """
    th = environment()["thermal"]
    cap = th["engine_heat_capacity_j_per_k_per_l"] * p.displacement_l
    ua = th["engine_ua_w_per_k_per_l"] * p.displacement_l
    t_warm, k = p.warm_coolant_c, p.cold_fuel_factor
    span = t_warm - th["cold_ref_c"]
    t = float(temp_c)
    mult = np.ones(len(fuel_w))
    coolant = np.empty(len(fuel_w))
    for i in range(len(fuel_w)):
        m = 1.0 + k * max(0.0, (t_warm - t) / span)
        mult[i] = m if engine_on[i] else 1.0
        heat = th["coolant_heat_fraction"] * max(0.0, fuel_w[i] * mult[i] - shaft_w[i]) if engine_on[i] else 0.0
        t = min(t_warm, t + (heat - ua * (t - temp_c)) / cap)
        coolant[i] = t
    return mult, coolant
