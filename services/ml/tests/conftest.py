import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from ecoroute_energy.physics import Weather  # noqa: E402
from ecoroute_energy.profiles import load_profile  # noqa: E402


@pytest.fixture
def petrol():
    return load_profile("car_medium_petrol")


@pytest.fixture
def bev():
    return load_profile("car_medium_bev")


@pytest.fixture
def mild():
    return Weather(temp_c=21.0)
