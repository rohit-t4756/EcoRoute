import numpy as np
import pytest

from energy_helpers import const_trace, stop_go_trace
from ecoroute_energy.constants import G
from ecoroute_energy.physics import Trace, Weather
from ecoroute_energy.profiles import load_profile
from ecoroute_energy.simulate import simulate


def climb(trace: Trace) -> float:
    iv = trace.intervals()
    return float((iv["v"] * np.sin(np.arctan(iv["grade"]))).sum())


@pytest.mark.parametrize("pid", ["car_medium_petrol", "car_medium_diesel", "car_medium_hev", "car_medium_bev",
                                 "city_bus_diesel", "two_wheeler_bev"])
def test_uphill_energy_at_least_potential_energy(pid, mild):
    p = load_profile(pid)
    tr = const_trace(12, 200, grade=0.06)
    r = simulate(p, tr, mild, hvac=False)
    potential_j = p.mass_kg * G * climb(tr)
    used_j = r.fuel_mj * 1e6 + r.battery_kwh * 3.6e6
    assert used_j >= potential_j


def test_fuel_rises_monotonically_with_grade(petrol, mild):
    fuel = [simulate(petrol, const_trace(15, 200, grade=g), mild).fuel_mj for g in (0, 0.02, 0.04, 0.06, 0.08)]
    assert np.all(np.diff(fuel) > 0)


def test_ice_fuel_per_km_is_u_shaped_in_speed(petrol, mild):
    speeds = [2, 4, 7, 10, 14, 18, 22, 27, 33, 40]
    runs = [simulate(petrol, const_trace(s, 300, ramp=False), mild) for s in speeds]
    per_km = [r.per_km(r.fuel_mj) for r in runs]
    k = int(np.argmin(per_km))
    assert 0 < k < len(speeds) - 1
    assert per_km[0] > per_km[k] and per_km[-1] > per_km[k]


def test_bev_regen_never_gives_a_net_gain(bev, mild):
    r = simulate(bev, stop_go_trace(), mild, hvac=False, grid_g_per_kwh=0)
    assert r.battery_kwh > 0
    # descend, then climb the same hill back: the round trip still costs energy
    down = const_trace(15, 200, grade=-0.08)
    up = const_trace(15, 200, grade=0.08)
    e_down = simulate(bev, down, mild, hvac=False, grid_g_per_kwh=0).battery_kwh
    e_up = simulate(bev, up, mild, hvac=False, grid_g_per_kwh=0).battery_kwh
    assert e_down < 0 < e_down + e_up


def test_hev_uses_less_fuel_than_ice_in_stop_go(mild):
    ice = simulate(load_profile("car_medium_petrol"), stop_go_trace(), mild)
    hev = simulate(load_profile("car_medium_hev"), stop_go_trace(), mild)
    assert hev.fuel_mj < ice.fuel_mj


def test_hev_soc_change_is_repaid_in_fuel(mild):
    from ecoroute_energy.powertrains import run_powertrain
    from ecoroute_energy.physics import road_load
    p = load_profile("car_medium_hev")
    tr = stop_go_trace(20)
    iv = tr.intervals()
    pt = run_powertrain(p, road_load(p, iv, mild)["p_wheel"], iv["v"], p.base_aux_w, 0.0, 21.0)
    net_cell_j = pt.cell_w.sum()           # > 0: net depletion
    assert abs(net_cell_j) < p.buffer_kwh * 3.6e6
    assert np.sign(pt.fuel_soc_correction_j) == np.sign(net_cell_j)


def test_start_stop_saves_idle_fuel(mild):
    base = load_profile("car_medium_petrol")
    ss = load_profile("car_medium_petrol", {"start_stop": True})
    assert simulate(ss, stop_go_trace(), mild).fuel_mj < simulate(base, stop_go_trace(), mild).fuel_mj


def test_power_clipping_is_reported(mild):
    p = load_profile("two_wheeler_petrol")
    r = simulate(p, Trace(np.array([0, 10, 20, 30, 30, 30.0])), mild)
    assert r.power_clipped_s > 0


def test_phev_cd_uses_engine_only_above_motor_power(mild):
    p = load_profile("car_medium_phev_cd")
    gentle = simulate(p, const_trace(12, 100), mild, grid_g_per_kwh=0)
    assert gentle.fuel_mj == 0 and gentle.grid_kwh > 0
    hard = simulate(p, const_trace(38, 100, grade=0.05), mild, grid_g_per_kwh=0)
    assert hard.fuel_mj > 0
