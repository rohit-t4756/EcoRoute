"""Phase 9 integration test (offline): fixture .osm -> `ecoroute_graph build` (CLI) -> run-once
(in process, stubbed weather, test-double traffic and physics energy; see pipeline.py) ->
`ecoroute_route --serve`: prepare, activate, route for several profiles, trade-offs p and trips.

Checked against an independent Python reference on the same snapshots:
  - every returned route re-evaluates to the engine's totals and takes only allowed turns;
  - the spectrum is ordered (lowest impact -> fastest) and Pareto-optimal, and every route is
    optimal for each p that produced it (which also makes it Pareto-optimal over all paths);
  - the fastest and lowest-impact routes match brute force on time and on impact (CO2);
  - constraint mode; eco labels and ranges against the uncertainty rule; validation_status;
  - cold start changes totals, never the ranking; prepare / activate / rollback of a second snapshot.
Skips if the engine binary is not built (services/engine: cmake --preset release && cmake --build --preset release).
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import grid_net  # noqa: E402
from pipeline import (ENGINE_BIN, EngineProcess, PhysicsSurrogate, Reference, TurnAwareTraffic,  # noqa: E402
                      check_constraint, check_eco, check_extremes, check_reevaluation, check_spectrum, close,
                      stub_weather)

pytestmark = pytest.mark.skipif(not ENGINE_BIN.exists(), reason=f"engine binary not built: {ENGINE_BIN} "
                                "(cd services/engine && cmake --preset release && cmake --build --preset release)")

PROFILES = ["car_medium_petrol", "car_medium_bev", "car_medium_hev", "car_medium_lpg"]
P_VALUES = [0.2, 0.5, 0.8]
T_A = 1_772_352_000.0 + 8.5 * 3600  # 2026-03-01 08:30 UTC
T_B = T_A + 86_400 + 5 * 3600
WX_A = {"temp_c": 18.0, "rel_humidity": 0.4, "precip_mm_h": 0.0, "snowfall_cm_h": 0.0,
        "pressure_msl_pa": 101325.0, "wind_ms": 0.0, "wind_from_deg": 0.0, "solar_w_m2": 200.0}
WX_B = WX_A | {"temp_c": -8.0, "wind_ms": 6.0, "wind_from_deg": 270.0, "solar_w_m2": 0.0}
GRID_G_PER_KWH = 400.0  # illustrative test value for snapshot A; snapshot B has none (BEV impact falls back to MJ)
# trips in local metres, a few metres off the road; see grid_net.py
TRIPS = {
    "oneway_to_oneway": ((150, 308), (1650, 1508)),
    "west_to_hilltop": ((8, 750), (1792, 1050)),
    "secondary_to_residential": ((1050, 906), (293, 1650)),
    "target_behind_on_oneway": ((700, 303), (650, 297)),
    "around_the_restriction": ((500, 905), (895, 1100)),
}
# --- pipeline fixtures -------------------------------------------------------------------------

@pytest.fixture(scope="module")
def work(tmp_path_factory):
    return tmp_path_factory.mktemp("pipeline")


@pytest.fixture(scope="module")
def graph_dir(work):
    osm, dem = grid_net.write_osm(work / "grid.osm"), grid_net.write_dem(work / "dem.tif")
    out = work / "graph"
    r = subprocess.run([sys.executable, "-m", "ecoroute_graph", "build", "--osm", str(osm), "--dem-file", str(dem),
                        "--out", str(out)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return out


@pytest.fixture(scope="module")
def graph(graph_dir):
    from ecoroute_graph import read_snapshot
    return read_snapshot(graph_dir)


def run_once(graph_dir, graph, out, at, wx, grid_g_per_kwh=None):
    from ecoroute_energy.daemon import run as R
    traffic = TurnAwareTraffic(graph[0]["enums"])
    R.run_once(graph_dir, out, traffic=traffic, surrogate=PhysicsSurrogate(PROFILES, traffic, graph[0]["enums"]),
               at=at, profiles=PROFILES, weather_provider=stub_weather(wx), grid_g_per_kwh=grid_g_per_kwh,
               log=lambda *_: None)
    return out


@pytest.fixture(scope="module")
def energy_a(work, graph_dir, graph):
    return run_once(graph_dir, graph, work / "energy_a", T_A, WX_A, grid_g_per_kwh=GRID_G_PER_KWH)


@pytest.fixture(scope="module")
def energy_b(work, graph_dir, graph):
    return run_once(graph_dir, graph, work / "energy_b", T_B, WX_B)


@pytest.fixture(scope="module")
def energy(energy_a):
    from ecoroute_energy.daemon import snapshot as S
    return S.read(energy_a)


@pytest.fixture(scope="module")
def engine(work, graph_dir, energy_a):
    e = EngineProcess({"include_edges": True, "include_geometry": True, "threads": 2,
                       "cache_dir": str(work / "cch-cache")}, work)
    v = e.ok("prepare", graph=str(graph_dir), energy=str(energy_a))["version"]
    e.ok("activate", version=v)
    yield e
    e.close()


@pytest.fixture(scope="module")
def config(engine):
    return engine.ok("health")["config"]


@pytest.fixture(scope="module")
def refs(graph, energy):
    return {pid: Reference(graph, energy, pid) for pid in PROFILES}


@pytest.fixture(scope="module")
def now_in_window(energy):
    from ecoroute_energy.daemon import weather as W
    return W.iso(T_A)


def request(engine, trip, profile, now, **kw):
    a, b = TRIPS[trip]
    return engine.ok("route", **{"from": grid_net.to_latlon(*a), "to": grid_net.to_latlon(*b), "profile": profile,
                                 "cold_start": False, "now_utc": now} | kw)


@pytest.fixture(scope="module")
def responses(engine, now_in_window):
    return {(t, pid, p): request(engine, t, pid, now_in_window, p=p)
            for t in TRIPS for pid in PROFILES for p in P_VALUES}


# --- tests -------------------------------------------------------------------------------------

def test_prepare_activate_and_health(engine, graph, energy):
    h = engine.ok("health")
    assert h["active"]["version"] if isinstance(h["active"], dict) else h["active"]
    res = request(engine, "west_to_hilltop", "car_medium_petrol", None)
    assert res["graph_version"] == graph[0]["graph_version"]
    assert res["energy_version"] == energy[0]["energy_version"]
    bad = engine("route", **{"from": [0.0, 0.0], "to": [0.0, 0.0], "profile": "car_medium_petrol"})
    assert not bad["ok"] and bad["error"]["kind"] == "bad_request"
    assert not engine("route", **{"from": grid_net.to_latlon(8, 750), "to": grid_net.to_latlon(1792, 1050),
                                  "profile": "no_such_profile"})["ok"]


def test_routes_reevaluate_to_the_engine_totals_on_allowed_turns(responses, refs):
    for key, res in responses.items():
        check_reevaluation(refs[key[1]], res, key)


def test_spectrum_is_ordered_pareto_and_each_route_optimal_for_its_p(responses, refs):
    for key, res in responses.items():
        check_spectrum(refs[key[1]], res, check_reevaluation(refs[key[1]], res, key), key[2], key)
    multi = sum(len(res["routes"]) > 1 for res in responses.values())
    assert multi >= len(TRIPS), f"only {multi} requests returned more than one route: the fixture has no trade-off"


def test_extremes_match_brute_force_on_time_and_on_impact(responses, refs):
    for key, res in responses.items():
        check_extremes(refs[key[1]], res, check_reevaluation(refs[key[1]], res, key), key)


def test_constraint_mode(engine, refs, now_in_window):
    for t in TRIPS:
        for pid in PROFILES:
            for x in (0.0, 0.05, 0.25, 10.0):
                res = request(engine, t, pid, now_in_window, max_time_increase=x)
                assert res["constraint"]["extra_customizations"] <= 3
                check_constraint(refs[pid], res, x, (t, pid, x))


def test_eco_labels_and_ranges_respect_the_uncertainty_rule(responses, refs, config):
    labelled = sum(check_eco(refs[key[1]], res, check_reevaluation(refs[key[1]], res, key), config["eco"], key)
                   for key, res in responses.items())
    assert labelled > 0, "no route earned an eco label anywhere: the test would not exercise the rule"


def test_validation_status_and_warnings(responses, energy):
    man = energy[0]
    for (t, pid, p), res in responses.items():
        prof = res["profile"]
        assert prof["id"] == pid and prof["validation_status"] == man["profiles"][pid]["validation_status"]
        assert prof["validation_status"] and prof["sigma_sys"] == man["profiles"][pid]["sigma_sys"]
        assert res["validity"]["within"] and not any("valid" in w and "now is" in w for w in res["warnings"])
        # the test doubles are not the validated surrogate: the status and a warning say so
        assert prof["validation_status"].startswith("NOT VALIDATED FOR THIS SURROGATE VERSION")
        assert any("different surrogate version" in w for w in res["warnings"])
        if "unvalidated" in prof["validation_status"]:
            assert any(w.startswith(f"profile {pid}:") for w in res["warnings"])
        if pid == "car_medium_lpg":  # no CO2 factor for LPG: impact is energy, flagged
            assert prof["impact_kind"] == "energy_mj" and any("impact is energy" in w for w in res["warnings"])
        else:
            assert prof["impact_kind"] == "co2_g"
        assert not any("clamped" in w for w in res["warnings"]), res["warnings"]


def test_validity_window_is_reported(engine):
    res = request(engine, "west_to_hilltop", "car_medium_bev", "2030-01-01T00:00:00Z")
    assert not res["validity"]["within"] and any("now is 2030" in w for w in res["warnings"])


def test_cold_start_changes_totals_not_the_ranking(engine, now_in_window):
    for pid in ("car_medium_petrol", "car_medium_bev"):
        off = request(engine, "west_to_hilltop", pid, now_in_window)
        on = request(engine, "west_to_hilltop", pid, now_in_window, cold_start=True)
        assert [r["edges"] for r in on["routes"]] == [r["edges"] for r in off["routes"]]
        if pid == "car_medium_bev":
            assert on["cold_start"] is None or on["cold_start"]["fuel_mj"] == 0
            continue
        cs = on["cold_start"]
        assert cs["affects_ranking"] is False and cs["fuel_mj"] > 0
        for a, b in zip(on["routes"], off["routes"]):
            assert close(a["impact"]["mean"], b["impact"]["mean"] + cs["impact"], abs_=5e-3)


def test_target_behind_on_a_oneway_loops_round_the_block(responses, graph):
    meta, A = graph
    for pid in PROFILES:
        res = responses[("target_behind_on_oneway", pid, 0.5)]
        assert A["edge_oneway"][res["from"]["edge"]] and res["from"]["edge"] == res["to"]["edge"]
        assert res["to"]["frac"] < res["from"]["frac"]
        assert all(r["distance_m"] > 600 for r in res["routes"])  # at least round a 300 m block


def test_second_snapshot_prepare_activate_rollback(engine, graph_dir, energy_a, energy_b, now_in_window):
    from ecoroute_energy.daemon import snapshot as S
    va, vb = S.read(energy_a)[0]["energy_version"], S.read(energy_b)[0]["energy_version"]
    assert va != vb
    try:
        got = engine.ok("prepare", graph=str(graph_dir), energy=str(energy_b))["version"]
        bad = engine("prepare", graph=str(graph_dir), energy=str(graph_dir))
        assert not bad["ok"] and bad["error"]["kind"] == "snapshot"
        assert request(engine, "west_to_hilltop", "car_medium_bev", None)["energy_version"] == va
        engine.ok("activate", version=got)
        cold = request(engine, "west_to_hilltop", "car_medium_bev", None)
        assert cold["energy_version"] == vb
        engine.ok("rollback")
        warm = request(engine, "west_to_hilltop", "car_medium_bev", None)
        assert warm["energy_version"] == va
        # snapshot B has no grid CO2 factor: the BEV's impact falls back to energy, flagged
        assert cold["profile"]["impact_kind"] == "energy_mj" and warm["profile"]["impact_kind"] == "co2_g"
        assert any("impact is energy" in w for w in cold["warnings"])
        # colder, windy hour: the same trip needs a different amount of battery energy
        assert cold["routes"][-1]["energy"][0]["mj"]["mean"] != warm["routes"][-1]["energy"][0]["mj"]["mean"]
    finally:
        h = engine.ok("health")
        active = h["active"]["version"] if isinstance(h["active"], dict) else h["active"]
        if active != va:
            engine.ok("rollback")
