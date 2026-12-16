"""Phase 5 tests on SYNTHETIC data: traffic descriptors, serving features, model round trip,
leakage guard and evaluation. No real place, no download."""
import json
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from ecoroute_energy.traces import holdout as H
from ecoroute_energy.traffic import descriptors as D
from ecoroute_energy.traffic.features import (FEATURES, edge_table, feature_frame, local_hour_of_week)

lgb = pytest.importorskip("lightgbm")
from ecoroute_energy.traffic import model as M  # noqa: E402
from ecoroute_energy.traffic.evaluate import evaluate  # noqa: E402

ENUMS = {"edge_highway": ["primary", "residential"], "edge_maxspeed_source": ["tagged", "default"],
         "edge_surface": ["unknown"], "node_control": ["none", "traffic_signals"],
         "turn_class": ["straight", "right", "left"]}


def tiny_arrays():
    # nodes 0-1-2 in a line plus 3 branching off node 2; edges 0: 0->1, 1: 1->2, 2: 2->3
    return {
        "edge_length_m": np.array([100.0, 50.0, 80.0]), "edge_maxspeed_kmh": np.array([36.0, 36.0, 18.0]),
        "edge_from": np.array([0, 1, 2]), "edge_to": np.array([1, 2, 3]),
        "edge_highway": np.array([0, 0, 1], np.uint8), "edge_maxspeed_source": np.zeros(3, np.uint8),
        "edge_surface": np.zeros(3, np.uint8), "edge_lanes": np.array([2.0, np.nan, 1.0]),
        "edge_oneway": np.zeros(3, np.uint8), "edge_min_radius_m": np.array([np.inf, 30.0, np.inf]),
        "edge_curvature_change": np.zeros(3), "edge_mean_grade": np.array([0.0, 0.02, -0.01]),
        "edge_grade_var": np.zeros(3), "edge_climb_up_m": np.array([0.0, 1.0, 0.0]),
        "edge_climb_down_m": np.array([0.0, 0.0, 0.8]),
        "node_lat": np.zeros(4), "node_control": np.array([0, 0, 1, 0], np.uint8),
        "turn_in_edge": np.array([0, 1], np.int32), "turn_out_edge": np.array([1, 2], np.int32),
        "turn_class": np.array([0, 2], np.uint8),
    }


def trav(edge, pos, t_in, t_out, speeds, length, veh=1, trip=1, seg=0):
    return {"veh_id": veh, "trip": trip, "segment": seg, "edge": edge, "route_pos": pos,
            "t_entry_utc": t_in, "t_exit_utc": t_out, "duration_s": t_out - t_in,
            "match_length_m": length, "speed_1hz": speeds,
            "speed_t0_utc": float(np.ceil(t_in)) if speeds else np.nan}


def test_stop_spanning_an_edge_boundary_counts_once_and_ke_is_continuous():
    # edge 0: 10 m/s then braking to 0 at t=12; edge 1 starts while stopped, then accelerates
    rows = [trav(0, 0, 0.5, 12.5, [10] * 9 + [6, 2, 0], 100.0),
            trav(1, 1, 12.5, 20.5, [0, 0, 0, 3, 6, 8, 9, 9], 50.0)]
    d = D.descriptors(pd.DataFrame(rows), tiny_arrays())
    assert list(d["stops"]) == [1, 0]
    assert list(d["idle_s"]) == [1, 3]
    assert d["chain"].nunique() == 1
    assert d.loc[0, "turn_out"] == 0 and np.isnan(d.loc[1, "turn_out"])  # straight 0->1; chain end
    # edge 1 gains 81 (m/s)^2 from 0 to 9; edge 0 gains nothing (only decelerates after sample 0)
    assert d.loc[1, "pke_per_m"] == pytest.approx(81 / 50.0)
    assert d.loc[0, "pke_per_m"] == 0.0
    assert d.loc[0, "pace_ratio"] == pytest.approx(12.0 * 10 / 100.0)


def test_creeping_queue_flicker_is_one_stop():
    flicker = [5, 3, 0.28, 0.56, 0.28, 0.56, 0.28, 1.0, 0.28, 2.5, 0.0]
    d = D.descriptors(pd.DataFrame([trav(0, 0, 0.5, 11.5, flicker, 100.0)]), tiny_arrays())
    assert d.loc[0, "stops"] == 2  # first stop at 0.28 m/s, second only after reaching 2.5 m/s


def test_chain_breaks_when_times_do_not_touch_and_dwell_is_dropped():
    rows = [trav(0, 0, 0.5, 10.5, [10] * 10, 100.0), trav(1, 1, 30.5, 35.5, [10] * 5, 50.0),
            trav(2, 0, 100.5, 500.5, [0.0] * 400, 80.0, trip=2)]
    d = D.descriptors(pd.DataFrame(rows), tiny_arrays())
    assert len(d) == 2 and d["chain"].nunique() == 2      # dwell row (400 s idle) removed
    assert np.isnan(d.loc[0, "turn_out"])                 # next traversal not continuous
    assert d.loc[1, "stops"] == 0 and d.loc[0, "stops"] == 0


