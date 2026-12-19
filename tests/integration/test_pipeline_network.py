"""Phase 9 integration test, network variant (marked `network`): the same pipeline and the same
reference checks on real road networks at seeded-random locales worldwide (the graph builder's
Phase 2 locale draw: one ~1 km box per 60-degree longitude band), with Copernicus GLO-30 elevation
and LIVE Open-Meteo weather. Traffic and energy are still the test doubles of pipeline.py, so no
trained model is needed.

Run with:  pytest -m network tests/integration
Env: ECOROUTE_TEST_SEED, ECOROUTE_NETWORK_LOCALES, ECOROUTE_DATA_DIR, ECOROUTE_OVERPASS_URL (as in
services/engine/graph_builder/tests/test_network.py), ECOROUTE_ROUTE_BIN.
"""
from __future__ import annotations

import random
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pytest

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1] / "services" / "engine" / "graph_builder" / "tests"))
import test_network as GN  # noqa: E402  (graph builder's locale draw and Overpass fetch)
from pipeline import (ENGINE_BIN, EngineProcess, PhysicsSurrogate, Reference, TurnAwareTraffic,  # noqa: E402
                      check_constraint, check_eco, check_extremes, check_reevaluation, check_spectrum)

pytestmark = [pytest.mark.network,
              pytest.mark.skipif(not ENGINE_BIN.exists(), reason=f"engine binary not built: {ENGINE_BIN}")]

PROFILES = ["car_medium_petrol", "car_medium_bev"]
TRIPS_PER_LOCALE = 4


def _graph(bbox, index, work: Path) -> Path:
    """Fetch the box and build the snapshot with the CLI; move the box (same band) while it has too few roads."""
    rng = random.Random(GN.SEED * 100 + index)
    for attempt in range(4):
        osm, out = work / f"box{attempt}.osm", work / f"graph{attempt}"
        GN._fetch_box(bbox, osm)
        r = subprocess.run([sys.executable, "-m", "ecoroute_graph", "build", "--osm", str(osm),
                            "--dem-cache", str(GN.DATA / "dem-cache"), "--out", str(out)], capture_output=True, text=True)
        if r.returncode == 0:
            from ecoroute_graph import read_snapshot
            if read_snapshot(out)[0]["counts"]["edges"] >= 20:  # as the graph builder network test
                return out
        elif "no drivable roads" not in r.stderr:
            raise AssertionError(r.stderr)
        s, w, n, e = bbox
        dx, dy = rng.uniform(-0.03, 0.03), rng.uniform(-0.03, 0.03)
        bbox = (s + dy, w + dx, n + dy, e + dx)
    pytest.fail(f"no road network found near {bbox}")


@pytest.mark.parametrize("index", range(GN.N))
def test_pipeline_at_a_random_worldwide_locale(index, tmp_path):
    from ecoroute_energy.daemon import run as R, snapshot as S, weather as W
    from ecoroute_graph import read_snapshot

    band, bbox = list(GN._locales())[index]
    graph_dir = _graph(bbox, index, tmp_path)
    graph = read_snapshot(graph_dir)
    meta, A = graph
    traffic = TurnAwareTraffic(meta["enums"])
    energy_dir = tmp_path / "energy"
    R.run_once(graph_dir, energy_dir, traffic=traffic, surrogate=PhysicsSurrogate(PROFILES, traffic, meta["enums"]),
               at=time.time(), profiles=PROFILES, weather_provider=W.open_meteo, log=lambda *_: None)
    energy = S.read(energy_dir)
    assert energy[0]["weather"]["fallback"] is False, energy[0]["weather"]
    print(f"locale {index}: band {band}, bbox {bbox}, counts {meta['counts']}, weather {energy[0]['weather']['source']}")

    rng = np.random.default_rng(GN.SEED * 1000 + index)
    long_edges = np.flatnonzero(A["edge_length_m"] >= 30)
    f, t = A["edge_from"].astype(np.int64), A["edge_to"].astype(np.int64)

    def mid(e):
        return [float((A["node_lat"][f[e]] + A["node_lat"][t[e]]) / 2), float((A["node_lon"][f[e]] + A["node_lon"][t[e]]) / 2)]

    engine = EngineProcess({"include_edges": True, "threads": 2, "cache_dir": str(tmp_path / "cch")}, tmp_path)
    try:
        v = engine.ok("prepare", graph=str(graph_dir), energy=str(energy_dir))["version"]
        engine.ok("activate", version=v)
        eco_cfg = engine.ok("health")["config"]["eco"]
        refs = {pid: Reference(graph, energy, pid) for pid in PROFILES}
        routed = 0
        for k in range(TRIPS_PER_LOCALE):
            a, b = rng.choice(long_edges, 2, replace=False)
            for pid in PROFILES:
                for p in (0.3, 0.7):
                    out = engine("route", **{"from": mid(a), "to": mid(b), "profile": pid, "p": p, "cold_start": False})
                    if not out["ok"]:  # e.g. a restriction-locked corner; the graph test checks connectivity
                        assert out["error"]["kind"] == "bad_request", out
                        continue
                    res, ctx = out["result"], (index, k, pid, p)
                    routed += 1
                    evs = check_reevaluation(refs[pid], res, ctx)
                    check_spectrum(refs[pid], res, evs, p, ctx)
                    check_extremes(refs[pid], res, evs, ctx)
                    check_eco(refs[pid], res, evs, eco_cfg, ctx)
                    assert res["profile"]["validation_status"], ctx
                    assert not any("clamped" in w for w in res["warnings"]), (ctx, res["warnings"])
                out = engine("route", **{"from": mid(a), "to": mid(b), "profile": pid, "max_time_increase": 0.1,
                                         "cold_start": False})
                if out["ok"]:
                    check_constraint(refs[pid], out["result"], 0.1, (index, k, pid, "constraint"))
        assert routed >= TRIPS_PER_LOCALE * len(PROFILES), f"only {routed} routes found"
    finally:
        engine.close()
