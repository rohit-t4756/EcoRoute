"""Phase 6 tests on SYNTHETIC data: physics on real-trace chains, Willans calibration, direct
generator, VED vehicle profiles, surrogate/residual round trip and the evaluation gate.
No real place, no download."""
import json

import numpy as np
import pandas as pd
import pytest

from ecoroute_energy.energy import calibrate as C
from ecoroute_energy.energy.chains import EdgeGeometry, simulate_chain, simulate_frame, sort_traversals
from ecoroute_energy.energy.direct import cruise_speed, edge_energy
from ecoroute_energy.energy.vehicles import (ETW_ADD_LB, LB_KG, PROFILE_FEATURES, jittered, profile_features,
                                             ved_profile)
from ecoroute_energy.physics import Trace, Weather
from ecoroute_energy.profiles import load_profile
from ecoroute_energy.simulate import simulate

GEOM = EdgeGeometry(grade=np.array([0.0, 0.03, -0.02]), altitude_m=np.array([100.0, 110.0, 105.0]),
                    bearing_deg=np.array([0.0, 90.0, 180.0]),
                    surface=np.array(["paved_smooth", "paved_rough", "unknown"], dtype=object))


def chain_rows(speeds_per_edge, t0=1000.0, frac=0.4, veh=1, trip=1):
    """Consecutive traversals; sample k of the trace at t0 + k; edge boundaries at fractional times."""
    rows, k = [], 0
    n_total = sum(len(s) for s in speeds_per_edge)
    for e, s in enumerate(speeds_per_edge):
        t_in = t0 + k - (frac if k > 0 else 0.0)
        k += len(s)
        t_out = t0 + k - frac if k < n_total else t0 + k - 1
        rows.append({"veh_id": veh, "trip": trip, "segment": 0, "edge": e, "route_pos": e,
                     "t_entry_utc": t_in, "t_exit_utc": t_out, "duration_s": t_out - t_in,
                     "match_length_m": 1.0, "speed_1hz": list(map(float, s)),
                     "speed_t0_utc": t0 + k - len(s)})
    return pd.DataFrame(rows)


SPEEDS = [np.linspace(0, 12, 15), np.full(20, 12.0), np.r_[np.linspace(12, 0, 12), np.zeros(6)]]


@pytest.mark.parametrize("pid", ["car_medium_petrol", "car_medium_hev", "car_medium_bev", "car_medium_phev_cd"])
def test_chain_split_conserves_the_whole_trace_energy(pid):
    rows = chain_rows(SPEEDS)
    # first entry and last exit exactly on the first/last sample: the split covers the whole trace
    p, w = load_profile(pid), Weather(temp_c=5.0)
    res = simulate_chain(rows, p, w, GEOM)
    e = np.concatenate([np.full(len(s), i) for i, s in enumerate(SPEEDS)])
    whole = simulate(p, Trace(np.concatenate(SPEEDS), grade=GEOM.grade[e], bearing_deg=GEOM.bearing_deg[e],
                              altitude_m=GEOM.altitude_m[e], surface=GEOM.surface[e]), w)
    assert res["fuel_mj"].sum() == pytest.approx(whole.fuel_mj, rel=1e-9, abs=1e-12)
    if p.kind != "hev":
        cell = whole.per_interval["cell_w"]
        eb = whole.per_interval["battery_eff"]
        assert res["battery_mj"].sum() == pytest.approx(np.where(cell > 0, cell * eb, cell / eb).sum() / 1e6, rel=1e-9, abs=1e-12)
    else:
        assert np.all(res["battery_mj"] == 0)  # charge sustaining: SOC change is in the fuel
    assert np.all(res["engine_on_s"] >= 0)


def test_chain_frame_keeps_chains_apart_and_marks_skips():
    a, b = chain_rows(SPEEDS, trip=1), chain_rows(SPEEDS, trip=2, t0=5000.0)
    df = sort_traversals(pd.concat([a, b], ignore_index=True))
    assert df["chain_local"].nunique() == 2
    p = load_profile("car_medium_petrol")
    out = simulate_frame(df, lambda rows: None if rows["trip"].iloc[0] == 2 else (p, Weather()), GEOM)
    assert out.loc[out["trip"] == 1, "phys_fuel_mj"].notna().all()
    assert out.loc[out["trip"] == 2, "phys_fuel_mj"].isna().all()


