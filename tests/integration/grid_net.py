"""SYNTHETIC offline network for the Phase 9 integration test: a 7 x 7 street grid written as OSM
XML, plus a DEM GeoTIFF. It is placed at an arbitrary anchor in the open sea (negative latitude and
longitude, so the negative-coordinate code paths run); it is not a real place.

Local layout in metres (x east, y north), grid node (i, j) at (300 i, 300 j), i, j = 0..6:
  perimeter       primary, 80 km/h; the east side (i = 6) is a trunk at 100 km/h over a hill
  middle row/col  (j = 3 / i = 3) secondary, 50 km/h, traffic signals where it meets row/col 1, 3, 5
  everything else residential, 30 km/h
  one-way         row j = 1 eastbound, row j = 5 westbound (residential)
  restriction     no_left_turn at (3, 3): arriving eastbound from (2, 3), north to (3, 4) is forbidden
  DEM             z = 300 + 0.01 y + 45 exp(-((x - 1800)^2 + (y - 900)^2) / (2 * 350^2)):
                  a 45 m hill straddling the fast east side

The trade-off is built in: the perimeter is fast but costs more energy (speed, the hill), the
grid is slow, flat and turn-heavy.
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np

ORIGIN = (-123.4, -41.7)  # lon, lat: open sea, arbitrary
R_EARTH = 6_371_008.8
N, S = 7, 300.0
HILL = (1800.0, 900.0, 350.0, 45.0)  # x, y, sigma, height


def to_lonlat(x: float, y: float) -> tuple[float, float]:
    k = math.radians(1.0) * R_EARTH
    return ORIGIN[0] + x / (k * math.cos(math.radians(ORIGIN[1]))), ORIGIN[1] + y / k


def to_latlon(x: float, y: float) -> list[float]:
    lon, lat = to_lonlat(x, y)
    return [lat, lon]


def elevation(x, y):
    hx, hy, sg, h = HILL
    return 300.0 + 0.01 * y + h * np.exp(-((x - hx) ** 2 + (y - hy) ** 2) / (2 * sg ** 2))


def nid(i: int, j: int) -> int:
    return 1 + i * N + j


SIGNALS = {(3, 1), (3, 3), (3, 5), (1, 3), (5, 3)}


def _segments():
    """(way id, from node, to node, tags) for every grid segment, one way per segment."""
    wid = 1000
    for j in range(N):
        for i in range(N - 1):  # horizontal (i, j) -> (i + 1, j)
            if j in (0, N - 1):
                tags = {"highway": "primary", "maxspeed": "80"}
            elif j == 3:
                tags = {"highway": "secondary", "maxspeed": "50"}
            else:
                tags = {"highway": "residential", "maxspeed": "30"}
            a, b = nid(i, j), nid(i + 1, j)
            if j == 1:
                tags |= {"oneway": "yes"}
            elif j == 5:
                tags |= {"oneway": "yes"}
                a, b = b, a
            wid += 1
            yield wid, a, b, tags
    for i in range(N):
        for j in range(N - 1):  # vertical (i, j) -> (i, j + 1)
            if i == N - 1:
                tags = {"highway": "trunk", "maxspeed": "100"}
            elif i == 0:
                tags = {"highway": "primary", "maxspeed": "80"}
            elif i == 3:
                tags = {"highway": "secondary", "maxspeed": "50"}
            else:
                tags = {"highway": "residential", "maxspeed": "30"}
            wid += 1
            yield wid, nid(i, j), nid(i, j + 1), tags


def _way_between(a: int, b: int) -> int:
    for wid, f, t, _ in _segments():
        if {f, t} == {a, b}:
            return wid
    raise KeyError((a, b))


def restrictions():
    """(relation id, kind, from way, via node, to way)."""
    return [(9001, "no_left_turn", _way_between(nid(2, 3), nid(3, 3)), nid(3, 3), _way_between(nid(3, 3), nid(3, 4)))]


def write_osm(path: Path) -> Path:
    lines = ['<?xml version="1.0" encoding="UTF-8"?>', '<osm version="0.6" generator="ecoroute-integration-fixture">']
    for i in range(N):
        for j in range(N):
            lon, lat = to_lonlat(i * S, j * S)
            tag = '<tag k="highway" v="traffic_signals"/>' if (i, j) in SIGNALS else ""
            lines.append(f'<node id="{nid(i, j)}" version="1" lat="{lat:.9f}" lon="{lon:.9f}">{tag}</node>')
    for wid, a, b, tags in _segments():
        body = f'<nd ref="{a}"/><nd ref="{b}"/>' + "".join(f'<tag k="{k}" v="{v}"/>' for k, v in tags.items())
        lines.append(f'<way id="{wid}" version="1">{body}</way>')
    for rid, kind, frm, via, to in restrictions():
        lines.append(
            f'<relation id="{rid}" version="1"><member type="way" ref="{frm}" role="from"/>'
            f'<member type="node" ref="{via}" role="via"/><member type="way" ref="{to}" role="to"/>'
            f'<tag k="type" v="restriction"/><tag k="restriction" v="{kind}"/></relation>')
    lines.append("</osm>")
    path.write_text("\n".join(lines) + "\n")
    return path


def write_dem(path: Path) -> Path:
    import rasterio
    from rasterio.transform import from_origin

    res = 1 / 3600  # ~30 m, like GLO-30
    k = math.radians(1.0) * R_EARTH
    margin = 0.01
    west = ORIGIN[0] - margin
    north = ORIGIN[1] + (N - 1) * S / k + margin
    east = ORIGIN[0] + (N - 1) * S / (k * math.cos(math.radians(ORIGIN[1]))) + margin
    south = ORIGIN[1] - margin
    w, h = int(math.ceil((east - west) / res)), int(math.ceil((north - south) / res))
    lon_c = west + (np.arange(w) + 0.5) * res
    lat_c = north - (np.arange(h) + 0.5) * res
    x = (lon_c - ORIGIN[0]) * k * math.cos(math.radians(ORIGIN[1]))
    y = (lat_c - ORIGIN[1]) * k
    z = elevation(x[None, :], y[:, None]).astype("float32")
    with rasterio.open(path, "w", driver="GTiff", width=w, height=h, count=1, dtype="float32",
                       crs="EPSG:4326", transform=from_origin(west, north, res, res), nodata=-9999) as ds:
        ds.write(z, 1)
    return path
