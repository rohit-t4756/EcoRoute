"""Phase 4 tests on SYNTHETIC data: a generated grid road network (not a real place),
synthetic GPS traces and synthetic VED-shaped rows."""
import math
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("ecoroute_graph")
from ecoroute_graph import build_snapshot, read_snapshot  # noqa: E402
from ecoroute_graph.dem import RasterDem  # noqa: E402

from ecoroute_energy.fuels import measured_e10  # noqa: E402
from ecoroute_energy.traces import holdout as H  # noqa: E402
from ecoroute_energy.traces.matching import GraphIndex, match  # noqa: E402
from ecoroute_energy.traces.traversals import traversals  # noqa: E402
from ecoroute_energy.traces.ved import Trip1Hz, resample_trip, trip_start_utc  # noqa: E402
from ecoroute_energy.traces.weather import WeatherTable  # noqa: E402

ANCHOR = (-40.0, 30.0)  # lon, lat: arbitrary synthetic location
K = math.radians(1) * 6_371_008.8
SPACING = 200.0
N = 4


def to_lonlat(x, y):
    return ANCHOR[0] + np.asarray(x) / (K * math.cos(math.radians(ANCHOR[1]))), ANCHOR[1] + np.asarray(y) / K


def node_id(i, j):
    return 1 + i * N + j


@pytest.fixture(scope="module")
def grid(tmp_path_factory):
    d = tmp_path_factory.mktemp("grid")
    lines = ['<?xml version="1.0"?>', '<osm version="0.6">']
    for i in range(N):
        for j in range(N):
            lon, lat = to_lonlat(i * SPACING, j * SPACING)
            lines.append(f'<node id="{node_id(i, j)}" version="1" lat="{lat:.9f}" lon="{lon:.9f}"/>')
    wid = 1
    for i in range(N):  # columns (north-south) and rows (east-west), two-way
        nds = "".join(f'<nd ref="{node_id(i, j)}"/>' for j in range(N))
        lines.append(f'<way id="{wid}" version="1">{nds}<tag k="highway" v="residential"/></way>'); wid += 1
    for j in range(N):
        nds = "".join(f'<nd ref="{node_id(i, j)}"/>' for i in range(N))
        lines.append(f'<way id="{wid}" version="1">{nds}<tag k="highway" v="residential"/></way>'); wid += 1
    lines.append("</osm>")
    osm = d / "grid.osm"
    osm.write_text("\n".join(lines))
    import rasterio
    from rasterio.transform import from_origin
    res = 1 / 3600
    west, north = ANCHOR[0] - 0.01, ANCHOR[1] + 0.02
    with rasterio.open(d / "dem.tif", "w", driver="GTiff", width=108, height=108, count=1, dtype="float32",
                       crs="EPSG:4326", transform=from_origin(west, north, res, res)) as ds:
        ds.write(np.full((108, 108), 50.0, dtype="float32"), 1)
    build_snapshot(osm, RasterDem([d / "dem.tif"]), d / "snap")
    meta, arrays = read_snapshot(d / "snap")
    return meta, arrays, GraphIndex(arrays)


def path_xy(corners, speed=10.0, stop_s=0):
    """1 Hz positions along straight legs between grid corners (i, j)."""
    pts = [np.array(c, float) * SPACING for c in corners]
    xs, ys = [pts[0][0]], [pts[0][1]]
    for a, b in zip(pts[:-1], pts[1:]):
        n = int(round(np.linalg.norm(b - a) / speed))
        for k in range(1, n + 1):
            p = a + (b - a) * k / n
            xs.append(p[0]); ys.append(p[1])
    xs += [xs[-1]] * stop_s
    ys += [ys[-1]] * stop_s
    return np.array(xs), np.array(ys)


def synthetic_trip(corners, noise_m=5.0, seed=0, fuel_kg_s=0.001):
    x, y = path_xy(corners)
    rng = np.random.default_rng(seed)
    n = len(x)
    speed = np.r_[np.hypot(np.diff(x), np.diff(y)), 0.0]
    lon, lat = to_lonlat(x + rng.normal(0, noise_m, n), y + rng.normal(0, noise_m, n))
    fix = np.zeros(n, bool)
    fix[::3] = True
    fix[-1] = True
    nan = np.full(n, np.nan)
    return Trip1Hz(1, 1, 0, 0.0, speed, lat, lon, np.full(n, fuel_kg_s), np.full(n, 2, np.int8), nan,
                   nan, nan, nan, fix)


