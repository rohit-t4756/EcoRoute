"""SYNTHETIC offline fixture: a small road network with known geometry, written as
OSM XML, plus a planar DEM GeoTIFF. It is placed at an arbitrary location; it is
not a real place.

Local layout in metres (x east, y north), origin at ORIGIN:

    F(100,300)  arc r=100 m centred (200,300)
          \\
           D(200,200) ---- E(400,200)
           |  (crossing at (200,100))  ^ oneway C->E
    A(0,0)-B(200,0)----C(400,0) -> I(600,0)  (oneway sink, dropped)
           signals at B          island G-H at (1000..1100, 1000) dropped

DEM: z = 100 + 0.05 * y (5 % up towards north), so B->D climbs 10 m.
W1 = A-B and W12 = B-C (split at B, as OSM requires for a restriction's via node).
Restriction: no_left_turn from W1 (A->B) via B to W2 (north).
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np

ORIGIN = (10.0, 20.0)  # lon, lat: arbitrary synthetic anchor
SLOPE = 0.05
Z0 = 100.0
R_EARTH = 6_371_008.8


def to_lonlat(x, y):
    k = math.radians(1.0) * R_EARTH
    return ORIGIN[0] + x / (k * math.cos(math.radians(ORIGIN[1]))), ORIGIN[1] + y / k


NODES = {
    1: (0, 0), 2: (200, 0), 3: (400, 0), 4: (200, 200), 5: (400, 200),
    6: (200, 100), 9: (600, 0), 10: (1000, 1000), 11: (1100, 1000),
    20: (0, 50), 21: (50, 50),
}
NODE_TAGS = {2: {"highway": "traffic_signals"}, 6: {"highway": "crossing"}}

# arc nodes 100..129 from D (angle -90 deg) clockwise round to F (angle 180 deg)
ARC = []
for i, deg in enumerate(np.linspace(-90, -180, 31)[1:]):
    nid = 100 + i
    NODES[nid] = (200 + 100 * math.cos(math.radians(deg)), 300 + 100 * math.sin(math.radians(deg)))
    ARC.append(nid)
F_NODE = ARC[-1]

WAYS = {
    1: ([1, 2], {"highway": "primary", "maxspeed": "50", "lanes": "4", "surface": "asphalt"}),
    12: ([2, 3], {"highway": "primary", "maxspeed": "50", "lanes": "4", "surface": "asphalt"}),
    2: ([2, 6, 4], {"highway": "residential"}),
    3: ([3, 5], {"highway": "secondary", "oneway": "yes", "maxspeed": "30 mph"}),
    4: ([5, 4], {"highway": "residential", "maxspeed": "XX:urban"}),
    5: ([4] + ARC, {"highway": "tertiary", "surface": "gravel"}),
    6: ([10, 11], {"highway": "residential"}),
    7: ([3, 9], {"highway": "primary", "oneway": "yes"}),
    8: ([20, 21], {"highway": "footway"}),
    9: ([1, 20], {"highway": "service", "access": "private"}),
}
RESTRICTIONS = {500: ("no_left_turn", 1, 2, 2)}  # kind, from way, via node, to way


def write_osm(path: Path) -> Path:
    lines = ['<?xml version="1.0" encoding="UTF-8"?>', '<osm version="0.6" generator="ecoroute-test-fixture">']
    for nid in sorted(NODES):
        lon, lat = to_lonlat(*NODES[nid])
        tags = NODE_TAGS.get(nid, {})
        body = "".join(f'<tag k="{k}" v="{v}"/>' for k, v in tags.items())
        lines.append(f'<node id="{nid}" version="1" lat="{lat:.9f}" lon="{lon:.9f}">{body}</node>')
    for wid, (nds, tags) in WAYS.items():
        body = "".join(f'<nd ref="{n}"/>' for n in nds) + "".join(f'<tag k="{k}" v="{v}"/>' for k, v in tags.items())
        lines.append(f'<way id="{wid}" version="1">{body}</way>')
    for rid, (kind, frm, via, to) in RESTRICTIONS.items():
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
    west, north = ORIGIN[0] - 0.01, ORIGIN[1] + 0.02
    w, h = int(0.03 / res), int(0.03 / res)
    lon_c = west + (np.arange(w) + 0.5) * res
    lat_c = north - (np.arange(h) + 0.5) * res
    k = math.radians(1.0) * R_EARTH
    y = (lat_c - ORIGIN[1]) * k
    z = np.repeat((Z0 + SLOPE * y)[:, None], w, axis=1).astype("float32")
    del lon_c
    with rasterio.open(path, "w", driver="GTiff", width=w, height=h, count=1, dtype="float32",
                       crs="EPSG:4326", transform=from_origin(west, north, res, res), nodata=-9999) as ds:
        ds.write(z, 1)
    return path
