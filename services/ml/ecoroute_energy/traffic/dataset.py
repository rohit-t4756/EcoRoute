"""Training/evaluation table for the traffic-state model from Phase 4 traversals.

One row per usable traversal: FEATURES, TARGETS, the holdout split and identifying columns.
Held-out rows stay in the table (evaluation needs them); training selects split == "train" and
runs the leakage guard.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from ..traces import holdout as H
from .descriptors import DWELL_MAX_S, MOVE_MS, PACE_RATIO_MAX, PACE_RATIO_MIN, STOP_MS, TARGETS, descriptors
from .features import FEATURES, WEATHER_COLUMNS, edge_table, feature_frame, graph_enums

SCHEMA = "ecoroute.traffic-dataset/1"
ODO_RATIO_RANGE = (0.8, 1.25)   # matched length / driven distance; outside -> likely mismatch
WEIGHT_RANGE_M = (5.0, 500.0)   # sample weight = edge length, clipped
KEEP = ("veh_id", "trip", "segment", "chain", "edge", "route_pos", "t_entry_utc", "duration_s",
        "match_length_m", "odo_ratio", "powertrain", "month", "mid_lat", "mid_lon", "split",
        "v_free_ms", "pace_clipped")


def build_dataset(traversal_dir, graph_dir, holdout_path, out_path) -> dict:
    from ecoroute_graph import read_snapshot
    meta, arrays = read_snapshot(graph_dir)
    manifest = H.load_manifest(holdout_path)
    edges = edge_table(arrays)
    files = sorted(Path(traversal_dir).glob("veh*.parquet"))
    if not files:
        raise FileNotFoundError(f"no veh*.parquet in {traversal_dir}")
    parts, stats, chain_base = [], {"traversals": 0, "dropped_pace_or_dwell": 0, "dropped_odo": 0, "pace_clipped": 0}, 0
    for f in files:
        tv = pd.read_parquet(f)
        if tv.empty:
            continue
        if set(tv["graph_version"]) != {meta["graph_version"]}:
            raise ValueError(f"{f.name}: traversals were matched on another graph version")
        stats["traversals"] += len(tv)
        d = descriptors(tv, arrays)
        stats["dropped_pace_or_dwell"] += len(tv) - len(d)
        d["chain"] += chain_base
        chain_base = int(d["chain"].max()) + 1 if len(d) else chain_base
        ok = d["odo_ratio"].between(*ODO_RATIO_RANGE)
        stats["dropped_odo"] += int((~ok).sum())
        d = d[ok].reset_index(drop=True)
        stats["pace_clipped"] += int(d["pace_clipped"].sum())
        wx = d[[f"wx_{k}" for k in WEATHER_COLUMNS]].set_axis(list(WEATHER_COLUMNS.values()), axis=1)
        x = feature_frame(edges, d["edge"], d["turn_out"], d["local_hour_of_week"], wx)
        parts.append(pd.concat([d[list(KEEP)], x, d[list(TARGETS)]], axis=1))
    df = pd.concat(parts, ignore_index=True)
    # split must agree with the manifest (recomputed, not trusted from the file)
    split = H.split_of(manifest, df["veh_id"], df["month"], df["mid_lat"], df["mid_lon"])
    if not np.array_equal(split.astype(str), df["split"].to_numpy().astype(str)):
        raise ValueError("traversal split column disagrees with the holdout manifest")
    df["weight"] = df["match_length_m"].clip(*WEIGHT_RANGE_M)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(out, index=False)
    summary = {
        "schema": SCHEMA, "rows": len(df), **stats,
        "splits": df["split"].value_counts().to_dict(),
        "graph_version": meta["graph_version"], "graph_enums": graph_enums(meta),
        "holdout_id": manifest["id"], "features": list(FEATURES), "targets": list(TARGETS),
        "filters": {"odo_ratio": list(ODO_RATIO_RANGE), "pace_ratio_max_clip": PACE_RATIO_MAX,
                    "pace_ratio_min_drop": PACE_RATIO_MIN, "dwell_max_s": DWELL_MAX_S,
                    "stop_ms": STOP_MS, "move_ms": MOVE_MS,
                    "weight_m": list(WEIGHT_RANGE_M)},
        "sha256": hashlib.sha256(out.read_bytes()).hexdigest(),
    }
    out.with_suffix(".json").write_text(json.dumps(summary, indent=2) + "\n")
    return summary