def test_surface_per_sample_changes_rolling_resistance_only_where_rough():
    p, w = load_profile("car_medium_bev"), Weather()
    v = np.full(30, 15.0)
    smooth = simulate(p, Trace(v, surface="paved_smooth"), w).battery_kwh
    rough_half = simulate(p, Trace(v, surface=np.array(["paved_smooth"] * 15 + ["paved_rough"] * 15)), w).battery_kwh
    rough = simulate(p, Trace(v, surface="paved_rough"), w).battery_kwh
    assert smooth < rough_half < rough


def test_calibrated_fuel_equals_resimulation_with_calibrated_parameters():
    rows = sort_traversals(chain_rows(SPEEDS))
    tpl = load_profile("car_medium_petrol", {"displacement_l": 1.8}, calibrated=False)
    w = Weather(temp_c=12.0)
    res = simulate_chain(rows, tpl, w, GEOM)
    df = pd.DataFrame({"group": "ice", "displacement_l": 1.8, "phys_fuel_mj": res["fuel_mj"],
                       "phys_engine_on_s": res["engine_on_s"]})
    calib = {"ice": {"idle_fuel_kw_per_l": 5.0, "eta_indicated": 0.33}}
    got = C.calibrated_fuel(df, calib)
    p2 = load_profile("car_medium_petrol", {"displacement_l": 1.8, "idle_fuel_kw_per_l": 5.0, "eta_indicated": 0.33},
                      calibrated=False)
    want = simulate_chain(rows, p2, w, GEOM)["fuel_mj"]
    assert got == pytest.approx(want, rel=1e-9)


def test_willans_fit_recovers_parameters_and_warm_threshold():
    rng = np.random.default_rng(0)
    n = 400
    idle0, eta0 = C._template("ice")
    disp, on, shaft = rng.uniform(1.2, 3.0, n), rng.uniform(30, 600, n), rng.uniform(0.2, 6.0, n)
    x_idle = disp * on / 1000
    true_a, true_eta = 5.5, 0.37
    df = pd.DataFrame({
        "group": "ice", "split": "train", "fuel_source": 2, "veh_id": rng.integers(0, 40, n), "chain": np.arange(n),
        "match_length_m": 1000.0, "elapsed_s": 900.0, "displacement_l": disp, "phys_engine_on_s": on,
        "phys_fuel_mj": idle0 * x_idle + shaft / eta0,
        "meas_fuel_mj": (true_a * x_idle + shaft / true_eta) * rng.normal(1, 0.02, n)})
    f = C.fit_willans(df, "ice", 240.0, n_boot=30)
    assert f["idle_fuel_kw_per_l"] == pytest.approx(true_a, rel=0.05)
    assert f["eta_indicated"] == pytest.approx(true_eta, rel=0.03)
    curve = pd.DataFrame({"from_s": np.arange(12) * 60.0,
                          "ratio": [1.3, 1.2, 1.12, 1.08, 1.05, 1.05, 1.04, 1.06, 1.05, 1.05, 1.04, 1.05]})
    assert C.warm_threshold(curve) == 180.0


def test_load_profile_applies_calibration_only_when_asked_and_only_to_light_duty():
    cal = load_profile("car_small_petrol")
    raw = load_profile("car_small_petrol", calibrated=False)
    van = load_profile("van_lcv_petrol")
    if raw.sources["eta_indicated"] == cal.sources["eta_indicated"]:
        pytest.skip("no calibration file")
    assert cal.sources["eta_indicated"].startswith("calibrated:")
    assert raw.sources["eta_indicated"] == "assumption" and van.sources["eta_indicated"] == "assumption"


def test_cruise_speed_reproduces_the_predicted_time():
    a, d, L, T, s, idle = 1.0, 1.3, 300.0, 45.0, 0.7, 6.0
    v = float(cruise_speed(L, T, idle, s, a, d, 30.0))
    k = 0.5 * (1 / a + 1 / d)
    assert L / v + s * k * v + idle == pytest.approx(T, rel=1e-9)
    assert float(cruise_speed(L, L / 10.0, 0.0, 0.0, a, d, 30.0)) == pytest.approx(10.0)


