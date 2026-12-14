"""Per-segment geometry: length, resampling, bearings, curvature and grade.

Positions use a local equirectangular projection anchored at the segment's
first vertex. Over a single road segment (metres to a few km) its distance
error is far below the DEM's ~30 m resolution.
"""
from __future__ import annotations

import math

import numpy as np

EARTH_RADIUS_M = 6_371_008.8  # IUGG mean radius
BEARING_PROBE_M = 20.0        # bearings use the first/last 20 m, not the first vertex pair


def to_local(lon, lat, lon0: float, lat0: float):
    k = math.radians(1.0) * EARTH_RADIUS_M
    return (np.asarray(lon) - lon0) * k * math.cos(math.radians(lat0)), (np.asarray(lat) - lat0) * k


def from_local(x, y, lon0: float, lat0: float):
    k = math.radians(1.0) * EARTH_RADIUS_M
    return lon0 + np.asarray(x) / (k * math.cos(math.radians(lat0))), lat0 + np.asarray(y) / k


def haversine_m(lon1, lat1, lon2, lat2):
    lon1, lat1, lon2, lat2 = map(np.radians, (lon1, lat1, lon2, lat2))
    a = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    return 2 * EARTH_RADIUS_M * np.arcsin(np.sqrt(np.minimum(a, 1.0)))


def _interp(x, y, cum, s):
    return np.interp(s, cum, x), np.interp(s, cum, y)


def bearing_deg(dx, dy) -> float:
    return math.degrees(math.atan2(dx, dy)) % 360.0


class Segment:
    """Geometry of one undirected way segment, in its forward direction."""

    def __init__(self, lon: np.ndarray, lat: np.ndarray, step_m: float):
        self.lon0, self.lat0 = float(lon[0]), float(lat[0])
        x, y = to_local(lon, lat, self.lon0, self.lat0)
        cum = np.concatenate(([0.0], np.cumsum(haversine_m(lon[:-1], lat[:-1], lon[1:], lat[1:]))))
        self.length = float(cum[-1])
        if self.length <= 0:
            raise ValueError("zero-length segment")
        # positions are interpolated by haversine arc length, so s is in true metres
        n = math.ceil(self.length / step_m)
        if len(lon) > 2:
            n = max(n, 2)  # at least one interior point so a bend is visible
        n = max(n, 1)
        self.s = np.linspace(0.0, self.length, n + 1)
        self.x, self.y = _interp(x, y, cum, self.s)
        self.lon, self.lat = from_local(self.x, self.y, self.lon0, self.lat0)
        self._x, self._y, self._cum = x, y, cum
        self.step = step_m

    def bearings(self) -> tuple[float, float]:
        probe = min(BEARING_PROBE_M, self.length)
        x0, y0 = self._x[0], self._y[0]
        x1, y1 = _interp(self._x, self._y, self._cum, probe)
        xe, ye = self._x[-1], self._y[-1]
        xb, yb = _interp(self._x, self._y, self._cum, self.length - probe)
        return bearing_deg(x1 - x0, y1 - y0), bearing_deg(xe - xb, ye - yb)

    def curvature(self) -> tuple[float, float]:
        """(minimum radius in m, inf if straight; curvature-change rate in 1/m^2).

        Uses the OSM vertices themselves, thinned to about one per step: they are
        the measured shape, while points interpolated along chords sit inside the
        curve and bias the radius low.
        """
        cum, step = self._cum, self.step
        keep = [0]
        for i in range(1, len(cum) - 1):
            if cum[i] - cum[keep[-1]] >= step:
                keep.append(i)
        if len(keep) > 1 and cum[-1] - cum[keep[-1]] < step / 2:
            keep[-1] = len(cum) - 1
        else:
            keep.append(len(cum) - 1)
        if len(keep) < 3:
            if len(cum) < 3:
                return math.inf, 0.0
            keep = [0, int(np.searchsorted(cum, cum[-1] / 2)), len(cum) - 1]  # short bent segment
            keep[1] = min(max(keep[1], 1), len(cum) - 2)
        x, y = self._x[keep], self._y[keep]
        ax, ay, bx, by, cx, cy = x[:-2], y[:-2], x[1:-1], y[1:-1], x[2:], y[2:]
        a = np.hypot(bx - cx, by - cy)
        b = np.hypot(ax - cx, ay - cy)
        c = np.hypot(ax - bx, ay - by)
        cross = np.abs((bx - ax) * (cy - ay) - (by - ay) * (cx - ax))  # = 2 * triangle area
        with np.errstate(divide="ignore", invalid="ignore"):
            kappa = np.where(a * b * c > 0, 2.0 * cross / (a * b * c), 0.0)
        kappa[kappa < 1e-6] = 0.0  # below 1e-6 1/m (R > 1000 km) is numerical noise
        kmax = float(kappa.max())
        radius = 1.0 / kmax if kmax > 0 else math.inf
        change = float(np.abs(np.diff(np.concatenate(([0.0], kappa, [0.0])))).sum() / self.length)
        return radius, change


def grade_features(s: np.ndarray, z: np.ndarray) -> tuple[float, float, float, float]:
    """(climb_up_m, climb_down_m, mean_grade, grade_variance) from a smoothed profile.

    The interior is smoothed with a 3-point moving average; endpoints stay at the
    node elevations so climbs add up consistently along a path.
    """
    if np.isnan(z).any():
        return (math.nan,) * 4
    zs = z.astype(float).copy()
    if len(z) > 2:
        zs[1:-1] = (z[:-2] + z[1:-1] + z[2:]) / 3.0
    dz = np.diff(zs)
    ds = np.diff(s)
    length = float(s[-1] - s[0])
    g = dz / ds
    mean = float((zs[-1] - zs[0]) / length)
    var = float(np.sum(ds * (g - mean) ** 2) / length)
    return float(dz[dz > 0].sum()), float(-dz[dz < 0].sum()), mean, var
