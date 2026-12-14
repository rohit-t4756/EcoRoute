"""OSM extract + DEM -> graph arrays (nodes, directed edges, turns)."""
from __future__ import annotations

import hashlib
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components

from . import tags as T
from .geo import Segment, grade_features
from .osm import read_osm
from .snapshot import write_snapshot

TURN_CLASSES = ("straight", "right", "left", "sharp_right", "sharp_left", "u_turn")


@dataclass
class _Seg:
    way: int            # index into data.ways
    node_ids: list[int]
    coords: list[tuple[float, float]]


def _split_ways(data):
    usage = Counter()
    for w in data.ways:
        usage.update(w.node_ids)
    split = {n for n, c in usage.items() if c > 1} | set(data.node_control)
    segs = []
    for wi, w in enumerate(data.ways):
        start = 0
        for i in range(1, len(w.node_ids)):
            if i == len(w.node_ids) - 1 or w.node_ids[i] in split:
                segs.append(_Seg(wi, w.node_ids[start:i + 1], w.coords[start:i + 1]))
                start = i
    return segs


def _direction_attrs(w, forward: bool, defaults):
    specific = w.maxspeed_fwd if forward else w.maxspeed_bwd
    speed, source = specific if specific and specific[0] is not None else w.maxspeed
    if speed is None:
        speed = defaults[w.hw]
    if w.oneway:
        lanes = w.lanes
    else:
        lanes = (w.lanes_fwd if forward else w.lanes_bwd) or (w.lanes / 2 if w.lanes else None)
    return speed, source, lanes


def _turn_class(angle: float, is_reverse: bool) -> int:
    if is_reverse:
        return 5
    a = abs(angle)
    if a <= 30:
        return 0
    if a <= 150:
        return 1 if angle > 0 else 2
    return 3 if angle > 0 else 4


