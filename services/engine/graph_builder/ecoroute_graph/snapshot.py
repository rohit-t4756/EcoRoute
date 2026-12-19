"""Immutable graph snapshot directory: metadata.json + little-endian raw column files.

Each array ``<name>`` is stored as ``<name>.bin`` with no header; dtype and shape are
in metadata.json, so any reader (numpy.fromfile, C++ fread) can load it.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path

import numpy as np

SCHEMA = "ecoroute.graph/1"


def _sha(buf: bytes) -> str:
    return hashlib.sha256(buf).hexdigest()


def write_snapshot(out_dir, arrays: dict[str, np.ndarray], meta: dict) -> dict:
    out = Path(out_dir)
    if out.exists() and any(out.iterdir()):
        raise FileExistsError(f"{out} exists and is not empty; snapshots are immutable")
    tmp = out.parent / f".{out.name}.tmp-{os.getpid()}"
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    index = {}
    for name in sorted(arrays):
        a = np.ascontiguousarray(arrays[name])
        a = a.astype(a.dtype.newbyteorder("<"), copy=False)
        buf = a.tobytes()
        (tmp / f"{name}.bin").write_bytes(buf)
        index[name] = {"file": f"{name}.bin", "dtype": a.dtype.str, "shape": list(a.shape), "sha256": _sha(buf)}
    content = {"schema": SCHEMA, "arrays": index, "build": meta.get("build", {}), "source": meta.get("source", {})}
    version = _sha(json.dumps(content, sort_keys=True).encode())[:16]
    full = {"schema": SCHEMA, "graph_version": version, **meta, "arrays": index}
    (tmp / "metadata.json").write_text(json.dumps(full, indent=2, sort_keys=True) + "\n")
    if out.exists():
        out.rmdir()
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp.rename(out)
    return full


def read_snapshot(path, verify: bool = True) -> tuple[dict, dict[str, np.ndarray]]:
    root = Path(path)
    meta = json.loads((root / "metadata.json").read_text())
    if meta.get("schema") != SCHEMA:
        raise ValueError(f"unsupported schema {meta.get('schema')!r}")
    arrays = {}
    for name, info in meta["arrays"].items():
        buf = (root / info["file"]).read_bytes()
        if verify and _sha(buf) != info["sha256"]:
            raise ValueError(f"checksum mismatch for {info['file']}")
        arrays[name] = np.frombuffer(buf, dtype=np.dtype(info["dtype"])).reshape(info["shape"])
    return meta, arrays
