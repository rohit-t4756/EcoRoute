import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import fixture_net  # noqa: E402

from ecoroute_graph import build_graph, build_snapshot  # noqa: E402
from ecoroute_graph.dem import RasterDem  # noqa: E402


@pytest.fixture(scope="session")
def fixture_files(tmp_path_factory):
    d = tmp_path_factory.mktemp("fixture")
    return fixture_net.write_osm(d / "net.osm"), fixture_net.write_dem(d / "dem.tif")


@pytest.fixture(scope="session")
def built(fixture_files):
    osm, dem = fixture_files
    return build_graph(osm, RasterDem([dem]))


@pytest.fixture(scope="session")
def snapshot_dir(fixture_files, tmp_path_factory):
    osm, dem = fixture_files
    out = tmp_path_factory.mktemp("snap") / "graph"
    build_snapshot(osm, RasterDem([dem]), out)
    return out
