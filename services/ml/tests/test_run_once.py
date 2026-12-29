"""Phase 7 tests: one run-once cycle on the SYNTHETIC fixture graph (graph builder tests) with
stubbed weather and test-double models; snapshot contents and checksums; the weather fallback;
Open-Meteo batching and parsing with a fake HTTP opener; the cold-start table; the CLI with tiny
models trained here. No download except the test marked `network`."""
import hashlib
import io
import json
import sys
import urllib.parse
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

GRAPH_TESTS = Path(__file__).resolve().parents[3] / "services" / "engine" / "graph_builder" / "tests"
sys.path.insert(0, str(GRAPH_TESTS))
import fixture_net  # noqa: E402

from ecoroute_energy.daemon import run as R, snapshot as S, weather as W  # noqa: E402
from ecoroute_energy.energy import coldstart as C  # noqa: E402
from ecoroute_energy.energy.vehicles import CARRIERS  # noqa: E402
from ecoroute_energy.profiles import load_profile, profile_ids  # noqa: E402
from ecoroute_energy.thermal import battery_efficiency  # noqa: E402
from ecoroute_energy.traffic.model import TrafficProvider, _finish  # noqa: E402
from ecoroute_energy.traffic.descriptors import TARGETS  # noqa: E402

T_AT = 1_765_000_000.0 + 1234.0         # an arbitrary instant, not on the hour
STUB_WX = {"temp_c": -5.0, "rel_humidity": 0.5, "precip_mm_h": 0.0, "snowfall_cm_h": 0.0,
           "pressure_msl_pa": 101000.0, "wind_ms": 3.0, "wind_from_deg": 90.0, "solar_w_m2": 0.0}
PROFILES = ["car_medium_petrol", "car_medium_bev", "car_medium_phev_cd", "car_medium_hev", "car_medium_lpg"]


@pytest.fixture(scope="module")
def graph_dir(tmp_path_factory):
    from ecoroute_graph import build_snapshot
    from ecoroute_graph.dem import RasterDem
    d = tmp_path_factory.mktemp("fixture")
    osm, dem = fixture_net.write_osm(d / "net.osm"), fixture_net.write_dem(d / "dem.tif")
    build_snapshot(osm, RasterDem([dem]), d / "graph")
    return d / "graph"


@pytest.fixture(scope="module")
def graph(graph_dir):
    from ecoroute_graph import read_snapshot
    return read_snapshot(graph_dir)


