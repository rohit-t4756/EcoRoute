import math

import numpy as np
import pytest

from ecoroute_graph.geo import Segment, from_local, grade_features

LON0, LAT0 = -70.0, -33.0  # arbitrary anchor


def seg_from_xy(x, y, step=15.0):
    lon, lat = from_local(np.asarray(x, float), np.asarray(y, float), LON0, LAT0)
    return Segment(lon, lat, step)


def test_straight_segment_length_bearing_and_no_curvature():
    s = seg_from_xy([0, 300], [0, 400])
    assert s.length == pytest.approx(500, rel=1e-3)
    b0, b1 = s.bearings()
    assert b0 == pytest.approx(math.degrees(math.atan2(300, 400)), abs=0.05)
    assert b1 == pytest.approx(b0, abs=0.05)
    assert s.curvature() == (math.inf, 0.0)
    assert np.all(np.diff(s.s) <= 15.0 + 1e-9)


@pytest.mark.parametrize("radius", [30.0, 100.0, 400.0])
def test_arc_radius_is_recovered(radius):
    t = np.radians(np.linspace(0, 90, 91))
    s = seg_from_xy(radius * np.cos(t), radius * np.sin(t))
    r, change = s.curvature()
    assert r == pytest.approx(radius, rel=0.02)
    assert change > 0


def test_zero_length_rejected():
    with pytest.raises(ValueError):
        seg_from_xy([0, 0], [0, 0])


def test_grade_features_linear_and_bumpy():
    s = np.linspace(0, 200, 11)
    up, down, mean, var = grade_features(s, 100 + 0.05 * s)
    assert (up, down) == pytest.approx((10.0, 0.0))
    assert mean == pytest.approx(0.05) and var == pytest.approx(0.0, abs=1e-12)
    z = np.array([0, 5, 0, 5, 0, 5, 0], float)
    up, down, mean, var = grade_features(np.linspace(0, 60, 7), z)
    assert mean == 0.0 and up == pytest.approx(down) and up > 0 and var > 0
    assert all(math.isnan(v) for v in grade_features(s, np.full(11, np.nan)))


def test_short_bent_segment_has_finite_radius():
    s = seg_from_xy([0, 6, 6], [0, 0, 6])  # 12 m with a right-angle vertex, shorter than one step
    r, _ = s.curvature()
    assert math.isfinite(r) and r < 10


def test_curvature_ignores_tiny_vertex_jitter_on_straight_roads():
    x = np.linspace(0, 300, 61)
    y = np.where(np.arange(61) % 2, 0.01, 0.0)  # 1 cm zig-zag on 5 m vertex spacing
    r, _ = seg_from_xy(x, y).curvature()
    assert r > 1000