def test_left_turn_lookup_and_spread():
    rows = [trav(1, 0, 0.5, 6.5, [10, 8, 6, 4, 6, 8], 50.0), trav(2, 1, 6.5, 14.5, [8] * 8, 80.0)]
    d = D.descriptors(pd.DataFrame(rows), tiny_arrays())
    assert d.loc[0, "turn_out"] == 2  # left
    v = np.array([10, 8, 6, 4, 6, 8.0])
    assert d.loc[0, "speed_spread"] == pytest.approx(v.std() / 10.0)
    assert d.loc[1, "speed_spread"] == pytest.approx(0.0)


def test_edge_features_and_frame():
    e = edge_table(tiny_arrays())
    assert list(e["deg_out_to"]) == [1, 1, 0] and list(e["control_to"]) == [0, 1, 0]
    assert e.loc[0, "min_radius_m"] == 10_000.0 and e.loc[1, "climb_up_per_m"] == pytest.approx(0.02)
    x = feature_frame(e, [2, 0], [np.nan, 0], [24 * 5 + 3, 10], pd.DataFrame({"temp_c": [1.0, 2.0]}))
    assert list(x.columns) == list(FEATURES)
    assert list(x["weekend"]) == [1.0, 0.0] and list(x["hour_of_day"]) == [3.0, 10.0]
    assert x["precip_mm_h"].isna().all()


def test_local_hour_of_week_matches_zoneinfo_at_random_worldwide_points():
    from timezonefinder import TimezoneFinder
    rng = np.random.default_rng(20261216)
    lat, lon = rng.uniform(-55, 70, 40), rng.uniform(-180, 180, 40)
    t = 1_780_000_000.0
    got = local_hour_of_week(lat, lon, t, grid_deg=1e-6)
    tf = TimezoneFinder()
    for a, o, g in zip(lat, lon, got):
        name = tf.timezone_at(lng=o, lat=a)
        if name is None:
            continue  # open sea: nautical fallback
        local = datetime.fromtimestamp(t, tz=timezone.utc).astimezone(ZoneInfo(name))
        assert g == local.weekday() * 24 + local.hour


# --- model -----------------------------------------------------------------------------------

def synthetic_dataset(tmp_path, n=8000, seed=0):
    """Pace depends on the end-node signal and the hour; vehicles 1..30 over one synthetic extent."""
    rng = np.random.default_rng(seed)
    static = pd.DataFrame({"powertrain": ["ICE"] * 20 + ["HEV"] * 10}, index=pd.Index(range(1, 31), name="veh_id"))
    bbox = [10.0, 20.0, 10.05, 20.05]
    man = H.create_manifest(static, bbox, [f"2020-{m:02d}" for m in range(1, 9)], seed=1)
    df = pd.DataFrame({
        "highway": rng.integers(0, 2, n).astype(float), "maxspeed_source": 0.0, "surface": 0.0,
        "control_to": rng.integers(0, 2, n).astype(float), "control_from": 0.0,
        "turn_out": rng.integers(0, 3, n).astype(float), "maxspeed_kmh": 50.0, "lanes": np.nan,
        "oneway": 0.0, "length_m": rng.uniform(20, 300, n), "min_radius_m": 10_000.0,
        "curvature_change": 0.0, "mean_grade": 0.0, "grade_var": 0.0, "climb_up_per_m": 0.0,
        "climb_down_per_m": 0.0, "deg_out_to": 2.0, "deg_in_to": 2.0, "deg_out_from": 2.0,
        "hour_of_week": rng.integers(0, 168, n).astype(float), "temp_c": 10.0, "precip_mm_h": 0.0,
        "snowfall_cm_h": 0.0, "wind_ms": 2.0,
    })
    df["hour_of_day"] = df["hour_of_week"] % 24
    df["weekend"] = (df["hour_of_week"] >= 120).astype(float)
    peak = df["hour_of_day"].between(7, 9)
    base = 1.0 + 1.5 * df["control_to"] + 0.8 * peak
    df["pace_ratio"] = base * rng.lognormal(0, 0.25, n)
    df["stops"] = rng.poisson(0.3 * df["control_to"])
    df["idle_s"] = df["stops"] * rng.uniform(5, 30, n)
    df["pke_per_m"] = 0.2 + 0.5 * df["control_to"] + rng.exponential(0.1, n)
    df["speed_spread"] = 0.05 * base + rng.normal(0, 0.01, n)
    df["veh_id"] = rng.integers(1, 31, n)
    df["month"] = rng.choice(man["all_months"], n)
    df["mid_lat"], df["mid_lon"] = rng.uniform(10.0, 10.05, n), rng.uniform(20.0, 20.05, n)
    df["split"] = H.split_of(man, df["veh_id"], df["month"], df["mid_lat"], df["mid_lon"])
    df["chain"] = np.arange(n) // 10
    df["match_length_m"] = df["length_m"]
    df["duration_s"] = df["length_m"] / (50 / 3.6) * df["pace_ratio"]
    df["weight"] = df["length_m"].clip(5, 500)
    path = tmp_path / "dataset.parquet"
    df.to_parquet(path, index=False)
    path.with_suffix(".json").write_text(json.dumps({"holdout_id": man["id"], "graph_enums": ENUMS,
                                                     "graph_version": "synthetic", "sha256": "0" * 64}))
    hp = tmp_path / "holdout.json"
    hp.write_text(json.dumps(man))
    return path, hp, df


