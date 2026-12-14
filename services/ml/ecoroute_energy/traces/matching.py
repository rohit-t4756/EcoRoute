"""HMM map matching of GPS fixes to directed graph edges (Viterbi), after Newson & Krumm,
"Hidden Markov Map Matching Through Noise and Sparseness", ACM SIGSPATIAL 2009.

Emission: Gaussian in the distance to the edge, plus a heading term that separates the two
directed edges of a two-way road. Transition: exponential in |route distance - reference distance| (vehicle odometer when
available, else straight
distance|, with route distance from a bounded Dijkstra on the node graph. A step with no
feasible transition breaks the chain and matching restarts. sigma/beta and the heading
spread are ASSUMPTIONS (tuning values), recorded with the output.
"""
from __future__ import annotations

import heapq
import math
from dataclasses import dataclass, field
from functools import lru_cache

import numpy as np
from scipy.spatial import cKDTree

EARTH_R = 6_371_008.8


@dataclass(frozen=True)
class MatchParams:
    sigma_m: float = 10.0          # GPS position noise
    beta_m: float = 20.0           # transition: tolerance of route vs straight distance
    heading_sigma_deg: float = 45.0
    heading_min_move_m: float = 8.0  # heading is only used when the vehicle moved this far
    radius_m: float = 40.0         # candidate search radius
    max_candidates: int = 8
    max_speed_ms: float = 60.0
    densify_m: float = 10.0
    stationary_m: float = 3.0      # consecutive fixes closer than this are merged


class GraphIndex:
    """Spatial index and shortest paths over an ecoroute.graph/1 snapshot."""

    def __init__(self, arrays: dict, params: MatchParams = MatchParams()):
        self.p = params
        self.a = arrays
        lon, lat = arrays["geom_lon"], arrays["geom_lat"]
        self.lon0, self.lat0 = float(lon.mean()), float(lat.mean())
        self.kx = math.radians(1) * EARTH_R * math.cos(math.radians(self.lat0))
        self.ky = math.radians(1) * EARTH_R
        gx, gy = self.to_xy(lon, lat)
        off = arrays["edge_geom_offset"]
        m = len(arrays["edge_from"])
        self.m = m
        self.length = np.zeros(m)
        pts_x, pts_y, pts_e, pts_s, pts_b = [], [], [], [], []
        self.geom = []
        for e in range(m):
            x, y = gx[off[e]:off[e + 1]], gy[off[e]:off[e + 1]]
            seg = np.hypot(np.diff(x), np.diff(y))
            cum = np.r_[0.0, np.cumsum(seg)]
            self.length[e] = cum[-1]
            self.geom.append((x, y, cum))
            n = max(1, int(math.ceil(cum[-1] / params.densify_m)))
            s = np.linspace(0, cum[-1], n + 1)
            k = np.clip(np.searchsorted(cum, s, side="right") - 1, 0, len(seg) - 1)
            bearing = np.degrees(np.arctan2(np.diff(x), np.diff(y))) % 360
            pts_x.append(np.interp(s, cum, x)); pts_y.append(np.interp(s, cum, y))
            pts_e.append(np.full(len(s), e)); pts_s.append(s); pts_b.append(bearing[k])
        self.pt_e = np.concatenate(pts_e)
        self.pt_s = np.concatenate(pts_s)
        self.pt_b = np.concatenate(pts_b)
        self.tree = cKDTree(np.c_[np.concatenate(pts_x), np.concatenate(pts_y)])
        self.frm, self.to = arrays["edge_from"], arrays["edge_to"]
        self.out = [[] for _ in range(len(arrays["node_osm_id"]))]
        for e in range(m):
            self.out[int(self.frm[e])].append(e)

    def to_xy(self, lon, lat):
        return (np.asarray(lon) - self.lon0) * self.kx, (np.asarray(lat) - self.lat0) * self.ky

    def project(self, e: int, x: float, y: float) -> tuple[float, float, float]:
        """(distance, offset along edge, edge bearing there) of point x,y on edge e."""
        gx, gy, cum = self.geom[e]
        ax, ay, bx, by = gx[:-1], gy[:-1], gx[1:], gy[1:]
        dx, dy = bx - ax, by - ay
        L2 = dx * dx + dy * dy
        u = np.clip(np.where(L2 > 0, ((x - ax) * dx + (y - ay) * dy) / np.where(L2 > 0, L2, 1), 0), 0, 1)
        px, py = ax + u * dx, ay + u * dy
        d = np.hypot(px - x, py - y)
        k = int(np.argmin(d))
        return float(d[k]), float(cum[k] + u[k] * math.sqrt(L2[k])), math.degrees(math.atan2(dx[k], dy[k])) % 360

    def candidates(self, x: float, y: float) -> list[tuple[int, float, float, float]]:
        idx = self.tree.query_ball_point([x, y], self.p.radius_m)
        edges = np.unique(self.pt_e[idx]) if idx else []
        cands = [(int(e), *self.project(int(e), x, y)) for e in edges]
        cands.sort(key=lambda c: c[1])
        return [(e, s, d, b) for e, d, s, b in cands[: self.p.max_candidates]]

    @lru_cache(maxsize=50_000)
    def paths_from(self, node: int, limit: float) -> tuple[dict, dict]:
        """Bounded Dijkstra on edges: node -> (dist to reachable nodes, predecessor edge)."""
        dist, pred = {node: 0.0}, {}
        heap = [(0.0, node)]
        while heap:
            d, u = heapq.heappop(heap)
            if d > dist.get(u, math.inf):
                continue
            for e in self.out[u]:
                v = int(self.to[e])
                nd = d + self.length[e]
                if nd <= limit and nd < dist.get(v, math.inf):
                    dist[v], pred[v] = nd, e
                    heapq.heappush(heap, (nd, v))
        return dist, pred

    def edge_path(self, node_a: int, node_b: int, limit: float) -> list[int]:
        dist, pred = self.paths_from(node_a, limit)
        path, v = [], node_b
        while v != node_a:
            e = pred[v]
            path.append(e)
            v = int(self.frm[e])
        return path[::-1]


