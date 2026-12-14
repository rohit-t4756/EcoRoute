import numpy as np
import pytest

from energy_helpers import const_trace
from ecoroute_energy.atmosphere import air_density, pressure_from_altitude
from ecoroute_energy.constants import G
from ecoroute_energy.physics import Trace, Weather, crr_factor, road_load


def test_flat_constant_speed_force_is_rolling_plus_aero(petrol, mild):
    v = 20.0
    tr = Trace(np.full(10, v))
    rl = road_load(petrol, tr.intervals(), mild)
    rho = air_density(21.0, pressure_from_altitude(0.0))
    roll = petrol.mass_kg * G * (petrol.crr0 + petrol.crr1_s_per_m * v)
    aero = 0.5 * rho * petrol.cda_m2 * v * v
    np.testing.assert_allclose(rl["force"], roll + aero, rtol=1e-12)
    np.testing.assert_allclose(rl["p_wheel"], (roll + aero) * v, rtol=1e-12)


def test_inertial_work_equals_kinetic_energy_change(petrol, mild):
    rng = np.random.default_rng(1)
    v = np.abs(np.cumsum(rng.normal(0, 0.8, 300)))
    rl = road_load(petrol, Trace(v).intervals(), mild)
    work = (rl["f_inertia"] * Trace(v).intervals()["v"]).sum()
    ke = 0.5 * petrol.mass_kg * (1 + petrol.rotating_mass_factor) * (v[-1] ** 2 - v[0] ** 2)
    assert work == pytest.approx(ke, rel=1e-9)


def test_air_density_falls_with_altitude_heat_and_humidity():
    assert air_density(15, pressure_from_altitude(0)) == pytest.approx(1.225, abs=0.002)  # ISA sea level
    assert air_density(15, pressure_from_altitude(2000)) < air_density(15, pressure_from_altitude(0))
    assert air_density(35, 101325) < air_density(0, 101325)
    assert air_density(30, 101325, 1.0) < air_density(30, 101325, 0.0)


def test_headwind_sign(petrol):
    tr = const_trace(20, ramp=False)
    base = road_load(petrol, tr.intervals(), Weather())["p_wheel"].sum()
    north = Trace(tr.speed_ms, bearing_deg=0.0)
    head = road_load(petrol, north.intervals(), Weather(wind_ms=8, wind_from_deg=0))["p_wheel"].sum()
    tail = road_load(petrol, north.intervals(), Weather(wind_ms=8, wind_from_deg=180))["p_wheel"].sum()
    cross = road_load(petrol, north.intervals(), Weather(wind_ms=8, wind_from_deg=90))["p_wheel"].sum()
    assert head > base > tail
    assert cross == pytest.approx(base, rel=1e-9)


def test_rolling_resistance_factors():
    dry = crr_factor("paved_smooth", Weather(temp_c=20))
    assert crr_factor("paved_smooth", Weather(temp_c=20, precip_mm_h=2)) > dry
    assert crr_factor("paved_smooth", Weather(temp_c=20, snowfall_cm_h=1)) > dry
    assert crr_factor("gravel", Weather(temp_c=20)) > dry
    assert crr_factor("paved_smooth", Weather(temp_c=-10)) > dry
    with pytest.raises(ValueError):
        crr_factor("lava", Weather())


def test_stationary_vehicle_needs_no_wheel_power(petrol):
    rl = road_load(petrol, Trace(np.zeros(20), grade=0.1).intervals(), Weather(wind_ms=10))
    assert np.all(rl["p_wheel"] == 0)


def test_bad_trace_rejected():
    with pytest.raises(ValueError):
        Trace(np.array([1.0, -1.0])).intervals()