def test_direct_edge_energy_free_flow_matches_constant_speed_physics_and_grows_with_stops():
    p, w = load_profile("car_medium_petrol"), Weather(temp_c=15.0)
    kw = dict(length_m=400.0, v_limit_ms=15.0, min_radius_m=1e4, grade=0.01, altitude_m=0.0, bearing_deg=0.0,
              surface="unknown")
    free = edge_energy(p, w, time_s=400 / 12.0, stops=0.0, idle_s=0.0, **kw)
    const = simulate(p, Trace(np.full(11, 12.0), grade=0.01), w)
    assert free["fuel_mj"] == pytest.approx(const.fuel_mj / 10 * 400 / 12.0, rel=1e-9)
    e = [edge_energy(p, w, time_s=60.0, stops=s, idle_s=5.0 * s, **kw)["fuel_mj"] for s in (0.0, 0.5, 1.0, 2.0)]
    assert all(np.diff(e) > 0)


def test_ved_profile_uses_etw_mass_class_rules_and_needs_phev_mode():
    st = pd.Series({"powertrain": "ICE", "vehicle_class": "NO DATA", "displacement_l": 2.4, "weight_lb": 3500.0})
    p = ved_profile(st)
    assert p.id == "car_medium_petrol"
    assert p.mass_kg == pytest.approx((3500 + ETW_ADD_LB) * LB_KG)
    assert p.displacement_l == 2.4
    assert ved_profile(pd.Series({**st, "weight_lb": 2500.0})).id == "car_small_petrol"
    assert ved_profile(pd.Series({**st, "vehicle_class": "SUV"})).id == "suv_petrol"
    with pytest.raises(ValueError):
        ved_profile(pd.Series({**st, "powertrain": "PHEV"}))
    assert ved_profile(pd.Series({**st, "powertrain": "PHEV"}), "cd").kind == "phev_cd"


def test_jitter_is_bounded_and_profile_features_complete():
    rng = np.random.default_rng(1)
    base = load_profile("car_medium_bev")
    for _ in range(20):
        p = jittered("car_medium_bev", rng)
        assert 0.75 * base.mass_kg <= p.mass_kg <= 1.25 * base.mass_kg
        f = profile_features(p)
        assert set(f) == set(PROFILE_FEATURES) and all(np.isfinite(list(f.values())))


# ---------------------------------------------------------------------------------- learned models

lgb = pytest.importorskip("lightgbm")
from ecoroute_energy.energy import evaluate as E  # noqa: E402
from ecoroute_energy.energy import features as F  # noqa: E402
from ecoroute_energy.energy import models as M  # noqa: E402
from ecoroute_energy.traces import holdout as H  # noqa: E402

MONTHS = [f"2020-{m:02d}" for m in range(1, 9)]
ENUMS = {"edge_highway": ["primary", "residential"], "edge_maxspeed_source": ["tagged", "default"],
         "edge_surface": ["unknown"], "node_control": ["none", "traffic_signals"],
         "turn_class": ["straight", "right", "left"]}


