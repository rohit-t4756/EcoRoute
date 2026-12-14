"""Elevation sources. All return metres above the DEM's vertical datum, NaN where no data."""
from __future__ import annotations

import hashlib
import math
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np
import rasterio


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class _Raster:
    def __init__(self, path: Path):
        with rasterio.open(path) as ds:
            if ds.crs is None or ds.crs.to_epsg() != 4326:
                raise ValueError(f"{path}: DEM must be in EPSG:4326, got {ds.crs}")
            band = ds.read(1, masked=True)
            self.z = band.astype("float64").filled(np.nan)
            t = ds.transform
            if t.b != 0 or t.d != 0:
                raise ValueError(f"{path}: rotated rasters are not supported")
            self.x0, self.dx, self.y0, self.dy = t.c, t.a, t.f, t.e
            self.bounds = ds.bounds
        self.path = path

    def sample(self, lon, lat, out):
        b = self.bounds
        inside = (lon >= b.left) & (lon <= b.right) & (lat >= b.bottom) & (lat <= b.top) & np.isnan(out)
        if not inside.any():
            return
        h, w = self.z.shape
        # bilinear between pixel centres; clamped at the raster edge
        col = np.clip((lon[inside] - self.x0) / self.dx - 0.5, 0, w - 1)
        row = np.clip((lat[inside] - self.y0) / self.dy - 0.5, 0, h - 1)
        c0 = np.minimum(np.floor(col).astype(int), max(w - 2, 0))
        r0 = np.minimum(np.floor(row).astype(int), max(h - 2, 0))
        c1, r1 = np.minimum(c0 + 1, w - 1), np.minimum(r0 + 1, h - 1)
        fc, fr = col - c0, row - r0
        z = self.z
        out[inside] = ((z[r0, c0] * (1 - fc) + z[r0, c1] * fc) * (1 - fr)
                       + (z[r1, c0] * (1 - fc) + z[r1, c1] * fc) * fr)


class RasterDem:
    """One or more local GeoTIFFs in EPSG:4326."""

    def __init__(self, paths, source: str = "local GeoTIFF"):
        self.paths = [Path(p) for p in paths]
        self.source = source
        self._rasters = None

    def _load(self):
        if self._rasters is None:
            self._rasters = [_Raster(p) for p in self.paths]
        return self._rasters

    def sample(self, lon, lat) -> np.ndarray:
        lon, lat = np.asarray(lon, float), np.asarray(lat, float)
        out = np.full(lon.shape, np.nan)
        for r in self._load():
            r.sample(lon, lat, out)
        return out

    def describe(self) -> dict:
        return {
            "source": self.source,
            "tiles": [{"name": p.name, "sha256": sha256_file(p)} for p in self.paths],
            "vertical_datum": "as provided by the source",
        }


COPERNICUS_URL = "https://copernicus-dem-30m.s3.amazonaws.com/{name}/{name}.tif"


def copernicus_tile_name(lat_floor: int, lon_floor: int) -> str:
    ns = f"N{lat_floor:02d}" if lat_floor >= 0 else f"S{-lat_floor:02d}"
    ew = f"E{lon_floor:03d}" if lon_floor >= 0 else f"W{-lon_floor:03d}"
    return f"Copernicus_DSM_COG_10_{ns}_00_{ew}_00_DEM"


class CopernicusGlo30(RasterDem):
    """Copernicus DEM GLO-30 1x1 degree COG tiles, cached in ``cache_dir``.

    Tiles that don't exist (open ocean) are recorded as missing; points there get NaN.
    """

    def __init__(self, cache_dir, download: bool = True, url: str = COPERNICUS_URL, timeout: float = 120):
        super().__init__([], source="Copernicus DEM GLO-30 (EGM2008 heights)")
        self.cache = Path(cache_dir)
        self.download = download
        self.url = url
        self.timeout = timeout
        self.missing: list[str] = []

    def prepare(self, lon, lat) -> None:
        keys = {(math.floor(a), math.floor(o)) for a, o in zip(np.ravel(lat), np.ravel(lon))}
        self.cache.mkdir(parents=True, exist_ok=True)
        for la, lo in sorted(keys):
            name = copernicus_tile_name(la, lo)
            path = self.cache / f"{name}.tif"
            marker = self.cache / f"{name}.missing"
            if path in self.paths or name in self.missing:
                continue
            if path.exists():
                self.paths.append(path)
            elif marker.exists():
                self.missing.append(name)
            elif not self.download:
                raise FileNotFoundError(f"DEM tile {name} not in cache {self.cache} and downloads are off")
            else:
                try:
                    tmp = path.with_suffix(".part")
                    with urllib.request.urlopen(self.url.format(name=name), timeout=self.timeout) as r, open(tmp, "wb") as f:
                        while chunk := r.read(1 << 20):
                            f.write(chunk)
                    tmp.rename(path)
                    self.paths.append(path)
                except urllib.error.HTTPError as e:
                    if e.code not in (403, 404):  # the public bucket answers 403/404 for absent tiles
                        raise
                    marker.write_text(f"HTTP {e.code}\n")
                    self.missing.append(name)
        self._rasters = None

    def sample(self, lon, lat) -> np.ndarray:
        self.prepare(lon, lat)
        return super().sample(lon, lat)

    def describe(self) -> dict:
        d = super().describe()
        d["missing_tiles"] = sorted(set(self.missing))
        d["url_template"] = self.url
        return d
