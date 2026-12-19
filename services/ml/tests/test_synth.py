import numpy as np
import pytest

from ecoroute_energy.profiles import load_profile
from ecoroute_energy.synth import Segment, curve_speed_cap, synthesize


@pytest.fixture
def p():
    return load_profile("car_medium_petrol")


def dist(v):
    return float(((v[:-1] + v[1:]) / 2).sum())


def test_distance_and_limits(p):
    segs = [Segment(300, 13.9, stop_after=True, idle_s=20), Segment(500, 16.7, min_radius_m=40), Segment(200, 8.3)]
    v, seg = synthesize(p, segs)
    assert dist(v) == pytest.approx(1000, rel=0.01)
    assert v[0] == 0 and v[-1] == 0 and len(v) == len(seg)
    assert v.max() <= 13.9 + 1e-9
    assert np.diff(v).max() <= p.accel_ms2 + 1e-9
    assert v[seg == 1].max() <= curve_speed_cap(40) + 1e-9
    assert v[seg == 2].max() <= 8.3 + 1e-9
    stopped = np.flatnonzero(v == 0)
    assert len(stopped) >= 20 + 2  # idle seconds plus start and end


@pytest.mark.parametrize("length", [5, 40, 2500])
def test_short_and_long_segments(p, length):
    v, _ = synthesize(p, [Segment(length, 20.0)])
    assert dist(v) == pytest.approx(length, abs=max(1.0, 0.01 * length))


def test_rejects_bad_input(p):
    with pytest.raises(ValueError):
        synthesize(p, [])
    with pytest.raises(ValueError):
        synthesize(p, [Segment(100, 0.0)])