def synthetic_rows(n, rng, manifest):
    """SYNTHETIC feature rows inside the manifest's box; energy rises with length, grade and mass."""
    s, w, nn, e = 0.0, 0.0, 0.1, 0.1  # the manifest fixture's box
    x = pd.DataFrame({c: 0.0 for c in F.FEATURES}, index=range(n))
    x["highway"] = rng.integers(0, 2, n).astype(float)
    x["length_m"] = rng.uniform(20, 400, n)
    x["match_length_m"] = x["length_m"]
    x["maxspeed_kmh"] = rng.choice([30.0, 50.0, 80.0], n)
    x["mean_grade"] = rng.uniform(-0.05, 0.05, n)
    x["temp_c"] = rng.uniform(-10, 30, n)
    x["rho_kg_m3"] = 1.2
    meta = pd.DataFrame({"veh_id": rng.integers(1, 30, n), "month": rng.choice(MONTHS, n),
                         "mid_lat": rng.uniform(s, nn, n), "mid_lon": rng.uniform(w, e, n),
                         "chain": rng.integers(0, n // 10, n)})
    meta["split"] = H.split_of(manifest, meta["veh_id"], meta["month"], meta["mid_lat"], meta["mid_lon"])
    return pd.concat([meta, x], axis=1)


@pytest.fixture(scope="module")
def manifest(tmp_path_factory):
    static = pd.DataFrame({"powertrain": ["ICE"] * 29}, index=pd.Index(range(1, 30), name="veh_id"))
    m = H.create_manifest(static, [0.0, 0.0, 0.1, 0.1], MONTHS, seed=3)
    p = tmp_path_factory.mktemp("h") / "holdout.json"
    p.write_text(json.dumps(m))
    return p, H.load_manifest(p)


def test_surrogate_round_trip_orders_quantiles_and_rejects_tampering(manifest, tmp_path):
    path, man = manifest
    rng = np.random.default_rng(2)
    d = synthetic_rows(6000, rng, man)
    p = load_profile("car_medium_bev")
    pf = pd.DataFrame([profile_features(p)] * len(d))
    pf["mass_kg"] = rng.uniform(1000, 2500, len(d))
    d = pd.concat([d, pf], axis=1)
    per_km = 0.3 + 0.0002 * d["mass_kg"] + 8 * d["mean_grade"]
    d["gen_battery_mj"] = per_km * d["length_m"] / 1000 * rng.normal(1, 0.1, len(d))
    d["family"], d["profile_id"], d["weight"] = "bev", "car_medium_bev", d["length_m"].clip(5, 500)
    gp = tmp_path / "gen.parquet"
    d.to_parquet(gp)
    gp.with_suffix(".json").write_text(json.dumps({"holdout_id": man["id"], "sha256": "x", "graph_version": "g",
                                                   "graph_enums": ENUMS}))
    out = tmp_path / "sur"
    body = M.train_surrogate(gp, path, out, families=("bev",), params={"min_data_in_leaf": 50}, max_rounds=200,
                             log=lambda *_: None)
    assert body["training"]["rows"]["bev"]["train"] > 0
    with pytest.raises(FileExistsError):
        M.train_surrogate(gp, path, out, families=("bev",), log=lambda *_: None)
    s = M.Surrogate.load(out)
    pr = s.predict("bev", d.iloc[:500])
    assert (pr["battery_mj_p10"] <= pr["battery_mj_p50"]).all() and (pr["battery_mj_p50"] <= pr["battery_mj_p90"]).all()
    assert np.corrcoef(pr["battery_mj_mean"], d["gen_battery_mj"].iloc[:500])[0, 1] > 0.9
    f = out / body["models"]["bev/battery_mj_mean"]["file"]
    f.write_text(f.read_text().replace("tree", "tree ", 1))
    with pytest.raises(ValueError, match="checksum"):
        M.Surrogate.load(out)
    with pytest.raises(ValueError, match="enum"):
        M.Surrogate.load(out, {"enums": {**ENUMS, "edge_surface": ["x"]}})


def test_residual_learns_the_constant_ratio_and_skips_single_vehicle_groups(manifest, tmp_path):
    path, man = manifest
    rng = np.random.default_rng(4)
    d = synthetic_rows(8000, rng, man)
    d["group"] = np.where(d["veh_id"] == 1, "bev", "ice")
    d["elapsed_s"], d["fuel_source"], d["displacement_l"] = 1000.0, 2, 1.6
    d["phys_engine_on_s"] = d["length_m"] / 10.0
    idle0, eta0 = C._template("ice")
    shaft = 0.0005 * d["length_m"]
    d["phys_fuel_mj"] = np.where(d["group"] == "ice", idle0 * 1.6 * d["phys_engine_on_s"] / 1000 + shaft / eta0, np.nan)
    d["phys_battery_mj"] = np.where(d["group"] == "bev", 0.0006 * d["length_m"], np.nan)
    d["meas_fuel_mj"] = d["phys_fuel_mj"] * 1.25
    d["meas_battery_mj"] = d["phys_battery_mj"] * 0.9
    d["match_length_m"], d["weight"] = d["length_m"], d["length_m"].clip(5, 500)
    rp = tmp_path / "real.parquet"
    d.to_parquet(rp)
    rp.with_suffix(".json").write_text(json.dumps({"holdout_id": man["id"], "sha256": "x", "graph_version": "g",
                                                   "graph_enums": ENUMS}))
    cal = {"id": "test", "warm_after_s": 240.0, "powertrains": {"petrol": [{"fit": {
        "group": "ice", "idle_fuel_kw_per_l": idle0, "eta_indicated": eta0}}]}}
    body = M.train_residual(rp, path, cal, tmp_path / "res", params={"min_data_in_leaf": 50}, log=lambda *_: None)
    assert "bev" not in body["models"]          # one vehicle: no vehicle-grouped early stopping
    r = M.Residual.load(tmp_path / "res")
    assert body["models"]["ice"]["constant_ratio_train"] == pytest.approx(1.25, rel=1e-6)
    assert np.median(r.multiplier("ice", d)) == pytest.approx(1.25, rel=0.02)


def test_gate_prefers_direct_within_budget_and_adopts_residual_only_on_significant_gain():
    def rep(sur_minus_direct, gain, vehicles=10):
        b = {"surrogate_minus_direct": {"vehicles": vehicles, "point": 0, "ci95": sur_minus_direct},
             "residual_gain_direct": {"vehicles": vehicles, "point": 0, "ci95": gain},
             "residual_gain_surrogate": {"vehicles": vehicles, "point": 0, "ci95": gain}}
        return {"ice": {"vehicle": {"_bootstrap": b}}}
    need = E.BUDGET["reference_edges"] * len(E.profile_ids()) / (E.BUDGET["cycle_s"] * E.BUDGET["cores"])
    fast = {"direct_generator_edges_per_s_core": 2 * need, "surrogate_edges_per_s_core": 10 * need}
    slow = {"direct_generator_edges_per_s_core": need / 2, "surrogate_edges_per_s_core": 10 * need}
    g = E.gate(rep([-0.01, 0.01], [0.01, 0.03]), fast)
    assert g["serving_path"]["ice"]["path"] == "direct_generator" and g["residual"]["ice"]["adopt"]
    g = E.gate(rep([-0.01, 0.01], [-0.01, 0.03]), slow)
    assert g["serving_path"]["ice"]["path"] == "surrogate" and not g["residual"]["ice"]["adopt"]
    g = E.gate(rep([0.01, 0.03], [0.01, 0.03]), slow)      # surrogate significantly worse
    assert g["serving_path"]["ice"]["path"] == "direct_generator"
    g = E.gate(rep([-0.01, 0.01], [0.01, 0.03], vehicles=2), slow)
    assert not g["residual"]["ice"]["adopt"]
    assert not g["residual"]["bev"]["adopt"]                # no evidence at all


def test_weather_from_features_reproduces_density_and_headwind():
    from ecoroute_energy.atmosphere import air_density
    from ecoroute_energy.physics import headwind
    x = pd.DataFrame({"temp_c": [-5.0, 25.0], "rho_kg_m3": [1.3, 1.1], "wind_ms": [6.0, 3.0],
                      "headwind_ms": [-4.0, 3.0], "precip_mm_h": 0.0, "snowfall_cm_h": 0.0, "solar_w_m2": 100.0})
    bearing = np.array([45.0, 300.0])
    ws = E.weather_from_features(x, bearing)
    for w, rho, h, b in zip(ws, x["rho_kg_m3"], x["headwind_ms"], bearing):
        assert air_density(w.temp_c, w.pressure_pa, w.rel_humidity) == pytest.approx(rho, rel=1e-6)
        assert float(headwind(w, b)) == pytest.approx(h, abs=1e-9)


def test_cluster_bootstrap_sign_and_nmae():
    rng = np.random.default_rng(0)
    ch = pd.DataFrame({"veh_id": np.repeat(np.arange(10), 5), "real": 10.0})
    ch["a"] = ch["real"] * rng.normal(1, 0.2, len(ch))
    ch["b"] = ch["real"] * rng.normal(1, 0.02, len(ch))
    r = E.cluster_boot(ch, "a", "b", rng, n=300)
    assert r["ci95"][0] > 0                      # b is clearly better
    assert E.nmae([11, 9], [10, 10]) == pytest.approx(0.1)