@pytest.fixture(scope="module")
def trained(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("traffic")
    path, hp, df = synthetic_dataset(tmp)
    man = M.train(path, hp, tmp / "model", max_rounds=60, threads=2, log=lambda *_: None,
                  params={"min_data_in_leaf": 50, "learning_rate": 0.1})
    return tmp, path, hp, df, man


def test_train_writes_immutable_checksummed_model_and_predicts_ordered_quantiles(trained):
    tmp, path, hp, df, man = trained
    assert set(man["models"]) == {f"{t}_{s}" for t in D.TARGETS for s in M.STATS}
    with pytest.raises(FileExistsError):
        M.train(path, hp, tmp / "model", max_rounds=5)
    model = M.LearnedTraffic.load(tmp / "model", {"enums": ENUMS})
    x = df[list(FEATURES)].iloc[:500]
    p = model.predict(x)
    assert list(p.columns) == M.output_columns()
    for t in D.TARGETS:
        assert (p[f"{t}_p10"] <= p[f"{t}_p50"]).all() and (p[f"{t}_p50"] <= p[f"{t}_p90"]).all()
    assert (p[[c for c in p if c.startswith(("stops", "idle"))]] >= 0).all().all()
    free = x["length_m"] / (50 / 3.6)
    assert np.allclose(p["time_s_mean"], free * p["pace_ratio_mean"])
    # the signal effect is learned
    sig = p["pace_ratio_mean"][x["control_to"].to_numpy() == 1].mean()
    nosig = p["pace_ratio_mean"][x["control_to"].to_numpy() == 0].mean()
    assert sig > nosig + 1.0


def test_load_rejects_tampered_model_and_other_enums(trained, tmp_path):
    import shutil
    tmp = trained[0]
    with pytest.raises(ValueError, match="enum"):
        M.LearnedTraffic.load(tmp / "model", {"enums": {**ENUMS, "turn_class": ["left", "right", "straight"]}})
    bad = tmp_path / "bad"
    shutil.copytree(tmp / "model", bad)
    f = bad / "stops_mean.txt"
    f.write_text(f.read_text() + "\n")
    with pytest.raises(ValueError, match="checksum"):
        M.LearnedTraffic.load(bad)


def test_training_never_sees_holdout_rows_and_checks_manifest(trained, tmp_path):
    tmp, path, hp, df, man = trained
    assert man["training"]["rows_train"] + man["training"]["rows_early_stopping"] == int((df["split"] == "train").sum())
    other = json.loads(hp.read_text()) | {"id": "different"}
    hp2 = tmp_path / "other.json"
    hp2.write_text(json.dumps(other))
    with pytest.raises(ValueError, match="holdout"):
        M.train(path, hp2, tmp_path / "m2", max_rounds=5)


def test_baselines_and_evaluation_report(trained, tmp_path):
    tmp, path, hp, df, man = trained
    x = df[list(FEATURES)].iloc[:50]
    ff = M.FreeFlowTraffic().predict(x)
    assert (ff["pace_ratio_mean"] == 1.0).all() and (ff["stops_p90"] == 0).all()
    ca = M.ClassAverageTraffic(man["class_baseline"]).predict(x)
    assert ca["pace_ratio_mean"].nunique() <= 2
    r = evaluate(path, tmp / "model", tmp_path / "eval")
    assert (tmp_path / "eval" / "MODEL_CARD.md").read_text().startswith("# Traffic-state model card")
    allh = r["splits"]["all_holdout"]["providers"]
    learned, base = allh["learned"]["targets"]["pace_ratio"], allh["class_average"]["targets"]["pace_ratio"]
    assert learned["mae"] < base["mae"]
    assert 0.6 < learned["coverage_p10_p90"] < 0.95
    assert allh["learned"]["chain_time"]["abs_rel_err_median"] < allh["free_flow"]["chain_time"]["abs_rel_err_median"]
    assert abs(allh["learned"]["time_total_bias"]) < 0.1 < abs(allh["free_flow"]["time_total_bias"])
