"""Immutable energy snapshot directory: manifest.json + little-endian raw float32 arrays.

Same layout as the graph snapshot (ecoroute_graph.snapshot): each array `<name>` is `<name>.bin`
with no header; dtype, shape (C order) and sha256 are in manifest.json, so numpy.fromfile and a
plain C++ fread can read it. The directory is written under a temporary name and renamed, so a
reader never sees a partial snapshot; an existing non-empty directory is never overwritten.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path

import numpy as np

SCHEMA = "ecoroute.energy/1"


def sha256(buf: bytes) -> str:
    return hashlib.sha256(buf).hexdigest()


def order_sha256(*arrays: np.ndarray) -> str:
    """sha256 of the arrays' little-endian bytes, concatenated (e.g. edge_from || edge_to)."""
    h = hashlib.sha256()
    for a in arrays:
        a = np.ascontiguousarray(a)
        h.update(a.astype(a.dtype.newbyteorder("<"), copy=False).tobytes())
    return h.hexdigest()


def write(out_dir, arrays: dict[str, np.ndarray], manifest: dict, version_keys: tuple[str, ...]) -> dict:
    """Write the snapshot; `energy_version` = sha256 over the array checksums and
    manifest[version_keys] (first 16 hex digits)."""
    out = Path(out_dir)
    if out.exists() and any(out.iterdir()):
        raise FileExistsError(f"{out} exists and is not empty; energy snapshots are immutable")
    tmp = out.parent / f".{out.name}.tmp-{os.getpid()}"
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    index = {}
    for name in sorted(arrays):
        a = np.ascontiguousarray(arrays[name], dtype=np.float32)
        a = a.astype(a.dtype.newbyteorder("<"), copy=False)
        buf = a.tobytes()
        (tmp / f"{name}.bin").write_bytes(buf)
        index[name] = {"file": f"{name}.bin", "dtype": a.dtype.str, "shape": list(a.shape), "sha256": sha256(buf)}
    content = {"schema": SCHEMA, "arrays": index, **{k: manifest[k] for k in version_keys}}
    version = sha256(json.dumps(content, sort_keys=True, default=str).encode())[:16]
    full = {"schema": SCHEMA, "energy_version": version, **manifest, "arrays": index}
    (tmp / "manifest.json").write_text(json.dumps(full, indent=2, sort_keys=True, default=str) + "\n")
    if out.exists():
        out.rmdir()
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp.rename(out)
    return full


def read(path, verify: bool = True) -> tuple[dict, dict[str, np.ndarray]]:
    root = Path(path)
    man = json.loads((root / "manifest.json").read_text())
    if man.get("schema") != SCHEMA:
        raise ValueError(f"unsupported energy snapshot schema {man.get('schema')!r}")
    arrays = {}
    for name, info in man["arrays"].items():
        buf = (root / info["file"]).read_bytes()
        if verify and sha256(buf) != info["sha256"]:
            raise ValueError(f"checksum mismatch for {info['file']}")
        arrays[name] = np.frombuffer(buf, dtype=np.dtype(info["dtype"])).reshape(info["shape"])
    return man, arrays