def stub_weather(points, t_utc):
    return W.WeatherResult(pd.DataFrame({c: np.full(len(points), STUB_WX[c]) for c in W.COLUMNS}),
                           "stub", int(t_utc // 3600 * 3600))


class TurnTraffic(TrafficProvider):
    """Test double: pace 1.5, plus 0.5 when leaving through a left turn (code 2 in the fixture enums)."""
    name, validation_status, manifest = "test_turns", "synthetic", {"version": "traffic-test"}
    LEFT = 2.0
    RIGHT = 1.0

    def predict(self, x, edge_ids=None, t_utc=None):
        x = x.reset_index(drop=True)
        pace = 1.5 + 0.5 * (x["turn_out"].to_numpy() == self.LEFT)
        out = pd.DataFrame(index=range(len(x)))
        for t in TARGETS:
            for s, k in (("mean", 1.0), ("p10", 0.8), ("p50", 1.0), ("p90", 1.4)):
                out[f"{t}_{s}"] = pace * k if t == "pace_ratio" else 0.1 * k
        return _finish(out, x)


class FakeSurrogate:
    """Test double: MJ/km linear in grade (battery negative on steep descents), +0.3 MJ/km for a left
    turn out, -0.2 MJ/km for a right turn out (a braking credit: clipped); PHEV-CD fuel slightly
    negative (clipping)."""
    manifest = {"version": "sur-test", "validation_status": "synthetic", "carriers": CARRIERS}

    @staticmethod
    def per_km(family, carrier, x):
        g, left = x["mean_grade"].to_numpy(), (x["turn_out"].to_numpy() == TurnTraffic.LEFT)
        right = x["turn_out"].to_numpy() == TurnTraffic.RIGHT
        if carrier == "fuel_mj":
            return np.full(len(x), -0.01) if family == "phev_cd" else 2.0 + 30 * g + 0.3 * left - 0.2 * right
        return 0.5 + 20 * g + 0.3 * left - 0.2 * right

    def predict(self, family, x, stats=("mean", "p10", "p50", "p90")):
        x = x.reset_index(drop=True)
        km = x["length_m"].to_numpy() / 1000
        out = pd.DataFrame(index=range(len(x)))
        for c in self.manifest["carriers"][family]:
            v = self.per_km(family, c, x) * km
            q = {"mean": v, "p10": v - 0.2 * np.abs(v), "p50": v, "p90": v + 0.3 * np.abs(v)}
            for s in stats:
                out[f"{c}_{s}"] = q[s]
        return out


def validation_for(pids, version="sur-test"):
    return {"surrogate_version": version, "calibration_id": "cal-test", "profiles": {
        p: {"serving_path": "surrogate", "residual_group": None, "validation_status": f"status {p}",
            "sigma_sys": 0.1 + i / 100, "sigma_sys_source": "test"} for i, p in enumerate(pids)}}


def run(graph_dir, out, **kw):
    args = dict(traffic=TurnTraffic(), surrogate=FakeSurrogate(), at=T_AT, profiles=PROFILES,
                weather_provider=stub_weather, validation_table=validation_for(PROFILES), log=lambda *_: None)
    return R.run_once(graph_dir, out, **(args | kw))


@pytest.fixture(scope="module")
def snap(graph_dir, tmp_path_factory):
    out = tmp_path_factory.mktemp("energy") / "snap"
    body = run(graph_dir, out)
    return out, body


# --- snapshot contents ------------------------------------------------------------------------

def test_one_cycle_writes_a_checksummed_immutable_snapshot(snap, graph_dir, graph, tmp_path):
    out, body = snap
    meta, A = graph
    man, arr = S.read(out)
    assert man == body and man["schema"] == S.SCHEMA
    g = man["graph"]
    assert g["graph_version"] == meta["graph_version"]
    raw = (graph_dir / "edge_from.bin").read_bytes() + (graph_dir / "edge_to.bin").read_bytes()
    assert g["edge_order_sha256"] == hashlib.sha256(raw).hexdigest()
    n_e, n_t, n_c = len(A["edge_from"]), len(A["turn_in_edge"]), len(man["channels"])
    assert n_c == 6  # petrol, bev, phev_cd x2, hev, lpg
    for name, a in arr.items():
        assert a.dtype == np.dtype("<f4") and np.isfinite(a).all(), name
        assert a.shape[-1] == (n_t if name.startswith("turn_") else n_e), name
        assert a.ndim == (2 if "energy" in name else 1), name
    assert arr["edge_energy_mj_mean"].shape == (n_c, n_e)
    assert man["valid_from_utc"] == W.iso(T_AT // 3600 * 3600) and man["valid_until_utc"] == W.iso(T_AT // 3600 * 3600 + 3600)
    assert man["weather"]["source"] == "stub" and man["weather"]["fallback"] is False
    assert man["models"]["serving_path"] == "surrogate" and man["models"]["surrogate"]["version"] == "sur-test"
    assert man["time"]["sigma_sys_spatial"] == R.TIME_SIGMA_SPATIAL
    assert (arr["edge_temp_c"] == STUB_WX["temp_c"]).all()
    with pytest.raises(FileExistsError):
        run(graph_dir, out)
    # tampering is detected
    copy = tmp_path / "copy"
    copy.mkdir()
    for f in out.iterdir():
        (copy / f.name).write_bytes(f.read_bytes())
    b = bytearray((copy / "edge_time_s_mean.bin").read_bytes())
    b[0] ^= 1
    (copy / "edge_time_s_mean.bin").write_bytes(bytes(b))
    with pytest.raises(ValueError, match="checksum"):
        S.read(copy)


def test_profiles_carry_validation_status_sigma_co2_and_channels(snap):
    man = snap[1]
    val = validation_for(PROFILES)["profiles"]
    for pid in PROFILES:
        e = man["profiles"][pid]
        assert e["validation_status"] == val[pid]["validation_status"] and e["sigma_sys"] == val[pid]["sigma_sys"]
        assert [man["channels"][r]["profile"] for r in e["channels"]] == [pid] * len(e["channels"])
    carriers = {pid: [man["channels"][r]["carrier"] for r in man["profiles"][pid]["channels"]] for pid in PROFILES}
    assert carriers == {"car_medium_petrol": ["fuel"], "car_medium_bev": ["grid"], "car_medium_phev_cd": ["fuel", "grid"],
                        "car_medium_hev": ["fuel"], "car_medium_lpg": ["fuel"]}
    ch = {(c["profile"], c["carrier"]): c for c in man["channels"]}
    assert ch[("car_medium_petrol", "fuel")]["co2_g_per_mj"] == pytest.approx(73.8, abs=0.5)
    assert ch[("car_medium_lpg", "fuel")]["co2_g_per_mj"] is None and not man["profiles"]["car_medium_lpg"]["co2_available"]
    assert ch[("car_medium_bev", "grid")]["co2_g_per_mj"] is None   # no grid factor configured
    assert man["profiles"]["car_medium_hev"]["charge_sustaining"] is True
    assert set(man["cold_start"]["profiles"]) == set(PROFILES)


def test_time_energy_and_turn_deltas_follow_the_models(snap, graph):
    man, arr = S.read(snap[0])
    meta, A = graph
    free = A["edge_length_m"] / (A["edge_maxspeed_kmh"] / 3.6)
    np.testing.assert_allclose(arr["edge_time_s_mean"], 1.5 * free, rtol=1e-5)
    np.testing.assert_allclose(arr["edge_time_s_p90"], 1.5 * 1.4 * free, rtol=1e-5)
    tc, tin = A["turn_class"], A["turn_in_edge"]
    left = tc == meta["enums"]["turn_class"].index("left")
    straight = tc == meta["enums"]["turn_class"].index("straight")
    assert left.any() and straight.any()
    d = arr["turn_time_delta_s"]
    assert (d[straight] == 0).all()
    np.testing.assert_allclose(d[left], 0.5 * free[tin[left]], rtol=1e-4)
    km, g = A["edge_length_m"] / 1000, A["edge_mean_grade"]
    ch = {(c["profile"], c["carrier"]): c["row"] for c in man["channels"]}
    petrol = ch[("car_medium_petrol", "fuel")]
    np.testing.assert_allclose(arr["edge_energy_mj_mean"][petrol], np.maximum((2.0 + 30 * g) * km, 0), rtol=1e-5, atol=1e-7)
    np.testing.assert_allclose(arr["turn_energy_delta_mj"][petrol][left], 0.3 * km[tin[left]], rtol=1e-4, atol=1e-7)
    assert (arr["turn_energy_delta_mj"][:, straight] == 0).all()
    # a turn is never a net energy credit: the right-turn braking credit is clipped and counted
    right = tc == meta["enums"]["turn_class"].index("right")
    assert right.any() and (arr["turn_energy_delta_mj"] >= 0).all()
    assert (arr["turn_energy_delta_mj"][petrol][right] == 0).all()
    assert man["channels"][petrol]["turns_clipped_negative_delta"] > 0
    # battery terminal -> grid: / eff when discharging, x eff when charging, then / charger efficiency
    p = load_profile("car_medium_bev")
    eb = battery_efficiency(p, STUB_WX["temp_c"])
    term = (0.5 + 20 * g) * km
    want = np.where(term > 0, term / eb, term * eb) / p.charger_eff
    assert (term < 0).any() and (term > 0).any()
    np.testing.assert_allclose(arr["edge_energy_mj_mean"][ch[("car_medium_bev", "grid")]], want, rtol=1e-5, atol=1e-7)
    # PHEV-CD fuel: the surrogate's negative fuel is clipped at 0 and counted
    r = ch[("car_medium_phev_cd", "fuel")]
    assert (arr["edge_energy_mj_mean"][r] == 0).all()
    assert man["channels"][r]["edges_clipped_negative_fuel"] == len(km)
    for k in ("energy_mj", "time_s"):
        assert np.all((arr[f"edge_{k}_p10"] <= arr[f"edge_{k}_mean"]) & (arr[f"edge_{k}_mean"] <= arr[f"edge_{k}_p90"]))


def test_grid_factor_sets_electric_co2(graph_dir, tmp_path):
    man = run(graph_dir, tmp_path / "s", profiles=["car_medium_bev"], grid_g_per_kwh=360.0,
              validation_table=validation_for(["car_medium_bev"]))
    assert man["channels"][0]["co2_g_per_mj"] == pytest.approx(100.0)
    assert man["profiles"]["car_medium_bev"]["co2_available"]


def test_weather_failure_falls_back_to_standard_conditions_and_is_flagged(graph_dir, tmp_path):
    def broken(points, t):
        raise OSError("network unreachable")
    man = run(graph_dir, tmp_path / "s", profiles=["car_medium_bev"], weather_provider=broken,
              validation_table=validation_for(["car_medium_bev"]))
    w = man["weather"]
    assert w["fallback"] is True and "network unreachable" in w["fallback_reason"]
    assert w["ranges"]["temp_c"] == [W.STANDARD["temp_c"]] * 2
    # a provider returning the wrong number of rows is a failure too
    man2 = run(graph_dir, tmp_path / "s2", profiles=["car_medium_bev"], validation_table=validation_for(["car_medium_bev"]),
               weather_provider=lambda pts, t: stub_weather(pts[:0], t))
    assert man2["weather"]["fallback"] is True


def test_validation_of_another_surrogate_version_is_flagged_and_other_serving_paths_refused(graph_dir, tmp_path):
    man = run(graph_dir, tmp_path / "s", profiles=["car_medium_petrol"],
              validation_table=validation_for(["car_medium_petrol"], version="other"))
    assert man["validation"]["matches"] is False
    assert man["profiles"]["car_medium_petrol"]["validation_status"].startswith("NOT VALIDATED FOR THIS SURROGATE VERSION")
    v = validation_for(["car_medium_petrol"])
    v["profiles"]["car_medium_petrol"]["residual_group"] = "ice"
    with pytest.raises(NotImplementedError):
        run(graph_dir, tmp_path / "s2", profiles=["car_medium_petrol"], validation_table=v)
    with pytest.raises(KeyError):
        run(graph_dir, tmp_path / "s3", profiles=["car_medium_diesel"], validation_table=v)


def test_shipped_validation_table_covers_every_profile_with_the_surrogate_path():
    from ecoroute_energy.profiles import validation
    v = validation()["profiles"]
    assert set(v) == set(profile_ids())
    assert all(e["serving_path"] == "surrogate" and e["residual_group"] is None and e["sigma_sys"] > 0 for e in v.values())


# --- weather ----------------------------------------------------------------------------------

def test_grid_doubles_spacing_until_it_fits_and_covers_every_location():
    rng = np.random.default_rng(4)
    lat, lon = rng.uniform(-40, 60, 5000), rng.uniform(-120, 150, 5000)
    g = W.grid_for(lat, lon, max_points=300)
    assert len(g.points) <= 300 and g.spacing_deg >= 0.1
    assert np.all(np.abs(g.points[g.cell_of, 0] - lat) <= g.spacing_deg / 2 + 1e-3)
    small = W.grid_for([20.0, 20.001, 20.3], [10.0, 10.001, 10.0])
    assert small.spacing_deg == 0.1 and len(small.points) == 2


class FakeHTTP:
    """Answers Open-Meteo GETs from the query: hourly series around the requested span."""

    def __init__(self, hours=None, error=None):
        self.calls, self.hours, self.error = [], hours, error

    def __call__(self, req, timeout=None):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(req.full_url).query)
        self.calls.append((req.full_url.split("?")[0], q))
        if self.error:
            return io.BytesIO(json.dumps({"error": True, "reason": self.error}).encode())
        lats = q["latitude"][0].split(",")
        times = [q["start_hour"][0]] if "start_hour" in q else [f"{q['start_date'][0]}T{h:02d}:00" for h in range(24)]
        locs = []
        for i, la in enumerate(lats):
            hourly = {"time": times}
            for v in W.OPEN_METEO:
                hourly[v] = [float(la) + k for k in range(len(times))]
            hourly["pressure_msl"] = [1000.0] * len(times)
            hourly["relative_humidity_2m"] = [50.0] * len(times)
            hourly["snowfall"] = [None] * len(times)
            locs.append({"latitude": float(la), "hourly": hourly})
        return io.BytesIO(json.dumps(locs if len(locs) > 1 else locs[0]).encode())


def test_open_meteo_batches_points_parses_units_and_picks_the_endpoint():
    pts = np.c_[np.linspace(-50, 50, 250), np.linspace(-100, 100, 250)]
    now = 1_800_000_000.0
    http = FakeHTTP()
    res = W.open_meteo(pts, now + 1800, now=now, opener=http)
    assert len(http.calls) == 3 and all(c[0] == W.FORECAST_URL for c in http.calls)
    assert [len(c[1]["latitude"][0].split(",")) for c in http.calls] == [100, 100, 50]
    assert res.values.shape == (250, len(W.COLUMNS)) and res.info["requests"] == 3
    np.testing.assert_allclose(res.values["temp_c"], np.round(pts[:, 0], 4))   # first hour = the requested one
    assert (res.values["pressure_msl_pa"] == 100_000.0).all() and (res.values["rel_humidity"] == 0.5).all()
    assert res.values["snowfall_cm_h"].isna().all() and res.summary()["missing_values"] == {"snowfall_cm_h": 250}
    old = now - 400 * 86400 + 60
    http = FakeHTTP()
    res = W.open_meteo(pts[:1], old, now=now, opener=http)    # a single location answers with a dict
    assert http.calls[0][0] == W.ARCHIVE_URL
    hour_of_day = int(old % 86400 // 3600)                     # the archive returns the whole UTC day
    assert res.values["temp_c"].iloc[0] == pytest.approx(pts[0, 0] + hour_of_day)
    with pytest.raises(ValueError, match="horizon"):
        W.open_meteo(pts, now + 40 * 86400, now=now, opener=FakeHTTP())
    with pytest.raises(ValueError, match="out of allowed range"):
        W.open_meteo(pts, now, now=now, opener=FakeHTTP(error="out of allowed range"))


def test_weather_file_maps_points_to_the_nearest_entry(tmp_path):
    f = tmp_path / "wx.json"
    f.write_text(json.dumps({"source": "test", "points": [{"lat": 0, "lon": 0, "temp_c": 1.0},
                                                           {"lat": 10, "lon": 10, "temp_c": 2.0}]}))
    res = W.from_json(f, np.array([[1.0, 1.0], [9.0, 9.5]]), T_AT)
    assert res.values["temp_c"].tolist() == [1.0, 2.0] and res.values["wind_ms"].isna().all()


def test_edge_pressure_is_reduced_from_sea_level_to_the_edge_altitude():
    res = stub_weather(np.zeros((1, 2)), T_AT)
    g = W.Grid(0.1, np.zeros((1, 2)), np.zeros(3, np.int64))
    p = W.edge_weather(res, g, np.array([0.0, 1000.0, 3000.0]))["pressure_pa"]
    assert p[0] == pytest.approx(101000.0) and p[0] > p[1] > p[2]
    assert p[1] / p[0] == pytest.approx(0.887, abs=0.002)


@pytest.mark.network
def test_open_meteo_live_at_seeded_random_worldwide_points():
    rng = np.random.default_rng(2026)
    pts = np.round(np.c_[rng.uniform(-55, 70, 12), rng.uniform(-180, 180, 12)], 4)
    res = W.open_meteo(pts, R.parse_time(None))
    v = res.values
    assert len(v) == 12 and v["temp_c"].between(-80, 60).all() and v["pressure_msl_pa"].between(87000, 108500).all()
    assert v["rel_humidity"].between(0, 1).all() and (v["wind_ms"] >= 0).all()


# --- cold start -------------------------------------------------------------------------------

def test_isotonic_fit_is_non_increasing_and_keeps_the_weighted_mean():
    y, w = np.array([0.5, 0.25, 0.23, 0.15, 0.20]), np.array([5, 20, 30, 15, 10])
    f = C.isotonic_decreasing(y, w)
    assert np.all(np.diff(f) <= 0) and np.average(f, weights=w) == pytest.approx(np.average(y, weights=w))
    assert f[:3].tolist() == y[:3].tolist() and f[3] == f[4] == pytest.approx((0.15 * 15 + 0.2 * 10) / 25)


def test_cold_start_table_uses_measured_curves_scales_the_rest_and_zero_for_bev():
    cal = {"id": "cs-test", "window_s": 240.0, "curves": {
        "ice": {"temp_c": [-15.0, 5.0, 25.0], "excess_mj": [0.5, 0.2, 0.1]},
        "hev": {"temp_c": [-15.0, 5.0, 25.0], "excess_mj": [0.4, 0.2, 0.2]}}}
    t = C.table(["car_small_petrol", "suv_phev_cs", "car_medium_diesel", "rigid_truck_diesel", "car_medium_bev",
                 "two_wheeler_petrol"], cal, temps_c=(-20.0, 5.0, 15.0, 30.0))["profiles"]
    assert t["car_small_petrol"]["fuel_mj"] == pytest.approx([0.5, 0.2, 0.15, 0.1])
    assert t["suv_phev_cs"]["fuel_mj"] == pytest.approx([0.4, 0.2, 0.2, 0.2]) and t["suv_phev_cs"]["source"].startswith("measured")
    assert t["car_medium_bev"]["fuel_mj"] == [0.0] * 4
    for pid in ("car_medium_diesel", "rigid_truck_diesel", "two_wheeler_petrol"):
        v = np.array(t[pid]["fuel_mj"])
        assert t[pid]["source"].startswith("physics-scaled") and np.all(np.diff(v) <= 0) and v[0] > 0
    assert t["rigid_truck_diesel"]["fuel_mj"][0] > t["car_medium_diesel"]["fuel_mj"][0] > t["two_wheeler_petrol"]["fuel_mj"][0]


def test_shipped_cold_start_calibration_matches_the_measured_range():
    cal = C.load()
    ice = cal["curves"]["ice"]["excess_mj"]
    assert np.all(np.diff(ice) <= 0) and 0.05 < ice[-1] < ice[0] < 0.8


# --- CLI with tiny trained models -----------------------------------------------------------

@pytest.fixture(scope="module")
def tiny_models(graph, tmp_path_factory):
    """Tiny traffic model and ICE surrogate trained on SYNTHETIC rows built from the fixture
    graph's own edges (so the enum check against the serving graph passes)."""
    pytest.importorskip("lightgbm")
    from ecoroute_energy.energy import features as F
    from ecoroute_energy.energy.models import train_surrogate
    from ecoroute_energy.energy.vehicles import profile_features
    from ecoroute_energy.traces import holdout as H
    from ecoroute_energy.traffic import model as TM
    from ecoroute_energy.traffic.features import edge_table, feature_frame, graph_enums
    meta, A = graph
    tmp = tmp_path_factory.mktemp("tiny")
    rng = np.random.default_rng(9)
    n = 4000
    edges = edge_table(A)
    ids = rng.integers(0, len(edges), n)
    wx = pd.DataFrame({"temp_c": rng.uniform(-10, 30, n), "precip_mm_h": 0.0, "snowfall_cm_h": 0.0, "wind_ms": 2.0})
    x = feature_frame(edges, ids, rng.integers(0, 3, n).astype(float), rng.integers(0, 168, n), wx)
    for c in F.PHYSICAL:
        x[c] = {"rho_kg_m3": 1.2, "headwind_ms": 0.0, "solar_w_m2": 0.0}[c]
    static = pd.DataFrame({"powertrain": ["ICE"] * 30}, index=pd.Index(range(1, 31), name="veh_id"))
    bbox = [19.95, 9.95, 20.05, 10.05]
    months = [f"2020-{m:02d}" for m in range(1, 9)]
    man = H.create_manifest(static, bbox, months, seed=1)
    hp = tmp / "holdout.json"
    hp.write_text(json.dumps(man))
    m = pd.DataFrame({"veh_id": rng.integers(1, 31, n), "month": rng.choice(months, n),
                      "mid_lat": rng.uniform(19.95, 20.05, n), "mid_lon": rng.uniform(9.95, 10.05, n)})
    m["split"] = H.split_of(man, m["veh_id"], m["month"], m["mid_lat"], m["mid_lon"])
    m["weight"], m["match_length_m"], m["chain"] = x["length_m"].clip(5, 500), x["length_m"], np.arange(n) // 10
    summary = {"holdout_id": man["id"], "graph_enums": graph_enums(meta), "graph_version": "fixture", "sha256": "0" * 64}
    d = pd.concat([m, x], axis=1)
    d["pace_ratio"] = rng.lognormal(0.3, 0.2, n)
    for t in ("stops", "idle_s", "pke_per_m", "speed_spread"):
        d[t] = rng.exponential(0.2, n)
    d.to_parquet(tmp / "traffic.parquet")
    (tmp / "traffic.json").write_text(json.dumps(summary))
    TM.train(tmp / "traffic.parquet", hp, tmp / "traffic", max_rounds=10, threads=2, log=lambda *_: None,
             params={"min_data_in_leaf": 50})
    pf = pd.DataFrame([profile_features(load_profile("car_medium_petrol"))] * n)
    g = pd.concat([d, pf], axis=1)
    g["gen_fuel_mj"] = (2.5 + 20 * g["mean_grade"]) * g["length_m"] / 1000 * rng.normal(1, 0.05, n)
    g["family"], g["profile_id"] = "ice", "car_medium_petrol"
    g.to_parquet(tmp / "gen.parquet")
    (tmp / "gen.json").write_text(json.dumps(summary))
    train_surrogate(tmp / "gen.parquet", hp, tmp / "surrogate", families=("ice",), params={"min_data_in_leaf": 50},
                    max_rounds=10, log=lambda *_: None)
    return tmp


def test_cli_run_once_with_trained_models_and_a_weather_file(graph_dir, tiny_models, tmp_path, capsys):
    from ecoroute_energy.daemon.cli import main
    wx = tmp_path / "wx.json"
    wx.write_text(json.dumps({"source": "test", "points": [{"lat": 20.0, "lon": 10.0, **STUB_WX}]}))
    out = tmp_path / "snap"
    assert main(["run-once", "--graph", str(graph_dir), "--out", str(out), "--at", "2026-03-01T08:30:00Z",
                 "--traffic", str(tiny_models / "traffic"), "--surrogate", str(tiny_models / "surrogate"),
                 "--profiles", "car_medium_petrol", "--weather-json", str(wx)]) == 0
    printed = json.loads(capsys.readouterr().out)
    man, arr = S.read(out)
    assert printed["energy_version"] == man["energy_version"] and printed["weather_fallback"] is False
    assert man["valid_from_utc"] == "2026-03-01T08:00:00Z"
    assert man["weather"]["ranges"]["temp_c"] == [-5.0, -5.0]
    assert (arr["edge_energy_mj_mean"] > 0).all() and (arr["edge_time_s_mean"] > 0).all()
    # the shipped validation table was measured with another surrogate: flagged, not hidden
    assert man["validation"]["matches"] is False
