import math

import pytest

from ecoroute_graph import tags as T


@pytest.mark.parametrize("value,expected", [
    ("50", (50.0, 0)), ("30 mph", (30 * 1.609344, 0)), ("80 km/h", (80.0, 0)), ("60;50", (60.0, 0)),
    ("none", (None, 2)), ("XX:urban", (None, 1)), ("walk", (None, 1)), (None, (None, 1)), ("0", (None, 1)),
])
def test_parse_maxspeed(value, expected):
    got = T.parse_maxspeed(value)
    assert got[1] == expected[1]
    assert (got[0] is None) == (expected[0] is None)
    if got[0] is not None:
        assert math.isclose(got[0], expected[0])


def test_oneway_rules():
    assert T.oneway({"oneway": "yes"}, "primary") == 1
    assert T.oneway({"oneway": "-1"}, "primary") == -1
    assert T.oneway({}, "motorway") == 1
    assert T.oneway({"junction": "roundabout"}, "tertiary") == 1
    assert T.oneway({"oneway": "no"}, "motorway") == 0
    assert T.oneway({}, "residential") == 0


def test_road_class_filters_non_drivable_and_closed():
    assert T.road_class({"highway": "primary"}) == "primary"
    assert T.road_class({"highway": "footway"}) is None
    assert T.road_class({"highway": "service", "access": "private"}) is None
    assert T.road_class({"highway": "residential", "motor_vehicle": "no"}) is None
    assert T.road_class({"highway": "primary", "oneway": "reversible"}) is None
    assert T.road_class({"highway": "service", "access": "destination"}) == "service"


def test_surface_and_controls():
    assert T.SURFACE_CLASSES[T.surface_code("asphalt")] == "paved_smooth"
    assert T.SURFACE_CLASSES[T.surface_code("sett")] == "paved_rough"
    assert T.SURFACE_CLASSES[T.surface_code("dirt")] == "dirt"
    assert T.SURFACE_CLASSES[T.surface_code("unknownstuff")] == "unknown"
    assert T.NODE_CONTROLS[T.node_control({"highway": "crossing", "crossing": "traffic_signals"})] == "traffic_signals"
    assert T.NODE_CONTROLS[T.node_control({"highway": "stop"})] == "stop"


def test_maxspeed_defaults_override(tmp_path):
    p = tmp_path / "d.json"
    p.write_text('{"residential": 25}')
    assert T.load_maxspeed_defaults(p)["residential"] == 25
    p.write_text('{"spaceway": 25}')
    with pytest.raises(ValueError):
        T.load_maxspeed_defaults(p)