def _bucket(limit: float) -> float:
    """Round search limits up so cached Dijkstra trees are reused."""
    return float(250 * math.ceil(limit / 250))


@dataclass
class MatchedChain:
    fix_index: np.ndarray          # indices (into the trip's 1 Hz samples) of the matched fixes
    route: list[int]               # directed edges in travel order
    route_start: np.ndarray        # route coordinate where each route edge starts (m)
    fix_s: np.ndarray              # route coordinate of each matched fix (m)
    route_length: np.ndarray       # matched (projected) length of each route edge (m)
    log_prob: float
    params: dict = field(default_factory=dict)


def odometer(speed_ms: np.ndarray) -> np.ndarray:
    """Cumulative distance (m) at each 1 Hz sample from the vehicle speed (trapezoid; NaN speed -> NaN onward)."""
    v = np.asarray(speed_ms, float)
    return np.r_[0.0, np.cumsum((v[:-1] + v[1:]) / 2)]


def match(index: GraphIndex, lon: np.ndarray, lat: np.ndarray, sample_idx: np.ndarray,
          odo: np.ndarray | None = None) -> list[MatchedChain]:
    """Match fixes (lon/lat at 1 Hz sample indices sample_idx) to chains of directed edges.

    odo: optional cumulative vehicle-speed distance per 1 Hz sample (see odometer()). Where it
    is finite, the transition compares the route distance with the distance the vehicle says
    it drove between the fixes instead of the straight-line distance, which rejects detours
    that the sparse fixes alone can't rule out."""
    p = index.p
    x, y = index.to_xy(lon, lat)
    # merge stationary fixes
    keep = [0]
    for i in range(1, len(x)):
        if math.hypot(x[i] - x[keep[-1]], y[i] - y[keep[-1]]) >= p.stationary_m:
            keep.append(i)
    x, y, t = x[keep], y[keep], np.asarray(sample_idx)[keep]
    n = len(x)
    heading = [None] * n
    for i in range(n):
        a, b = max(0, i - 1), min(n - 1, i + 1)
        if math.hypot(x[b] - x[a], y[b] - y[a]) >= p.heading_min_move_m:
            heading[i] = math.degrees(math.atan2(x[b] - x[a], y[b] - y[a])) % 360
    cands = [index.candidates(x[i], y[i]) for i in range(n)]

    def emission(i, c):
        e, s, d, b = c
        lp = -0.5 * (d / p.sigma_m) ** 2
        if heading[i] is not None:
            dh = abs((b - heading[i] + 180) % 360 - 180)
            lp += -0.5 * (dh / p.heading_sigma_deg) ** 2
        return lp

    def route_distance(c1, c2, gc):
        e1, s1, _, _ = c1
        e2, s2, _, _ = c2
        if e1 == e2 and s2 >= s1 - 5.0:
            return max(0.0, s2 - s1)
        limit = _bucket(2 * gc + 200)
        dist, _ = index.paths_from(int(index.to[e1]), limit)
        mid = dist.get(int(index.frm[e2]))
        if mid is None:
            return None
        return index.length[e1] - s1 + mid + s2

    chains, i = [], 0
    while i < n:
        while i < n and not cands[i]:
            i += 1
        if i >= n:
            break
        start = i
        score = [np.array([emission(i, c) for c in cands[i]])]
        back = [np.full(len(cands[i]), -1)]
        j = i + 1
        while j < n:
            if not cands[j]:
                break
            gc = math.hypot(x[j] - x[j - 1], y[j] - y[j - 1])
            ref = gc
            if odo is not None:
                d_odo = float(odo[t[j]] - odo[t[j - 1]])
                if np.isfinite(d_odo):
                    ref = d_odo
            dt = max(1.0, float(t[j] - t[j - 1]))
            prev = score[-1]
            cur = np.full(len(cands[j]), -np.inf)
            bp = np.full(len(cands[j]), -1)
            for b, cb in enumerate(cands[j]):
                em = emission(j, cb)
                for a, ca in enumerate(cands[j - 1]):
                    if not np.isfinite(prev[a]):
                        continue
                    r = route_distance(ca, cb, max(gc, ref))
                    if r is None or r / dt > p.max_speed_ms:
                        continue
                    v = prev[a] - abs(r - ref) / p.beta_m + em
                    if v > cur[b]:
                        cur[b], bp[b] = v, a
            if not np.isfinite(cur).any():
                break  # HMM break: no feasible transition
            score.append(cur)
            back.append(bp)
            j += 1
        end = j  # fixes start..end-1 form a chain
        if end - start >= 2:
            chains.append(_backtrack(index, cands, score, back, start, end, t, p))
        i = end if end > start else start + 1
    return chains


