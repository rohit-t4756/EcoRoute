"""Hourly historical weather from the Open-Meteo archive API (CC BY 4.0 data), on a coarse
grid over an extent, cached on disk, joined to traversals by nearest grid point and hour.

Wind is at 10 m (above the vehicle); no height correction is applied.
"""
from __future__ import annotations

import json
import math
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd

ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
VARIABLES = ("temperature_2m", "relative_humidity_2m", "precipitation", "snowfall", "surface_pressure",
             "wind_speed_10m", "wind_direction_10m", "shortwave_radiation")


def grid_points(bbox_swne, spacing_deg: float = 0.1) -> list[tuple[float, float]]:
    s, w, n, e = bbox_swne
    lats = np.arange(math.floor(s / spacing_deg) * spacing_deg, n + spacing_deg, spacing_deg)
    lons = np.arange(math.floor(w / spacing_deg) * spacing_deg, e + spacing_deg, spacing_deg)
    return [(round(float(a), 4), round(float(o), 4)) for a in lats for o in lons]


def fetch_point(lat: float, lon: float, start: str, end: str, cache_dir, url: str = ARCHIVE_URL) -> pd.DataFrame:
    cache = Path(cache_dir) / f"openmeteo_{lat:.4f}_{lon:.4f}_{start}_{end}.json"
    if not cache.exists():
        q = urllib.parse.urlencode({"latitude": lat, "longitude": lon, "start_date": start, "end_date": end,
                                    "hourly": ",".join(VARIABLES), "wind_speed_unit": "ms", "timezone": "GMT"})
        req = urllib.request.Request(f"{url}?{q}", headers={"User-Agent": "ecoroute-energy"})
        for attempt in range(4):
            try:
                with urllib.request.urlopen(req, timeout=120) as r:
                    payload = r.read()
                break
            except urllib.error.HTTPError as e:
                if e.code not in (429, 502, 503, 504) or attempt == 3:
                    raise
                time.sleep(30 * (attempt + 1))
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_bytes(payload)
    data = json.loads(cache.read_text())
    h = data["hourly"]
    df = pd.DataFrame({k: h[k] for k in VARIABLES})
    # resolution-independent (pandas 3 parses to microseconds, pandas 2 to nanoseconds)
    df["hour_utc"] = (pd.to_datetime(h["time"], utc=True) - pd.Timestamp(0, tz="UTC")) // pd.Timedelta(seconds=1)
    df["lat"], df["lon"] = lat, lon
    return df


class WeatherTable:
    """Hourly weather at grid points; lookup by nearest point and the hour containing t."""

    def __init__(self, frames: list[pd.DataFrame]):
        df = pd.concat(frames, ignore_index=True)
        self.points = df[["lat", "lon"]].drop_duplicates().to_numpy()
        self.by_point = {(r[0], r[1]): g.set_index("hour_utc").sort_index()
                         for r, g in df.groupby(["lat", "lon"])}

    @classmethod
    def for_extent(cls, bbox_swne, start: str, end: str, cache_dir, spacing_deg=0.1):
        return cls([fetch_point(a, o, start, end, cache_dir) for a, o in grid_points(bbox_swne, spacing_deg)])

    def lookup(self, lat, lon, t_utc) -> pd.DataFrame:
        lat, lon, t = np.asarray(lat, float), np.asarray(lon, float), np.asarray(t_utc, float)
        d = (self.points[None, :, 0] - lat[:, None]) ** 2 + \
            ((self.points[None, :, 1] - lon[:, None]) * np.cos(np.radians(lat[:, None]))) ** 2
        nearest = d.argmin(axis=1)
        hour = (np.floor(t / 3600) * 3600).astype(np.int64)
        out = pd.DataFrame(index=range(len(lat)), columns=list(VARIABLES), dtype=float)
        for k in np.unique(nearest):
            rows = np.flatnonzero(nearest == k)
            table = self.by_point[tuple(self.points[k])]
            vals = table.reindex(hour[rows])[list(VARIABLES)].to_numpy(float)
            out.iloc[rows] = vals
        return out
