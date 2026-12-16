"""Weather for one energy-snapshot cycle: a coarse grid over the graph, one hour, with a flagged
fallback.

Grid: square cells of `spacing` degrees; only cells that hold at least one edge midpoint get a
point (its cell centre). The spacing starts at `min_spacing_deg` and doubles until the occupied
cells fit `max_points`, so any extent, from a town to a continent, costs a bounded number of
requests. Every edge takes the weather of its own cell.

Open-Meteo (CC BY 4.0 data; the free API is for non-commercial use): coordinates are batched,
comma-separated, `BATCH` per GET request (300 worked and 1,000 gave HTTP 414 when checked on
2026-12-16; responses come back as a list in request order). The forecast endpoint covers about
92 days back to 16 days ahead; older hours use the archive endpoint. Values are those of the UTC
hour containing the snapshot time. Precipitation, snowfall and radiation are sums or means over the
preceding hour, as Open-Meteo defines them; wind is at 10 m without a height correction.

Fallback: if the provider fails (network, HTTP, malformed or incomplete response), every point gets
STANDARD conditions and the result is flagged, with the reason. A provider may also be a JSON file
(`from_json`), which lets something else (a test, another service) supply the weather.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone

import numpy as np
import pandas as pd

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
FORECAST_PAST_DAYS, FORECAST_AHEAD_DAYS = 85, 15   # inside the endpoint's 92 / 16 day limits
BATCH = 100
# Open-Meteo hourly variable -> (column, scale)
OPEN_METEO = {"temperature_2m": ("temp_c", 1.0), "relative_humidity_2m": ("rel_humidity", 0.01),
              "precipitation": ("precip_mm_h", 1.0), "snowfall": ("snowfall_cm_h", 1.0),
              "pressure_msl": ("pressure_msl_pa", 100.0), "wind_speed_10m": ("wind_ms", 1.0),
              "wind_direction_10m": ("wind_from_deg", 1.0), "shortwave_radiation": ("solar_w_m2", 1.0)}
COLUMNS = tuple(c for c, _ in OPEN_METEO.values())
# ASSUMPTION (fallback only): ISA sea-level standard atmosphere, dry, calm, no precipitation, night
STANDARD = {"temp_c": 15.0, "rel_humidity": 0.0, "precip_mm_h": 0.0, "snowfall_cm_h": 0.0,
            "pressure_msl_pa": 101325.0, "wind_ms": 0.0, "wind_from_deg": 0.0, "solar_w_m2": 0.0}


@dataclass
class Grid:
    spacing_deg: float
    points: np.ndarray        # (n, 2) lat, lon of occupied cell centres
    cell_of: np.ndarray       # per input location: index into points


def grid_for(lat, lon, *, max_points: int = 400, min_spacing_deg: float = 0.1) -> Grid:
    lat, lon = np.asarray(lat, float), np.asarray(lon, float)
    s = min_spacing_deg
    while True:
        keys = np.c_[np.floor(lat / s), np.floor(lon / s)].astype(np.int64)
        uniq, inv = np.unique(keys, axis=0, return_inverse=True)
        if len(uniq) <= max_points:
            break
        s *= 2
    pts = np.c_[(uniq[:, 0] + 0.5) * s, (uniq[:, 1] + 0.5) * s]
    pts[:, 1] = (pts[:, 1] + 180.0) % 360.0 - 180.0
    return Grid(s, np.round(pts, 4), inv.ravel())


@dataclass
class WeatherResult:
    values: pd.DataFrame      # one row per grid point, COLUMNS
    source: str
    hour_utc: int             # start of the hour the values describe (unix s)
    fallback: bool = False
    fallback_reason: str | None = None
    info: dict = field(default_factory=dict)

    def summary(self) -> dict:
        v = self.values
        return {"source": self.source, "hour_utc": iso(self.hour_utc), "fallback": self.fallback,
                "fallback_reason": self.fallback_reason, "points": int(len(v)),
                "missing_values": {c: int(v[c].isna().sum()) for c in COLUMNS if v[c].isna().any()},
                "ranges": {c: [float(np.nanmin(v[c])), float(np.nanmax(v[c]))] for c in COLUMNS
                           if v[c].notna().any()}, **self.info}


def iso(t: float) -> str:
    return datetime.fromtimestamp(t, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def standard(points: np.ndarray, hour_utc: int, reason: str | None = None) -> WeatherResult:
    v = pd.DataFrame({c: np.full(len(points), STANDARD[c]) for c in COLUMNS})
    return WeatherResult(v, "standard conditions (ASSUMPTION: ISA sea level, dry, calm, no precipitation, no sun)",
                         hour_utc, fallback=True, fallback_reason=reason)


def _get(url: str, params: dict, timeout: float, retries: int, opener) -> list:
    req = urllib.request.Request(f"{url}?{urllib.parse.urlencode(params)}", headers={"User-Agent": "ecoroute-energy"})
    for attempt in range(retries + 1):
        try:
            with opener(req, timeout=timeout) as r:
                data = json.loads(r.read())
            break
        except urllib.error.HTTPError as e:
            if e.code not in (429, 500, 502, 503, 504) or attempt == retries:
                raise
            time.sleep(min(60.0, 5.0 * 2 ** attempt))
        except urllib.error.URLError:
            if attempt == retries:
                raise
            time.sleep(min(60.0, 5.0 * 2 ** attempt))
    if isinstance(data, dict) and data.get("error"):
        raise ValueError(f"Open-Meteo error: {data.get('reason')}")
    return data if isinstance(data, list) else [data]


def open_meteo(points: np.ndarray, t_utc: float, *, now: float | None = None, batch: int = BATCH,
               timeout: float = 60.0, retries: int = 3, opener=urllib.request.urlopen) -> WeatherResult:
    """Values at the UTC hour containing t_utc for every point; raises on any failure."""
    hour = int(np.floor(t_utc / 3600) * 3600)
    now = time.time() if now is None else now
    h = datetime.fromtimestamp(hour, tz=timezone.utc)
    if now - FORECAST_PAST_DAYS * 86400 <= hour <= now + FORECAST_AHEAD_DAYS * 86400:
        url, span = FORECAST_URL, {"start_hour": h.strftime("%Y-%m-%dT%H:%M"), "end_hour": h.strftime("%Y-%m-%dT%H:%M")}
    elif hour < now:
        url, span = ARCHIVE_URL, {"start_date": h.strftime("%Y-%m-%d"), "end_date": h.strftime("%Y-%m-%d")}
    else:
        raise ValueError(f"{iso(hour)} is beyond the forecast horizon ({FORECAST_AHEAD_DAYS} days)")
    want = h.strftime("%Y-%m-%dT%H:%M")
    rows, requests = [], 0
    for i in range(0, len(points), batch):
        chunk = points[i:i + batch]
        params = {"latitude": ",".join(f"{a:.4f}" for a in chunk[:, 0]),
                  "longitude": ",".join(f"{o:.4f}" for o in chunk[:, 1]),
                  "hourly": ",".join(OPEN_METEO), "wind_speed_unit": "ms", "timezone": "GMT", **span}
        data = _get(url, params, timeout, retries, opener)
        requests += 1
        if len(data) != len(chunk):
            raise ValueError(f"Open-Meteo returned {len(data)} locations for {len(chunk)}")
        for loc in data:
            hourly = loc["hourly"]
            k = hourly["time"].index(want)
            rows.append({col: np.nan if hourly[var][k] is None else float(hourly[var][k]) * scale
                         for var, (col, scale) in OPEN_METEO.items()})
    values = pd.DataFrame(rows, columns=list(COLUMNS)).astype(float)
    return WeatherResult(values, f"Open-Meteo {'forecast' if url == FORECAST_URL else 'archive'} API ({url})",
                         hour, info={"requests": requests, "batch": batch})


def from_json(path, points: np.ndarray, t_utc: float) -> WeatherResult:
    """A weather file: {"hour_utc": "<ISO>" (optional), "source": "...", "points": [{"lat", "lon",
    <COLUMNS>...}]}; each grid point takes the nearest file point. Missing columns are NaN."""
    raw = json.loads(open(path).read())
    pts = pd.DataFrame(raw["points"])
    d = (points[:, None, 0] - pts["lat"].to_numpy()[None, :]) ** 2 + \
        ((points[:, None, 1] - pts["lon"].to_numpy()[None, :]) * np.cos(np.radians(points[:, None, 0]))) ** 2
    near = d.argmin(axis=1)
    values = pd.DataFrame({c: pts[c].to_numpy(float)[near] if c in pts else np.full(len(points), np.nan)
                           for c in COLUMNS})
    hour = int(np.floor(t_utc / 3600) * 3600)
    if raw.get("hour_utc"):
        hour = int(datetime.fromisoformat(raw["hour_utc"].replace("Z", "+00:00")).timestamp())
    return WeatherResult(values, f"file {path}" + (f" ({raw['source']})" if raw.get("source") else ""), hour)


def fetch(provider, points: np.ndarray, t_utc: float, log=print) -> WeatherResult:
    """Run `provider(points, t_utc)`; on any failure fall back to standard conditions, flagged."""
    hour = int(np.floor(t_utc / 3600) * 3600)
    try:
        res = provider(points, t_utc)
        if len(res.values) != len(points):
            raise ValueError(f"provider returned {len(res.values)} rows for {len(points)} points")
        return res
    except Exception as e:  # noqa: BLE001 - any provider failure means the fallback, recorded with its reason
        log(f"weather provider failed ({type(e).__name__}: {e}); using standard conditions")
        return standard(points, hour, f"{type(e).__name__}: {e}")


def hour_window(hour_utc: int) -> tuple[str, str]:
    return iso(hour_utc), iso(hour_utc + 3600)


def edge_weather(res: WeatherResult, grid: Grid, altitude_m: np.ndarray) -> dict:
    """Per-edge arrays for the models: traffic weather features plus the physical inputs
    (pressure reduced from mean sea level to the edge altitude with the ISA ratio)."""
    from ..atmosphere import pressure_from_altitude
    from ..constants import ISA_P0
    v = res.values.iloc[grid.cell_of].reset_index(drop=True)
    out = {c: v[c].to_numpy(float) for c in COLUMNS if c != "pressure_msl_pa"}
    out["pressure_pa"] = v["pressure_msl_pa"].to_numpy(float) * pressure_from_altitude(altitude_m) / ISA_P0
    return out


__all__ = ["Grid", "WeatherResult", "grid_for", "open_meteo", "from_json", "standard", "fetch", "edge_weather",
           "hour_window", "iso", "COLUMNS", "STANDARD"]