def edges_of(arrays, corners):
    ids = arrays["node_osm_id"]
    out = []
    for (a, b) in zip(corners[:-1], corners[1:]):
        steps = max(abs(b[0] - a[0]), abs(b[1] - a[1]))
        for k in range(steps):
            p = (a[0] + (b[0] - a[0]) * k // steps, a[1] + (b[1] - a[1]) * k // steps)
            q = (a[0] + (b[0] - a[0]) * (k + 1) // steps, a[1] + (b[1] - a[1]) * (k + 1) // steps)
            u = int(np.flatnonzero(ids == node_id(*p))[0]); v = int(np.flatnonzero(ids == node_id(*q))[0])
            out.append(int(np.flatnonzero((arrays["edge_from"] == u) & (arrays["edge_to"] == v))[0]))
    return out


ROUTE = [(0, 0), (3, 0), (3, 2), (1, 2)]


def assert_route(got, expected):
    """expected appears contiguously; a trip that starts/ends on an intersection may pick up
    at most one partial edge beyond it at either end (dropped later as a partial traversal)."""
    n = len(expected)
    starts = [k for k in range(len(got) - n + 1) if got[k:k + n] == expected]
    assert starts, (got, expected)
    k = starts[0]
    assert k <= 1 and len(got) - (k + n) <= 1, (got, expected)


@pytest.mark.parametrize("seed", range(5))
def test_matcher_recovers_directed_route(grid, seed):
    _, arrays, index = grid
    trip = synthetic_trip(ROUTE, seed=seed)
    fixes = np.flatnonzero(trip.gps_fix)
    chains = match(index, trip.lon[fixes], trip.lat[fixes], fixes)
    assert len(chains) == 1
    assert_route(chains[0].route, edges_of(arrays, ROUTE))


def test_matcher_picks_the_reverse_direction(grid):
    _, arrays, index = grid
    back = ROUTE[::-1]
    trip = synthetic_trip(back, seed=3)
    fixes = np.flatnonzero(trip.gps_fix)
    chain = match(index, trip.lon[fixes], trip.lat[fixes], fixes)[0]
    assert_route(chain.route, edges_of(arrays, back))


def test_hmm_break_on_impossible_jump(grid):
    _, arrays, index = grid
    trip = synthetic_trip(ROUTE, seed=1)
    fixes = np.flatnonzero(trip.gps_fix)
    lon, lat = trip.lon[fixes].copy(), trip.lat[fixes].copy()
    half = len(fixes) // 2
    jl, ja = to_lonlat(0.0, 3 * SPACING)  # teleport far away for one stretch
    lon[half:half + 3], lat[half:half + 3] = jl, ja
    t = fixes.copy()
    t[half:] = t[half:]  # same times: the jump would need an impossible speed
    chains = match(index, lon, lat, t)
    assert len(chains) >= 2


def test_traversals_conserve_distance_time_and_energy(grid):
    meta, arrays, index = grid
    trip = synthetic_trip(ROUTE, seed=2, fuel_kg_s=0.0015)
    fixes = np.flatnonzero(trip.gps_fix)
    chain = match(index, trip.lon[fixes], trip.lat[fixes], fixes)[0]
    tv = traversals(chain, trip, arrays["edge_length_m"], meta["graph_version"])
    assert len(tv) >= 4
    # consecutive traversals are contiguous in time and route
    assert np.allclose(tv["t_entry_utc"].to_numpy()[1:], tv["t_exit_utc"].to_numpy()[:-1])
    span_t = tv["t_exit_utc"].iloc[-1] - tv["t_entry_utc"].iloc[0]
    assert tv["duration_s"].sum() == pytest.approx(span_t)
    assert tv["match_length_m"].to_numpy() == pytest.approx(index.length[tv["edge"].to_numpy()])
    nhv = measured_e10().nhv_mj_per_kg
    assert tv["fuel_mj"].sum() == pytest.approx(0.0015 * nhv * span_t, rel=1e-9)
    assert (tv["fuel_coverage"] > 0.999).all()
    np.testing.assert_allclose(tv["odo_ratio"], 1.0, atol=0.15)
    np.testing.assert_allclose(tv["match_length_m"], SPACING, rtol=0.02)
    np.testing.assert_allclose(tv["duration_s"], SPACING / 10.0, rtol=0.15)


def test_battery_sign_fuel_priority_and_gaps():
    tz = ZoneInfo("Europe/Berlin")  # arbitrary DST zone for the test
    n = 40
    t_ms = np.r_[np.arange(0, 20_000, 1000), np.arange(30_000, 50_000, 1000)]  # 10 s gap
    g = pd.DataFrame({
        "day_num": 1.25, "veh_id": 7, "trip": 3, "t_ms": t_ms,
        "lat": 30.0, "lon": -40.0, "speed_kmh": 36.0,
        "maf_g_s": 14.08, "rpm": 1500.0, "abs_load": 30.0, "oat_c": 10.0,
        "fuel_rate_l_h": np.r_[np.full(10, 3.6), np.full(n - 10, np.nan)],
        "ac_kw": np.nan, "ac_w": np.nan, "heater_w": np.nan,
        "batt_a": -10.0, "soc": 50.0, "batt_v": 300.0,
        "stft1": 0.0, "stft2": np.nan, "ltft1": 0.0, "ltft2": np.nan,
    })
    segs = resample_trip(g, pd.Series({"displacement_l": 2.0}), tz)
    assert len(segs) == 2  # split at the 10 s gap
    s0 = segs[0]
    assert np.allclose(s0.battery_j[np.isfinite(s0.battery_j)], 3000.0)  # -(300 V x -10 A) = +3 kW discharge
    e10 = measured_e10()
    assert s0.fuel_source[0] == 1 and s0.fuel_kg[0] == pytest.approx(3.6 / 3600 * e10.density_kg_per_l)
    assert s0.fuel_source[15] == 2 and s0.fuel_kg[15] == pytest.approx(14.08 / e10.afr / 1000)
    assert s0.speed_ms == pytest.approx(10.0)


def test_daynum_to_utc_follows_dst():
    tz = ZoneInfo("Europe/Berlin")
    winter = trip_start_utc(1.5, tz)          # 2017-11-01 12:00 local, UTC+1
    assert winter == pd.Timestamp("2017-11-01 11:00", tz="UTC").timestamp()
    summer = trip_start_utc(1 + 250.5, tz)    # 2018-07-09 12:00 local, UTC+2
    assert summer == pd.Timestamp("2018-07-09 10:00", tz="UTC").timestamp()


def test_holdout_manifest_and_leakage_guard():
    static = pd.DataFrame({"powertrain": ["ICE"] * 10 + ["HEV"] * 5 + ["EV"] * 1}, index=range(100, 116))
    bbox = (10.0, 20.0, 10.05, 20.05)
    months = [f"2020-{m:02d}" for m in range(1, 13)]
    m = H.create_manifest(static, bbox, months, seed=7)
    assert m == H.create_manifest(static, bbox, months, seed=7)
    held_pt = static.loc[m["vehicles"], "powertrain"].value_counts().to_dict()
    assert held_pt == {"ICE": 2, "HEV": 1, "EV": 1}
    assert len(m["months"]) == 2
    train_veh = next(v for v in static.index if v not in m["vehicles"])
    train_month = next(x for x in months if x not in m["months"])
    cell = next((i, j) for i in range(m["grid"]["nx"]) for j in range(m["grid"]["ny"]) if [i, j] not in m["cells"])
    g = m["grid"]
    lat = g["origin_sw"][0] + (cell[1] + 0.5) * g["cell_m"] / g["ky_m_per_deg"]
    lon = g["origin_sw"][1] + (cell[0] + 0.5) * g["cell_m"] / g["kx_m_per_deg"]
    ok = pd.DataFrame({"veh_id": [train_veh], "month": [train_month], "mid_lat": [lat], "mid_lon": [lon]})
    H.assert_no_leakage(m, ok)
    for col, val in (("veh_id", m["vehicles"][0]), ("month", m["months"][0])):
        bad = ok.copy(); bad[col] = val
        with pytest.raises(ValueError, match="leakage"):
            H.assert_no_leakage(m, bad)
    hc = m["cells"][0]
    bad = ok.copy()
    bad["mid_lat"] = g["origin_sw"][0] + (hc[1] + 0.5) * g["cell_m"] / g["ky_m_per_deg"]
    bad["mid_lon"] = g["origin_sw"][1] + (hc[0] + 0.5) * g["cell_m"] / g["kx_m_per_deg"]
    with pytest.raises(ValueError, match="space"):
        H.assert_no_leakage(m, bad)


def test_weather_lookup_nearest_point_and_hour():
    def frame(lat, lon, temp):
        hours = np.arange(0, 48) * 3600
        d = {c: np.zeros(48) for c in ("temperature_2m", "relative_humidity_2m", "precipitation", "snowfall",
                                       "surface_pressure", "wind_speed_10m", "wind_direction_10m", "shortwave_radiation")}
        d["temperature_2m"] = temp + np.arange(48)
        df = pd.DataFrame(d)
        df["hour_utc"], df["lat"], df["lon"] = hours, lat, lon
        return df
    w = WeatherTable([frame(10.0, 20.0, 0.0), frame(10.1, 20.0, 100.0)])
    out = w.lookup([10.02, 10.09], [20.0, 20.0], [3 * 3600 + 1800, 5 * 3600])
    assert out["temperature_2m"].tolist() == [3.0, 105.0]


def test_fetch_point_parses_hours_to_unix_seconds(tmp_path):
    from ecoroute_energy.traces.weather import VARIABLES, fetch_point
    import json
    hourly = {"time": ["2018-07-04T18:00", "2018-07-04T19:00"]} | {k: [1.0, 2.0] for k in VARIABLES}
    (tmp_path / "openmeteo_10.0000_20.0000_2018-07-04_2018-07-04.json").write_text(json.dumps({"hourly": hourly}))
    df = fetch_point(10.0, 20.0, "2018-07-04", "2018-07-04", tmp_path)
    assert df["hour_utc"].tolist() == [1530727200, 1530730800]


def test_odometer_distance_resolves_sparse_fix_ambiguity(grid):
    """Two fixes 200 m apart, mid-edge on parallel rows, 60 s apart. Every reading of them
    needs a 400 m route except eastbound-then-eastbound (around the block and back: 600 m).
    The vehicle's speed integrates to 600 m; only the odometer-informed matcher picks it."""
    from ecoroute_energy.traces.matching import odometer
    _, arrays, index = grid
    lon, lat = to_lonlat(np.array([100.0, 100.0]), np.array([0.0, 200.0]))
    t = np.array([0, 60])
    ids = arrays["node_osm_id"]

    def edge(p, q):
        u = int(np.flatnonzero(ids == node_id(*p))[0]); v = int(np.flatnonzero(ids == node_id(*q))[0])
        return int(np.flatnonzero((arrays["edge_from"] == u) & (arrays["edge_to"] == v))[0])

    plain = match(index, lon, lat, t)[0]
    assert plain.fix_s[-1] - plain.fix_s[0] == pytest.approx(400, abs=2)
    with_odo = match(index, lon, lat, t, odometer(np.full(61, 10.0)))[0]
    assert with_odo.fix_s[-1] - with_odo.fix_s[0] == pytest.approx(600, abs=2)
    assert with_odo.route[0] == edge((0, 0), (1, 0)) and with_odo.route[-1] == edge((0, 1), (1, 1))


def test_one_stale_fix_does_not_create_a_speed_spike():
    """SYNTHETIC: 10 m/s for 100 s, fixes every 5 s along a straight route; one fix lags 60 m."""
    from ecoroute_energy.traces.matching import MatchedChain
    from ecoroute_energy.traces.traversals import route_position
    fix_t = np.arange(0, 101, 5)
    fix_s = 10.0 * fix_t
    fix_s[10] -= 60.0
    chain = MatchedChain(fix_t, [0], [0.0], fix_s, [2000.0], 0.0, None)
    t, s = route_position(chain, np.full(101, 10.0))
    v = np.diff(s)
    assert v.max() < 10.5 and v.min() >= 0
    assert s[0] == 0.0 and s[-1] == 1000.0


def test_edges_over_route_odometer_mismatch_are_dropped(grid):
    """SYNTHETIC: the matched route between two fixes is 200 m longer than the vehicle drove."""
    from ecoroute_energy.traces.traversals import mismatched_spans
    meta, arrays, index = grid
    trip = synthetic_trip(ROUTE, seed=2)
    fixes = np.flatnonzero(trip.gps_fix)
    chain = match(index, trip.lon[fixes], trip.lat[fixes], fixes)[0]
    assert mismatched_spans(chain, trip.speed_ms) == []
    n_ok = len(traversals(chain, trip, arrays["edge_length_m"], meta["graph_version"]))
    k = len(chain.fix_s) // 2
    chain.fix_s[k + 1:] = chain.fix_s[k + 1:] + 200.0  # pretend a detour between fix k and k+1
    chain.route_start[:] = [x + (200.0 if x >= chain.fix_s[k] + 1 else 0.0) for x in chain.route_start]
    spans = mismatched_spans(chain, trip.speed_ms)
    assert len(spans) == 1
    tv = traversals(chain, trip, arrays["edge_length_m"], meta["graph_version"])
    assert 0 < len(tv) < n_ok
