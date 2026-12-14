"""Vehicle Energy Dataset (VED) reader: conversion, static data, 1 Hz trip resampling and
measured energy (Oh, LeBlanc, Peng, IEEE T-ITS 2020; Apache-2.0).

Measured energy per second (paper Algorithm 1, flagged by source):
  fuel_rate  OBD "Fuel Rate" (L/h)                      -> kg via E10 density
  maf        MAF x (1 + STFT/100 + LTFT/100) / AFR       (bank-2 trims averaged in when present)
  abs_load   MAF estimated as AbsLoad/100 x rho_air x displacement x RPM / 120
Fuel mass -> energy with the E10 net heating value (fuels.measured_e10). Battery power
is V x I at the HV terminal; VED's current is positive when charging, so discharge = -V I.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from ..atmosphere import air_density
from ..fuels import measured_e10

COLUMNS = {
    "DayNum": "day_num", "VehId": "veh_id", "Trip": "trip", "Timestamp(ms)": "t_ms",
    "Latitude[deg]": "lat", "Longitude[deg]": "lon", "Vehicle Speed[km/h]": "speed_kmh",
    "MAF[g/sec]": "maf_g_s", "Engine RPM[RPM]": "rpm", "Absolute Load[%]": "abs_load",
    "OAT[DegC]": "oat_c", "Fuel Rate[L/hr]": "fuel_rate_l_h",
    "Air Conditioning Power[kW]": "ac_kw", "Air Conditioning Power[Watts]": "ac_w",
    "Heater Power[Watts]": "heater_w", "HV Battery Current[A]": "batt_a",
    "HV Battery SOC[%]": "soc", "HV Battery Voltage[V]": "batt_v",
    "Short Term Fuel Trim Bank 1[%]": "stft1", "Short Term Fuel Trim Bank 2[%]": "stft2",
    "Long Term Fuel Trim Bank 1[%]": "ltft1", "Long Term Fuel Trim Bank 2[%]": "ltft2",
}
FUEL_SOURCES = ("none", "fuel_rate", "maf", "abs_load")
MAX_GAP_S = 5.0          # no interpolation across larger gaps in the speed signal: split there
REFERENCE_DAY = (2017, 11, 1)  # DayNum 1 = this date, 00:00 local time (VED README)


def convert(csv_dir, out_dir) -> list[Path]:
    """Weekly CSVs -> one Parquet file per vehicle (so trips spanning week files stay whole)."""
    import pyarrow as pa
    import pyarrow.parquet as pq
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    tmp = out / "_parts"
    tmp.mkdir(exist_ok=True)
    files = sorted(Path(csv_dir).rglob("*.csv"))
    if not files:
        raise FileNotFoundError(f"no CSV files under {csv_dir}")
    for i, f in enumerate(files):
        df = pd.read_csv(f).rename(columns=COLUMNS)
        missing = set(COLUMNS.values()) - set(df.columns)
        if missing:
            raise ValueError(f"{f.name}: missing columns {sorted(missing)}")
        for veh, g in df.groupby("veh_id"):
            pq.write_table(pa.Table.from_pandas(g, preserve_index=False), tmp / f"veh{veh:05d}_{i:03d}.parquet")
    written = []
    for veh in sorted({int(p.name[3:8]) for p in tmp.glob("veh*.parquet")}):
        parts = sorted(tmp.glob(f"veh{veh:05d}_*.parquet"))
        df = pd.concat([pd.read_parquet(p) for p in parts], ignore_index=True)
        df = df.sort_values(["trip", "t_ms"], kind="stable")
        path = out / f"veh{veh:05d}.parquet"
        df.to_parquet(path, index=False)
        written.append(path)
        for p in parts:
            p.unlink()
    tmp.rmdir()
    return written


_DISP = re.compile(r"(\d+(?:\.\d+)?)\s*L", re.I)


def load_static(raw_dir) -> pd.DataFrame:
    import openpyxl
    rows = []
    for name in ("VED_Static_Data_ICE&HEV.xlsx", "VED_Static_Data_PHEV&EV.xlsx"):
        ws = openpyxl.load_workbook(Path(raw_dir) / name, read_only=True).worksheets[0]
        it = ws.iter_rows(values_only=True)
        header = [str(h) for h in next(it)]
        for r in it:
            if r[0] is None:
                continue
            d = dict(zip(header, r))
            engine = str(d.get("Engine Configuration & Displacement") or "")
            m = _DISP.search(engine)
            weight = d.get("Generalized_Weight")
            rows.append({
                "veh_id": int(d["VehId"]),
                "powertrain": str(d.get("Vehicle Type") or d.get("EngineType")).strip().upper(),
                "vehicle_class": str(d.get("Vehicle Class") or "").strip(),
                "displacement_l": float(m.group(1)) if m else np.nan,
                "weight_lb": float(weight) if isinstance(weight, (int, float)) else np.nan,
                "engine": engine,
            })
    df = pd.DataFrame(rows).drop_duplicates("veh_id").set_index("veh_id").sort_index()
    bad = set(df["powertrain"]) - {"ICE", "HEV", "PHEV", "EV"}
    if bad:
        raise ValueError(f"unexpected powertrain labels {bad}")
    return df


def local_timezone(lat: float, lon: float) -> ZoneInfo:
    from timezonefinder import TimezoneFinder
    name = TimezoneFinder().timezone_at(lng=lon, lat=lat)
    if name is None:
        raise ValueError(f"no timezone at {lat}, {lon}")
    return ZoneInfo(name)


def trip_start_utc(day_num: float, tz: ZoneInfo) -> float:
    """Epoch seconds (UTC) of a trip start given VED DayNum in local time."""
    # DayNum counts wall-clock days; localizing the wall time applies the DST offset in force then
    wall = pd.Timestamp(*REFERENCE_DAY) + pd.to_timedelta(day_num - 1.0, unit="D")
    return wall.tz_localize(tz, ambiguous=True, nonexistent="shift_forward").timestamp()


@dataclass
class Trip1Hz:
    veh_id: int
    trip: int
    segment: int                 # part of the trip between gaps > MAX_GAP_S
    t0_utc: float                # epoch seconds of sample 0
    speed_ms: np.ndarray
    lat: np.ndarray
    lon: np.ndarray
    fuel_kg: np.ndarray          # fuel used during each second (NaN: no fuel signal)
    fuel_source: np.ndarray      # index into FUEL_SOURCES
    battery_j: np.ndarray        # HV battery discharge energy in each second (NaN: no signal)
    oat_c: np.ndarray
    ac_w: np.ndarray
    heater_w: np.ndarray
    gps_fix: np.ndarray          # bool: a new GPS position arrived in this second

    @property
    def fuel_mj(self) -> np.ndarray:
        return self.fuel_kg * measured_e10().nhv_mj_per_kg


def _fuel_rate_kg_s(g: pd.DataFrame, displacement_l: float) -> tuple[np.ndarray, np.ndarray]:
    """Per-row fuel mass rate (kg/s) and source code, following VED Algorithm 1."""
    e10 = measured_e10()
    trims = g[["stft1", "stft2", "ltft1", "ltft2"]].ffill().bfill()
    st = trims[["stft1", "stft2"]].mean(axis=1).fillna(0.0)
    lt = trims[["ltft1", "ltft2"]].mean(axis=1).fillna(0.0)
    correction = (1 + st / 100 + lt / 100) / e10.afr
    rate = np.full(len(g), np.nan)
    src = np.zeros(len(g), dtype=np.int8)
    fr = g["fuel_rate_l_h"].to_numpy()
    has = np.isfinite(fr)
    rate[has] = fr[has] / 3600 * e10.density_kg_per_l
    src[has] = 1
    maf = g["maf_g_s"].to_numpy()
    use = ~has & np.isfinite(maf)
    rate[use] = (maf * correction.to_numpy())[use] / 1000
    src[use] = 2
    oat = g["oat_c"].ffill().bfill().fillna(15.0).to_numpy()
    est = g["abs_load"].to_numpy() / 100 * air_density(oat, 101325.0) * displacement_l * g["rpm"].to_numpy() / 120
    use2 = ~has & ~use & np.isfinite(est) & np.isfinite(displacement_l)
    rate[use2] = (est * correction.to_numpy())[use2] / 1000
    src[use2] = 3
    return rate, src


def resample_trip(g: pd.DataFrame, static: pd.Series, tz: ZoneInfo) -> list[Trip1Hz]:
    """One VED (veh, trip) group -> 1 Hz segments, split at gaps > MAX_GAP_S."""
    g = g.sort_values("t_ms", kind="stable").drop_duplicates("t_ms")
    t = g["t_ms"].to_numpy() / 1000.0
    t0 = trip_start_utc(float(g["day_num"].iloc[0]), tz)
    breaks = np.flatnonzero(np.diff(t) > MAX_GAP_S) + 1
    fuel_rate, fuel_src = _fuel_rate_kg_s(g, static.get("displacement_l", np.nan))
    batt_w = -(g["batt_v"].ffill().to_numpy() * g["batt_a"].to_numpy())  # VED: current > 0 charging
    out = []
    for k, (a, b) in enumerate(zip(np.r_[0, breaks], np.r_[breaks, len(t)])):
        ts = t[a:b]
        if len(ts) < 2 or ts[-1] - ts[0] < 2:
            continue
        grid = np.arange(np.ceil(ts[0]), np.floor(ts[-1]) + 1)
        sub = g.iloc[a:b]

        def lin(col):
            x = sub[col].to_numpy(float)
            ok = np.isfinite(x)
            return np.interp(grid, ts[ok], x[ok]) if ok.sum() >= 1 else np.full(len(grid), np.nan)

        speed = np.maximum(lin("speed_kmh"), 0) / 3.6
        lat, lon = lin("lat"), lin("lon")
        # a fix is a sample whose position differs from the previous one
        pos = sub[["lat", "lon"]].to_numpy()
        new = np.r_[True, np.any(np.diff(pos, axis=0) != 0, axis=1)]
        fix = np.zeros(len(grid), bool)
        idx = np.clip(np.round(ts[new] - grid[0]).astype(int), 0, len(grid) - 1)
        fix[idx] = True

        def energy_per_second(rate):
            r = rate[a:b]
            ok = np.isfinite(r)
            if ok.sum() < 2:
                return np.full(len(grid), np.nan)
            per = np.interp(grid, ts[ok], r[ok])
            # seconds outside the span of valid samples carry no measurement
            per[(grid < ts[ok][0]) | (grid > ts[ok][-1])] = np.nan
            return per

        fuel = energy_per_second(fuel_rate)
        src = np.interp(grid, ts, fuel_src[a:b].astype(float)).round().astype(np.int8)
        src[~np.isfinite(fuel)] = 0
        batt = energy_per_second(batt_w)
        ac = lin("ac_w")
        ac_kw = lin("ac_kw") * 1000
        ac = np.where(np.isfinite(ac), ac, ac_kw)
        out.append(Trip1Hz(int(g["veh_id"].iloc[0]), int(g["trip"].iloc[0]), k, t0 + grid[0], speed, lat, lon,
                           fuel, src, batt, lin("oat_c"), ac, lin("heater_w"), fix))
    return out