def _backtrack(index, cands, score, back, start, end, t, p) -> MatchedChain:
    k = int(np.argmax(score[-1]))
    picks = [k]
    for step in range(len(score) - 1, 0, -1):
        k = int(back[step][k])
        picks.append(k)
    picks = picks[::-1]
    chosen = [cands[start + s][k] for s, k in enumerate(picks)]
    route = [chosen[0][0]]
    fix_pos = [(0, chosen[0][1])]  # (route index, offset)
    for c_prev, c in zip(chosen[:-1], chosen[1:]):
        e1, s1 = c_prev[0], c_prev[1]
        e2, s2 = c[0], c[1]
        if not (e1 == e2 and s2 >= s1 - 5.0):
            node_a, node_b = int(index.to[e1]), int(index.frm[e2])
            limit = 250.0  # the Viterbi step proved node_b reachable; widen until found
            while node_b not in index.paths_from(node_a, limit)[0]:
                limit *= 2
            route.extend(index.edge_path(node_a, node_b, limit))
            route.append(e2)
        fix_pos.append((len(route) - 1, max(s2, fix_pos[-1][1]) if e1 == e2 and len(route) - 1 == fix_pos[-1][0] else s2))
    lengths = index.length[route]
    route_start = np.r_[0.0, np.cumsum(lengths)[:-1]]
    fix_s = np.array([route_start[r] + s for r, s in fix_pos])
    fix_s = np.maximum.accumulate(fix_s)
    return MatchedChain(np.asarray(t[start:end]), route, route_start, fix_s, lengths, float(np.max(score[-1])),
                        {k: getattr(p, k) for k in p.__dataclass_fields__})
