"""Air properties from weather or altitude."""
from __future__ import annotations

import numpy as np

from .constants import ISA_BARO_EXPONENT, ISA_LAPSE, ISA_P0, ISA_T0, KELVIN, R_DRY_AIR, R_WATER_VAPOUR


def pressure_from_altitude(alt_m):
    """ISA troposphere pressure (Pa); a fallback when weather gives no surface pressure."""
    return ISA_P0 * (1.0 - ISA_LAPSE * np.asarray(alt_m, float) / ISA_T0) ** ISA_BARO_EXPONENT


def saturation_vapour_pressure(temp_c):
    """Pa, Magnus form with Alduchov & Eskridge (1996) coefficients, over water."""
    t = np.asarray(temp_c, float)
    return 610.94 * np.exp(17.625 * t / (t + 243.04))


def air_density(temp_c, pressure_pa, rel_humidity=0.0):
    """kg/m^3 for moist air: dry and vapour partial pressures (equivalent to rho = p / (R_d T_v))."""
    t = np.asarray(temp_c, float) + KELVIN
    pv = np.clip(rel_humidity, 0.0, 1.0) * saturation_vapour_pressure(temp_c)
    return (np.asarray(pressure_pa, float) - pv) / (R_DRY_AIR * t) + pv / (R_WATER_VAPOUR * t)
