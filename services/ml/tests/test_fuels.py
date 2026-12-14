import pytest

from energy_helpers import const_trace
from ecoroute_energy.constants import GAL_L, M_C, M_CO2, M_H
from ecoroute_energy.fuels import get_fuel
from ecoroute_energy.physics import Weather
from ecoroute_energy.profiles import load_profile
from ecoroute_energy.simulate import simulate


@pytest.mark.parametrize("name,g_per_gal", [("gasoline", 8887), ("diesel", 10180)])
def test_co2_per_litre_reproduces_epa_per_gallon(name, g_per_gal):
    f = get_fuel(name)
    per_litre = f.co2_g(f.lhv_mj_per_unit)  # CO2 of one litre's energy
    assert per_litre == pytest.approx(g_per_gal / GAL_L, rel=1e-9)
    lo, hi = f.co2_g_per_mj_range
    assert lo <= f.co2_g_per_mj <= hi


def test_methane_chemistry():
    f = get_fuel("cng")
    assert f.co2_g_per_mj * f.lhv_mj_per_unit == pytest.approx(1000 * M_CO2 / (M_C + 4 * M_H))
    assert f.unit == "kg"


def test_lpg_co2_is_unavailable_not_guessed():
    assert get_fuel("lpg").co2_g_per_mj is None
    r = simulate(load_profile("car_medium_lpg"), const_trace(15), Weather())
    assert r.co2_g is None and "no sourced CO2" in r.co2_note and r.fuel_units > 0


def test_electric_co2_needs_a_grid_factor():
    p = load_profile("car_medium_bev")
    r = simulate(p, const_trace(15), Weather())
    assert r.co2_g is None and "grid factor" in r.co2_note
    r = simulate(p, const_trace(15), Weather(), grid_g_per_kwh=500)
    assert r.co2_g == pytest.approx(r.grid_kwh * 500)
    assert r.grid_kwh == pytest.approx(r.battery_kwh / p.charger_eff)


def test_unknown_fuel():
    with pytest.raises(KeyError):
        get_fuel("kerosene")
