import numpy as np
import pytest

from energy_helpers import const_trace, stop_go_trace
from ecoroute_energy.physics import Weather
from ecoroute_energy.profiles import load_profile
from ecoroute_energy.simulate import cold_start_table, simulate
from ecoroute_energy.thermal import battery_efficiency, cabin_heat_demand_w, hvac_power


@pytest.mark.parametrize("pid", ["car_medium_petrol", "car_medium_diesel", "car_medium_hev"])
def test_cold_start_excess_falls_as_temperature_rises(pid):
    rows = cold_start_table(load_profile(pid), stop_go_trace(8), [-20, -5, 10, 25])
    excess = [r["excess_mj"] for r in rows]
    assert all(e > 0 for e in excess)
    assert np.all(np.diff(excess) < 0)


def test_bev_has_no_cold_start_fuel(bev):
    assert simulate(bev, stop_go_trace(), Weather(temp_c=-10), cold_start=True, grid_g_per_kwh=0).cold_start_mj == 0


def test_cabin_demand_sign_and_solar(petrol):
    assert cabin_heat_demand_w(petrol, -10, 0) > 0
    assert cabin_heat_demand_w(petrol, 35, 0) < 0
    assert cabin_heat_demand_w(petrol, 21, 800) < cabin_heat_demand_w(petrol, 21, 0)


def test_hvac_heating_paths():
    bev = load_profile("car_medium_bev")
    hp = load_profile("car_medium_bev", {"heat_pump": True})
    resistive = hvac_power(bev, -5, 0, waste_heat=False)["electric_w"]
    pump = hvac_power(hp, -5, 0, waste_heat=False)["electric_w"]
    assert resistive > pump > 0
    ice = load_profile("car_medium_petrol")
    warm = hvac_power(ice, -5, 0, waste_heat=True)
    assert warm["mechanical_w"] == 0 and warm["electric_w"] < resistive
    hot = hvac_power(ice, 35, 600, waste_heat=True)
    assert hot["mechanical_w"] > 0
    assert hvac_power(load_profile("two_wheeler_petrol"), -5, 0, waste_heat=False)["electric_w"] == 0


def test_cold_weather_costs_bev_more(bev):
    tr = const_trace(14, 600)
    mild = simulate(bev, tr, Weather(temp_c=21), grid_g_per_kwh=0).battery_kwh
    cold = simulate(bev, tr, Weather(temp_c=-10), grid_g_per_kwh=0).battery_kwh
    assert cold > mild
    assert battery_efficiency(bev, -10) < battery_efficiency(bev, 25)
