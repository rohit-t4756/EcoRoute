"""Network tests (marked): seeded-random locales worldwide.

Run with:  pytest -m network services/engine/graph_builder/tests
Env: ECOROUTE_TEST_SEED (default 20261214), ECOROUTE_NETWORK_LOCALES (default 3),
     ECOROUTE_DATA_DIR (default <repo>/data, gitignored) for the DEM and city caches.

Locales: seeded draw of distinct 60-degree longitude bands, then a seeded city
(OSM place=city) in each band, then a seeded ~1 km box near it. A box with too
few roads is redrawn. Uses the public Overpass API (fair use: one city list,
cached, plus one small query per box) and Copernicus GLO-30 tiles.
"""
from __future__ import annotations

import json
import os
import random
import time
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np
import pytest
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components

from ecoroute_graph import build_graph
from ecoroute_graph.dem import CopernicusGlo30

pytestmark = pytest.mark.network

OVERPASS = os.environ.get("ECOROUTE_OVERPASS_URL", "https://overpass-api.de/api/interpreter")
REPO = Path(__file__).resolve().parents[4]
DATA = Path(os.environ.get("ECOROUTE_DATA_DIR", REPO / "data"))
SEED = int(os.environ.get("ECOROUTE_TEST_SEED", "20261214"))
N = min(int(os.environ.get("ECOROUTE_NETWORK_LOCALES", "3")), 6)  # one per longitude band
BOX_DEG = 0.01


def _overpass(query: str, timeout: int = 200) -> bytes:
    body = urllib.parse.urlencode({"data": query}).encode()
    req = urllib.request.Request(OVERPASS, data=body, headers={"User-Agent": "ecoroute-graph-tests"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code not in (429, 502, 503, 504) or attempt == 3:
                raise
            time.sleep(30 * (attempt + 1))
    raise RuntimeError("unreachable")


def _cities() -> list[tuple[float, float]]:
    cache = DATA / "test-cache" / "osm_place_city.json"
    if not cache.exists():
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_bytes(_overpass('[out:json][timeout:180];node["place"="city"];out skel qt;'))
    els = json.loads(cache.read_text())["elements"]
    return sorted((e["lon"], e["lat"]) for e in els)


def _locales():
    rng = random.Random(SEED)
    cities = _cities()
    bands = rng.sample(range(6), k=min(N, 6))
    for band in bands:
        lo = -180 + 60 * band
        pool = [c for c in cities if lo <= c[0] < lo + 60]
        lon, lat = rng.choice(pool)
        lon += rng.uniform(-0.02, 0.02)
        lat += rng.uniform(-0.02, 0.02)
        yield band, (lat - BOX_DEG / 2, lon - BOX_DEG / 2, lat + BOX_DEG / 2, lon + BOX_DEG / 2)


def _fetch_box(bbox, path: Path) -> None:
    s, w, n, e = bbox
    q = (f'[out:xml][timeout:90];(way["highway"]({s},{w},{n},{e});)->.w;'
         f'(.w;.w>;rel(bw.w)["type"="restriction"];);out body;')
    path.write_bytes(_overpass(q, timeout=120))


@pytest.mark.parametrize("index", range(N))
def test_random_worldwide_locale(index, tmp_path):
    band, bbox = list(_locales())[index]
    rng = random.Random(SEED * 100 + index)
    osm = tmp_path / "box.osm"
    for attempt in range(4):
        _fetch_box(bbox, osm)
        try:
            arrays, meta = build_graph(osm, CopernicusGlo30(DATA / "dem-cache"))
            if meta["counts"]["edges"] >= 20:
                break
        except ValueError as e:
            if "no drivable roads" not in str(e):
                raise
        s, w, n, e = bbox  # too few roads: move the box, same band
        dx, dy = rng.uniform(-0.03, 0.03), rng.uniform(-0.03, 0.03)
        bbox = (s + dy, w + dx, n + dy, e + dx)
    else:
        pytest.fail(f"no road network found near {bbox}")
    print(f"locale {index}: band {band}, bbox {bbox}, counts {meta['counts']}")

    n_nodes = meta["counts"]["nodes"]
    adj = csr_matrix((np.ones(meta["counts"]["edges"]), (arrays["edge_from"], arrays["edge_to"])),
                     shape=(n_nodes, n_nodes))
    assert connected_components(adj, directed=True, connection="strong")[0] == 1
    assert meta["elevation_coverage"] == 1.0
    assert np.isfinite(arrays["node_elevation_m"]).all()
    assert (arrays["node_elevation_m"] > -450).all() and (arrays["node_elevation_m"] < 9000).all()
    grade = np.abs(arrays["edge_mean_grade"])
    length = arrays["edge_length_m"]
    long_edges = length >= 50  # short edges amplify DEM noise
    if long_edges.any():
        assert np.median(grade[long_edges]) < 0.08
        assert np.quantile(grade[long_edges], 0.99) < 0.6
    assert (length > 0).all()
    assert (arrays["edge_min_radius_m"] > 0.5).all()
    assert np.all(arrays["edge_to"][arrays["turn_in_edge"]] == arrays["edge_from"][arrays["turn_out_edge"]])
