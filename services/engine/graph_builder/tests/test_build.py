import math

import numpy as np
import pytest
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components

import fixture_net as F
from ecoroute_graph import tags as T
from ecoroute_graph.build import TURN_CLASSES


def edge(arrays, from_osm, to_osm, way=None):
    ids = arrays["node_osm_id"]
    a, b = np.flatnonzero(ids == from_osm), np.flatnonzero(ids == to_osm)
    assert len(a) == 1 and len(b) == 1, (from_osm, to_osm)
    hits = np.flatnonzero((arrays["edge_from"] == a[0]) & (arrays["edge_to"] == b[0]))
    if way is not None:
        hits = hits[arrays["edge_way_id"][hits] == way]
    assert len(hits) == 1, (from_osm, to_osm, hits)
    return int(hits[0])


def test_largest_scc_only_and_strongly_connected(built):
    a, meta = built
    ids = set(a["node_osm_id"].tolist())
    assert {10, 11, 9, 20, 21}.isdisjoint(ids)        # island, one-way sink, footway, private
    assert {1, 2, 3, 4, 5, 6, F.F_NODE} <= ids
    n = len(a["node_osm_id"])
    adj = csr_matrix((np.ones(len(a["edge_from"])), (a["edge_from"], a["edge_to"])), shape=(n, n))
    assert connected_components(adj, directed=True, connection="strong")[0] == 1
    assert meta["stats"]["nodes_dropped_outside_largest_scc"] == 3  # 9, 10, 11


def test_split_at_junctions_and_control_nodes(built):
    a, _ = built
    # W2 is split at the mid-way crossing (node 6); W5 arc only at its ends
    edge(a, 2, 6); edge(a, 6, 4); edge(a, 4, F.F_NODE)
    ids = a["node_osm_id"]
    assert not set(F.ARC[:-1]) & set(ids.tolist())
    ctl = dict(zip(ids.tolist(), a["node_control"].tolist()))
    assert T.NODE_CONTROLS[ctl[2]] == "traffic_signals"
    assert T.NODE_CONTROLS[ctl[6]] == "crossing"


def test_lengths_and_elevation(built):
    a, meta = built
    assert meta["elevation_coverage"] == 1.0
    e = edge(a, 1, 2)
    assert a["edge_length_m"][e] == pytest.approx(200, rel=1e-3)
    z = dict(zip(a["node_osm_id"].tolist(), a["node_elevation_m"].tolist()))
    assert z[1] == pytest.approx(F.Z0, abs=0.05)
    assert z[4] == pytest.approx(F.Z0 + 10, abs=0.05)


def test_grade_climb_and_reverse_mirror(built):
    a, _ = built
    up_e, down_e = edge(a, 6, 4), edge(a, 4, 6)
    assert a["edge_mean_grade"][up_e] == pytest.approx(F.SLOPE, abs=1e-3)
    assert a["edge_mean_grade"][down_e] == pytest.approx(-F.SLOPE, abs=1e-3)
    assert a["edge_climb_up_m"][up_e] == pytest.approx(5.0, abs=0.05)
    assert a["edge_climb_down_m"][up_e] == pytest.approx(0.0, abs=0.01)
    assert a["edge_climb_down_m"][down_e] == pytest.approx(5.0, abs=0.05)
    assert a["edge_grade_var"][up_e] == pytest.approx(0.0, abs=1e-6)
    assert a["edge_reverse"][up_e] == down_e and a["edge_reverse"][down_e] == up_e
    flat = edge(a, 1, 2)
    assert a["edge_mean_grade"][flat] == pytest.approx(0.0, abs=1e-4)


def test_curve_radius_and_bearings(built):
    a, _ = built
    arc = edge(a, 4, F.F_NODE)
    assert a["edge_min_radius_m"][arc] == pytest.approx(100.0, rel=0.03)
    assert a["edge_length_m"][arc] == pytest.approx(math.pi * 50, rel=0.01)  # quarter circle
    straight = edge(a, 1, 2)
    assert math.isinf(a["edge_min_radius_m"][straight])
    assert a["edge_bearing_start_deg"][straight] == pytest.approx(90.0, abs=0.1)
    # the arc leaves D heading west (270) and arrives at F heading north (0/360)
    assert a["edge_bearing_start_deg"][arc] == pytest.approx(270.0, abs=12)
    end = a["edge_bearing_end_deg"][arc]
    assert min(end, 360 - end) < 12


def test_attributes_maxspeed_lanes_surface_oneway(built):
    a, meta = built
    hw = meta["enums"]["edge_highway"]
    e = edge(a, 1, 2)
    assert hw[a["edge_highway"][e]] == "primary"
    assert a["edge_maxspeed_kmh"][e] == 50 and a["edge_maxspeed_source"][e] == 0
    assert a["edge_lanes"][e] == 2  # lanes=4 on a two-way road
    assert T.SURFACE_CLASSES[a["edge_surface"][e]] == "paved_smooth"
    ce = edge(a, 3, 5)
    assert a["edge_maxspeed_kmh"][ce] == pytest.approx(48.28, abs=0.01)
    assert a["edge_oneway"][ce] == 1 and a["edge_reverse"][ce] == -1
    with pytest.raises(AssertionError):
        edge(a, 5, 3)
    cc = edge(a, 5, 4)  # country-coded maxspeed -> global residential default
    assert a["edge_maxspeed_kmh"][cc] == T.DEFAULT_MAXSPEED_KMH["residential"]
    assert meta["enums"]["edge_maxspeed_source"][a["edge_maxspeed_source"][cc]] == "default"
    assert np.isnan(a["edge_lanes"][cc])
    assert T.SURFACE_CLASSES[a["edge_surface"][edge(a, 4, F.F_NODE)]] == "gravel"