def build_graph(osm_path, dem, *, step_m: float = 15.0, maxspeed_defaults=None,
                require_full_elevation: bool = True):
    """Return (arrays, meta) for a snapshot. ``dem`` has .sample(lon, lat) and .describe()."""
    if not 10.0 <= step_m <= 20.0:
        raise ValueError("step_m must be within 10-20 m")
    defaults = T.load_maxspeed_defaults(maxspeed_defaults)
    data = read_osm(osm_path)
    segs = _split_ways(data)
    stats = Counter()

    # --- geometry per undirected segment (dropping zero-length ones) ---
    geoms = []
    kept = []
    for sg in segs:
        lon = np.array([c[0] for c in sg.coords])
        lat = np.array([c[1] for c in sg.coords])
        try:
            geoms.append(Segment(lon, lat, step_m))
            kept.append(sg)
        except ValueError:
            stats["zero_length_segments_dropped"] += 1
    segs = kept

    # --- directed edges ---
    e_seg, e_fwd = [], []
    for si, sg in enumerate(segs):
        ow = data.ways[sg.way].oneway
        if ow in (0, 1):
            e_seg.append(si); e_fwd.append(True)
        if ow in (0, -1):
            e_seg.append(si); e_fwd.append(False)
    e_seg = np.array(e_seg, dtype=np.int64)
    e_fwd = np.array(e_fwd, dtype=bool)
    head = np.array([segs[s].node_ids[0] for s in e_seg], dtype=np.int64)
    tail = np.array([segs[s].node_ids[-1] for s in e_seg], dtype=np.int64)
    src = np.where(e_fwd, head, tail)
    dst = np.where(e_fwd, tail, head)

    # --- largest strongly connected component (turn restrictions not considered here) ---
    osm_ids, inv = np.unique(np.concatenate([src, dst]), return_inverse=True)
    u, v = inv[:len(src)], inv[len(src):]
    n = len(osm_ids)
    if n == 0:
        raise ValueError("no drivable roads in the extract")
    adj = csr_matrix((np.ones(len(u)), (u, v)), shape=(n, n))
    ncomp, label = connected_components(adj, directed=True, connection="strong")
    big = np.bincount(label).argmax()
    keep_node = label == big
    keep_edge = keep_node[u] & keep_node[v] & (u != v)
    stats["nodes_dropped_outside_largest_scc"] = int((~keep_node).sum())
    stats["edges_dropped_outside_largest_scc"] = int((~keep_edge).sum())
    stats["strong_components"] = int(ncomp)

    node_osm = osm_ids[keep_node]
    new_index = np.full(n, -1, dtype=np.int64)
    new_index[keep_node] = np.arange(keep_node.sum())
    e_seg, e_fwd = e_seg[keep_edge], e_fwd[keep_edge]
    e_from = new_index[u[keep_edge]].astype(np.int32)
    e_to = new_index[v[keep_edge]].astype(np.int32)
    m = len(e_seg)

    # --- node coordinates and controls ---
    coord_of = {}
    for sg in segs:
        coord_of[sg.node_ids[0]] = sg.coords[0]
        coord_of[sg.node_ids[-1]] = sg.coords[-1]
    node_lon = np.array([coord_of[i][0] for i in node_osm])
    node_lat = np.array([coord_of[i][1] for i in node_osm])
    node_control = np.array([data.node_control.get(int(i), 0) for i in node_osm], dtype=np.uint8)

    # --- elevation: one DEM call for nodes plus every resampled point ---
    used = np.unique(e_seg)
    pts_lon = [node_lon] + [geoms[s].lon[1:-1] for s in used]
    pts_lat = [node_lat] + [geoms[s].lat[1:-1] for s in used]
    z_all = dem.sample(np.concatenate(pts_lon), np.concatenate(pts_lat))
    node_z = z_all[:len(node_osm)]
    coverage = float(np.isfinite(node_z).mean())
    if require_full_elevation and coverage < 1.0:
        raise ValueError(f"DEM covers only {coverage:.1%} of nodes; pass --allow-missing-elevation to keep going")
    seg_interior, off = {}, len(node_osm)
    for s in used:
        k = len(geoms[s].lon) - 2
        seg_interior[s] = z_all[off:off + k]
        off += k
    z_by_osm = dict(zip(node_osm.tolist(), node_z.tolist()))

    # --- per-segment features (forward direction) ---
    seg_feat = {}
    for s in used:
        g, sg = geoms[s], segs[s]
        z = np.concatenate(([z_by_osm[sg.node_ids[0]]], seg_interior[s], [z_by_osm[sg.node_ids[-1]]]))
        up, down, grade, gvar = grade_features(g.s, z)
        b0, b1 = g.bearings()
        radius, change = g.curvature()
        seg_feat[s] = (g.length, up, down, grade, gvar, radius, change, b0, b1)

    # --- edge arrays ---
    f = np.array([seg_feat[s] for s in e_seg], dtype=np.float64).reshape(m, 9)
    fwd = e_fwd
    length = f[:, 0]
    up = np.where(fwd, f[:, 1], f[:, 2])
    down = np.where(fwd, f[:, 2], f[:, 1])
    grade = np.where(fwd, f[:, 3], -f[:, 3])
    b_start = np.where(fwd, f[:, 7], (f[:, 8] + 180.0) % 360.0)
    b_end = np.where(fwd, f[:, 8], (f[:, 7] + 180.0) % 360.0)

    way_id = np.empty(m, np.int64)
    hw = np.empty(m, np.uint8)
    speed = np.empty(m, np.float32)
    speed_src = np.empty(m, np.uint8)
    lanes = np.empty(m, np.float32)
    oneway = np.empty(m, np.uint8)
    surface = np.empty(m, np.uint8)
    geom_off = np.zeros(m + 1, np.int64)
    glon, glat = [], []
    for i, (s, fw) in enumerate(zip(e_seg, fwd)):
        w = data.ways[segs[s].way]
        sp, ss, ln = _direction_attrs(w, bool(fw), defaults)
        way_id[i], hw[i], speed[i], speed_src[i] = w.id, T.HIGHWAY_CODE[w.hw], sp, ss
        lanes[i] = np.nan if ln is None else ln
        oneway[i] = 1 if w.oneway else 0
        surface[i] = w.surface
        c = segs[s].coords if fw else segs[s].coords[::-1]
        glon.extend(p[0] for p in c)
        glat.extend(p[1] for p in c)
        geom_off[i + 1] = len(glon)

    reverse = np.full(m, -1, np.int32)
    twin = {}
    for i, s in enumerate(e_seg):
        if s in twin:
            reverse[i], reverse[twin[s]] = twin[s], i
        else:
            twin[s] = i

    # --- turn table ---
    t_in, t_out, t_angle, t_class = [], [], [], []
    outs = defaultdict(list)
    for i in range(m):
        outs[int(e_from[i])].append(i)
    for e in range(m):
        for o in outs[int(e_to[e])]:
            angle = ((b_start[o] - b_end[e] + 540.0) % 360.0) - 180.0
            t_in.append(e); t_out.append(o); t_angle.append(angle)
            t_class.append(_turn_class(angle, reverse[e] == o))
    t_in = np.array(t_in, np.int32)
    t_out = np.array(t_out, np.int32)
    allowed = np.ones(len(t_in), np.uint8)
    pair_index = {(int(a), int(b)): k for k, (a, b) in enumerate(zip(t_in, t_out))}
    node_of = {int(o): i for i, o in enumerate(node_osm)}
    way_by_id = {w.id: w for w in data.ways}
    for r in data.restrictions:
        via = node_of.get(r.via_node)
        frm, to = way_by_id.get(r.from_way), way_by_id.get(r.to_way)
        if via is None or frm is None or to is None:
            stats["restrictions_outside_graph"] += 1
            continue
        # OSM requires from/to ways to start or end at the via node; otherwise the
        # approach is ambiguous and applying it could ban the wrong turn
        if r.via_node not in (frm.node_ids[0], frm.node_ids[-1]) or r.via_node not in (to.node_ids[0], to.node_ids[-1]):
            stats["restrictions_skipped_way_not_ending_at_via"] += 1
            continue
        ins = [e for e in np.flatnonzero(e_to == via) if way_id[e] == r.from_way]
        out_all = outs[via]
        if not ins or not any(way_id[o] == r.to_way for o in out_all):
            stats["restrictions_unmatched"] += 1
            continue
        for e in ins:
            for o in out_all:
                banned = (way_id[o] == r.to_way) if r.kind.startswith("no_") else (way_id[o] != r.to_way)
                if banned:
                    allowed[pair_index[(int(e), int(o))]] = 0
        stats["restrictions_applied"] += 1

    arrays = {
        "node_osm_id": node_osm.astype(np.int64),
        "node_lon": node_lon, "node_lat": node_lat,
        "node_elevation_m": node_z.astype(np.float32),
        "node_control": node_control,
        "edge_from": e_from, "edge_to": e_to, "edge_reverse": reverse,
        "edge_way_id": way_id, "edge_highway": hw,
        "edge_length_m": length.astype(np.float32),
        "edge_maxspeed_kmh": speed, "edge_maxspeed_source": speed_src,
        "edge_lanes": lanes, "edge_oneway": oneway, "edge_surface": surface,
        "edge_climb_up_m": up.astype(np.float32), "edge_climb_down_m": down.astype(np.float32),
        "edge_mean_grade": grade.astype(np.float32), "edge_grade_var": f[:, 4].astype(np.float32),
        "edge_min_radius_m": f[:, 5].astype(np.float32),
        "edge_curvature_change": f[:, 6].astype(np.float32),
        "edge_bearing_start_deg": b_start.astype(np.float32), "edge_bearing_end_deg": b_end.astype(np.float32),
        "edge_geom_offset": geom_off,
        "geom_lon": np.array(glon, np.float64), "geom_lat": np.array(glat, np.float64),
        "turn_in_edge": t_in, "turn_out_edge": t_out,
        "turn_angle_deg": np.array(t_angle, np.float32), "turn_class": np.array(t_class, np.uint8),
        "turn_allowed": allowed,
    }
    for k, val in data.restrictions_skipped.items():
        stats[f"restrictions_skipped_{k}"] = val

    src_path = Path(osm_path)
    meta = {
        "source": {
            "osm_file": src_path.name,
            "osm_sha256": hashlib.sha256(src_path.read_bytes()).hexdigest(),
            "osm_timestamp": data.timestamp,
            "licence": "ODbL 1.0, (c) OpenStreetMap contributors",
            "dem": dem.describe(),
        },
        "build": {
            "builder": "ecoroute_graph 0.1.0",
            "resample_step_m": step_m,
            "grade_smoothing": "3-point moving average, endpoints pinned to node elevation",
            "maxspeed_defaults_kmh": defaults,
            "maxspeed_defaults_note": "ASSUMPTION: global placeholder table, not sourced; used only without a parseable maxspeed tag",
            "connectivity": "largest strongly connected component of the node graph (turn restrictions not applied)",
        },
        "counts": {"nodes": int(len(node_osm)), "edges": int(m), "turns": int(len(t_in)),
                   "geometry_points": int(len(glon))},
        "elevation_coverage": coverage,
        "stats": dict(sorted(stats.items())),
        "enums": {
            "edge_highway": list(T.HIGHWAY_CLASSES),
            "edge_maxspeed_source": list(T.MAXSPEED_SOURCES),
            "edge_surface": list(T.SURFACE_CLASSES),
            "node_control": list(T.NODE_CONTROLS),
            "turn_class": list(TURN_CLASSES),
        },
        "conventions": {
            "turn_angle_deg": "signed, (-180, 180]; positive = clockwise (right)",
            "bearings": "degrees clockwise from north, measured over the first/last 20 m",
            "edge_mean_grade": "(z_end - z_start) / length",
            "edge_min_radius_m": "inf for straight edges",
            "edge_curvature_change": "sum |d kappa| / length, 1/m^2",
            "edge_lanes": "lanes in this direction; NaN if untagged",
            "edge_reverse": "index of the opposite-direction twin edge, -1 if none",
            "geometry": "edge i uses geom_*[edge_geom_offset[i]:edge_geom_offset[i+1]], in travel direction",
        },
    }
    return arrays, meta


def build_snapshot(osm_path, dem, out_dir, **kw) -> dict:
    arrays, meta = build_graph(osm_path, dem, **kw)
    return write_snapshot(out_dir, arrays, meta)
