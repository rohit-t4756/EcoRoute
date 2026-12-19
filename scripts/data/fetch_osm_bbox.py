"""Fetch drivable-road OSM data for a bounding box from the Overpass API (OSM XML).

    python scripts/data/fetch_osm_bbox.py --bbox S,W,N,E --out data/osm/area.osm [--margin 0.005]

Includes every drivable highway way, its nodes (with tags, for signals etc.) and
turn-restriction relations. Data: (c) OpenStreetMap contributors, ODbL 1.0.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

OVERPASS = os.environ.get("ECOROUTE_OVERPASS_URL", "https://overpass-api.de/api/interpreter")


# the drivable classes the graph builder reads (ecoroute_graph.tags.HIGHWAY_CLASSES)
DRIVABLE = ("^(motorway|motorway_link|trunk|trunk_link|primary|primary_link|secondary|secondary_link|"
            "tertiary|tertiary_link|unclassified|residential|living_street|service|road)$")


# modest declared limits: busy Overpass servers reject (504) queries that declare large ones;
# use --tiles to keep each query small
def query(s, w, n, e) -> str:
    return (f'[out:xml][timeout:180][maxsize:268435456];(way["highway"~"{DRIVABLE}"]({s},{w},{n},{e});)->.w;'
            f'(.w;.w>;rel(bw.w)["type"="restriction"];);out body;')


def check_response(data: bytes) -> None:
    """Overpass can answer HTTP 200 with an HTML error page or a runtime-error remark."""
    head = data[:2000].decode("utf-8", "replace")
    if "<osm" not in head or "<html" in head.lower():
        raise ValueError(f"Overpass did not return OSM XML: {head[:300]!r}")
    if "<remark>" in data[-4000:].decode("utf-8", "replace") and "runtime error" in data[-4000:].decode("utf-8", "replace"):
        raise ValueError("Overpass reported a runtime error (incomplete result)")


def fetch(s, w, n, e) -> bytes:
    body = urllib.parse.urlencode({"data": query(s, w, n, e)}).encode()
    req = urllib.request.Request(OVERPASS, data=body, headers={"User-Agent": "ecoroute-data-scripts"})
    for attempt in range(5):
        try:
            with urllib.request.urlopen(req, timeout=900) as r:
                data = r.read()
            check_response(data)
            return data
        except (urllib.error.HTTPError, ValueError) as err:
            retry = isinstance(err, ValueError) or err.code in (429, 502, 503, 504)
            if not retry or attempt == 4:
                raise
            time.sleep(30 * (attempt + 1))
    raise RuntimeError("unreachable")


def merge(parts: list[Path], out: Path) -> None:
    """Merge OSM files, keeping one copy of each object, written in id order per type."""
    import osmium
    from osmium.osm import mutable
    nodes, ways, rels = {}, {}, {}
    for part in parts:
        for o in osmium.FileProcessor(str(part)):
            tags = {t.k: t.v for t in o.tags}
            if o.is_node():
                nodes.setdefault(o.id, mutable.Node(id=o.id, version=1, location=(o.location.lon, o.location.lat), tags=tags))
            elif o.is_way():
                ways.setdefault(o.id, mutable.Way(id=o.id, version=1, nodes=[n.ref for n in o.nodes], tags=tags))
            elif o.is_relation():
                rels.setdefault(o.id, mutable.Relation(id=o.id, version=1, tags=tags,
                                                       members=[(m.type, m.ref, m.role) for m in o.members]))
    if out.exists():
        out.unlink()
    w = osmium.SimpleWriter(str(out))
    try:
        for k in sorted(nodes):
            w.add_node(nodes[k])
        for k in sorted(ways):
            w.add_way(ways[k])
        for k in sorted(rels):
            w.add_relation(rels[k])
    finally:
        w.close()


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--bbox", required=True, help="S,W,N,E in degrees")
    p.add_argument("--margin", type=float, default=0.0, help="degrees added on every side")
    p.add_argument("--out", required=True)
    p.add_argument("--tiles", type=int, default=1, help="split the box into N x N queries, then merge")
    a = p.parse_args(argv)
    s, w, n, e = (float(x) for x in a.bbox.split(","))
    s, w, n, e = s - a.margin, w - a.margin, n + a.margin, e + a.margin
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    if a.tiles <= 1:
        out.write_bytes(fetch(s, w, n, e))
    else:
        parts = []
        dy, dx = (n - s) / a.tiles, (e - w) / a.tiles
        for i in range(a.tiles):
            for j in range(a.tiles):
                part = out.with_name(f".{out.name}.tile{i}_{j}.osm")
                if not part.exists():  # resumable
                    part.write_bytes(fetch(s + i * dy, w + j * dx, s + (i + 1) * dy, w + (j + 1) * dx))
                    print(f"tile {i},{j}: {part.stat().st_size} bytes", flush=True)
                parts.append(part)
        merge(parts, out)
        for part in parts:
            part.unlink()
    data = out.read_bytes()
    meta = {"bbox_swne": [s, w, n, e], "overpass": OVERPASS, "query": query(s, w, n, e), "tiles": a.tiles,
            "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data),
            "fetched_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "licence": "ODbL 1.0"}
    out.with_suffix(out.suffix + ".json").write_text(json.dumps(meta, indent=2) + "\n")
    print(json.dumps({k: meta[k] for k in ("bbox_swne", "bytes", "sha256")}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