def test_geometry_in_travel_direction(built):
    a, _ = built
    off = a["edge_geom_offset"]
    assert off[0] == 0 and off[-1] == len(a["geom_lon"]) and np.all(np.diff(off) >= 2)
    for e in (edge(a, 4, F.F_NODE), edge(a, F.F_NODE, 4)):
        lon = a["geom_lon"][off[e]:off[e + 1]]
        lat = a["geom_lat"][off[e]:off[e + 1]]
        f, t = a["edge_from"][e], a["edge_to"][e]
        assert (lon[0], lat[0]) == (a["node_lon"][f], a["node_lat"][f])
        assert (lon[-1], lat[-1]) == (a["node_lon"][t], a["node_lat"][t])


def test_turn_table_and_restriction(built):
    a, meta = built
    cls = meta["enums"]["turn_class"]
    assert cls == list(TURN_CLASSES)
    pairs = {(int(i), int(o)): k for k, (i, o) in enumerate(zip(a["turn_in_edge"], a["turn_out_edge"]))}
    left = pairs[(edge(a, 1, 2), edge(a, 2, 6))]
    assert cls[a["turn_class"][left]] == "left" and a["turn_allowed"][left] == 0
    assert a["turn_angle_deg"][left] == pytest.approx(-90, abs=1)
    straight = pairs[(edge(a, 1, 2), edge(a, 2, 3))]
    assert cls[a["turn_class"][straight]] == "straight" and a["turn_allowed"][straight] == 1
    right = pairs[(edge(a, 3, 2), edge(a, 2, 6))]  # arriving westbound, turning north
    assert cls[a["turn_class"][right]] == "right" and a["turn_allowed"][right] == 1
    uturn = pairs[(edge(a, 1, 2), edge(a, 2, 1))]
    assert cls[a["turn_class"][uturn]] == "u_turn"
    assert meta["stats"]["restrictions_applied"] == 1
    # every turn joins consecutive edges
    assert np.all(a["edge_to"][a["turn_in_edge"]] == a["edge_from"][a["turn_out_edge"]])


def test_only_restriction(tmp_path):
    from ecoroute_graph import build_graph
    from ecoroute_graph.dem import RasterDem
    saved = dict(F.RESTRICTIONS)
    F.RESTRICTIONS.clear()
    F.RESTRICTIONS[501] = ("only_straight_on", 1, 2, 12)
    F.RESTRICTIONS[502] = ("no_right_turn", 12, 3, 3)  # from W12 via C: C is W12's end, so valid
    F.RESTRICTIONS[503] = ("no_left_turn", 5, 4, 2)   # W5 starts at D=4, W2 ends at D: valid
    F.RESTRICTIONS[504] = ("no_u_turn", 2, 6, 2)      # via 6 is mid-W2: ambiguous, skipped
    try:
        a, meta = build_graph(F.write_osm(tmp_path / "o.osm"), RasterDem([F.write_dem(tmp_path / "d.tif")]))
    finally:
        F.RESTRICTIONS.clear(); F.RESTRICTIONS.update(saved)
    pairs = {(int(i), int(o)): k for k, (i, o) in enumerate(zip(a["turn_in_edge"], a["turn_out_edge"]))}
    ab = edge(a, 1, 2)
    assert a["turn_allowed"][pairs[(ab, edge(a, 2, 3))]] == 1
    assert a["turn_allowed"][pairs[(ab, edge(a, 2, 6))]] == 0
    assert a["turn_allowed"][pairs[(ab, edge(a, 2, 1))]] == 0
    # the other approach to B (from C, on W12) is not covered by a restriction from W1
    assert a["turn_allowed"][pairs[(edge(a, 3, 2), edge(a, 2, 6))]] == 1
    assert meta["stats"]["restrictions_applied"] == 3
    assert meta["stats"]["restrictions_skipped_way_not_ending_at_via"] == 1


def test_missing_elevation_is_an_error_unless_allowed(fixture_files, tmp_path):
    from ecoroute_graph import build_graph
    from ecoroute_graph.dem import RasterDem

    class Empty(RasterDem):
        def sample(self, lon, lat):
            return np.full(np.shape(lon), np.nan)

    osm, dem = fixture_files
    with pytest.raises(ValueError, match="DEM covers"):
        build_graph(osm, Empty([dem]))
    a, meta = build_graph(osm, Empty([dem]), require_full_elevation=False)
    assert meta["elevation_coverage"] == 0.0 and np.isnan(a["edge_mean_grade"]).all()


def test_step_bounds(fixture_files):
    from ecoroute_graph import build_graph
    from ecoroute_graph.dem import RasterDem
    osm, dem = fixture_files
    with pytest.raises(ValueError):
        build_graph(osm, RasterDem([dem]), step_m=5)
