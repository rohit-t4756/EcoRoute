"""Fixed holdout manifest for real-trace data, created before any training or generation.

Three independent holdouts (a traversal is held out if any applies):
  vehicles  ~20 % of vehicles, stratified by powertrain (at least one per powertrain);
  months    seeded choice of calendar months (local time of the recording);
  space     seeded ~20 % of square grid cells over the data extent; a traversal belongs
            to the cell of its edge midpoint, so a whole edge is either in or out.
The manifest is deterministic for a seed and stored in the repository, so every later
phase uses the same split. `split_of` / `assert_no_leakage` enforce it.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

SCHEMA = "ecoroute.holdout/1"


def create_manifest(static: pd.DataFrame, bbox_swne, months: list[str], *, seed: int, vehicle_share=0.2,
                    n_months=2, cell_m=1000.0, cell_share=0.2) -> dict:
    rng = np.random.default_rng(seed)
    held = []
    for pt, g in static.groupby("powertrain"):
        ids = sorted(int(v) for v in g.index)
        k = max(1, int(round(vehicle_share * len(ids))))
        held += sorted(int(v) for v in rng.choice(ids, size=k, replace=False))
    months = sorted(months)
    held_months = sorted(str(m) for m in rng.choice(months, size=n_months, replace=False))
    s, w, n, e = bbox_swne
    lat0 = (s + n) / 2
    ky = 111_195.0
    kx = ky * math.cos(math.radians(lat0))
    nx, ny = int(math.ceil((e - w) * kx / cell_m)), int(math.ceil((n - s) * ky / cell_m))
    cells = [(i, j) for i in range(nx) for j in range(ny)]
    k = max(1, int(round(cell_share * len(cells))))
    pick = rng.choice(len(cells), size=k, replace=False)
    held_cells = sorted([list(map(int, cells[c])) for c in pick])
    body = {
        "schema": SCHEMA, "seed": seed,
        "vehicles": sorted(held), "vehicle_share": vehicle_share,
        "vehicle_counts": {str(pt): int(len(g)) for pt, g in static.groupby("powertrain")},
        "months": held_months, "all_months": months,
        "grid": {"origin_sw": [s, w], "cell_m": cell_m, "kx_m_per_deg": kx, "ky_m_per_deg": ky,
                 "nx": nx, "ny": ny},
        "cells": held_cells, "cell_share": cell_share,
    }
    body["id"] = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:16]
    return body


def load_manifest(path) -> dict:
    m = json.loads(Path(path).read_text())
    if m.get("schema") != SCHEMA:
        raise ValueError(f"unsupported holdout schema {m.get('schema')!r}")
    return m


def cell_of(m: dict, lat, lon) -> np.ndarray:
    g = m["grid"]
    i = np.floor((np.asarray(lon) - g["origin_sw"][1]) * g["kx_m_per_deg"] / g["cell_m"]).astype(int)
    j = np.floor((np.asarray(lat) - g["origin_sw"][0]) * g["ky_m_per_deg"] / g["cell_m"]).astype(int)
    return np.c_[i, j]


def split_of(m: dict, veh_id, month, lat, lon) -> np.ndarray:
    """Per row: 'train', or the first holdout that applies ('vehicle', 'month', 'space')."""
    veh_id, month = np.asarray(veh_id), np.asarray(month).astype(str)
    held_cells = {tuple(c) for c in m["cells"]}
    cells = cell_of(m, lat, lon)
    space = np.array([tuple(c) in held_cells for c in cells], dtype=bool)
    out = np.full(len(veh_id), "train", dtype=object)
    out[space] = "space"
    out[np.isin(month, m["months"])] = "month"
    out[np.isin(veh_id, m["vehicles"])] = "vehicle"
    return out


def assert_no_leakage(m: dict, df: pd.DataFrame) -> None:
    """Raise if a frame meant for training/generation holds any held-out traversal."""
    need = {"veh_id", "month", "mid_lat", "mid_lon"}
    if not need <= set(df.columns):
        raise ValueError(f"leakage check needs columns {sorted(need)}")
    split = split_of(m, df["veh_id"], df["month"], df["mid_lat"], df["mid_lon"])
    bad = split != "train"
    if bad.any():
        kinds = pd.Series(split[bad]).value_counts().to_dict()
        raise ValueError(f"holdout leakage: {int(bad.sum())} held-out rows {kinds} (manifest {m['id']})")
