import numpy as np
import pytest

import fixture_net as F
from ecoroute_graph.dem import CopernicusGlo30, RasterDem, copernicus_tile_name


def test_bilinear_is_exact_on_a_plane(fixture_files):
    _, dem = fixture_files
    d = RasterDem([dem])
    x = np.array([0, 50, 333, 120.5]); y = np.array([0, 77, 210, 299.9])
    lon, lat = F.to_lonlat(x, y)
    np.testing.assert_allclose(d.sample(lon, lat), F.Z0 + F.SLOPE * y, atol=0.01)
    assert np.isnan(d.sample(np.array([50.0]), np.array([50.0]))).all()


@pytest.mark.parametrize("lat,lon,name", [
    (45, 7, "Copernicus_DSM_COG_10_N45_00_E007_00_DEM"),
    (-1, -1, "Copernicus_DSM_COG_10_S01_00_W001_00_DEM"),
    (0, -180, "Copernicus_DSM_COG_10_N00_00_W180_00_DEM"),
    (-34, 151, "Copernicus_DSM_COG_10_S34_00_E151_00_DEM"),
])
def test_tile_names(lat, lon, name):
    assert copernicus_tile_name(lat, lon) == name


def test_cache_offline_behaviour(tmp_path, fixture_files):
    import shutil
    _, dem = fixture_files
    tile = copernicus_tile_name(20, 10)
    shutil.copy(dem, tmp_path / f"{tile}.tif")
    (tmp_path / f"{copernicus_tile_name(20, 11)}.missing").write_text("HTTP 404\n")
    c = CopernicusGlo30(tmp_path, download=False)
    z = c.sample(np.array([10.0001, 11.5]), np.array([20.0001, 20.5]))
    assert np.isfinite(z[0]) and np.isnan(z[1])
    assert c.describe()["missing_tiles"] == [copernicus_tile_name(20, 11)]
    with pytest.raises(FileNotFoundError):
        c.sample(np.array([12.5]), np.array([20.5]))
