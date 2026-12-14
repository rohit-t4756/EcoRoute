import json
import subprocess
import sys

import numpy as np
import pytest

from ecoroute_graph import build_snapshot, read_snapshot
from ecoroute_graph.dem import RasterDem
from ecoroute_graph.snapshot import SCHEMA


def test_roundtrip_and_metadata(snapshot_dir, built):
    meta, arrays = read_snapshot(snapshot_dir)
    a, _ = built
    assert meta["schema"] == SCHEMA and len(meta["graph_version"]) == 16
    assert set(arrays) == set(a)
    for k in a:
        np.testing.assert_array_equal(arrays[k], a[k])
    assert meta["counts"]["edges"] == len(arrays["edge_from"])
    assert meta["source"]["osm_sha256"] and meta["source"]["dem"]["tiles"][0]["sha256"]
    # raw files are headerless little-endian: plain fromfile works
    info = meta["arrays"]["edge_length_m"]
    raw = np.fromfile(snapshot_dir / info["file"], dtype="<f4")
    np.testing.assert_array_equal(raw, arrays["edge_length_m"])


def test_checksum_is_verified(snapshot_dir, tmp_path):
    import shutil
    copy = tmp_path / "copy"
    shutil.copytree(snapshot_dir, copy)
    p = copy / "edge_length_m.bin"
    b = bytearray(p.read_bytes()); b[0] ^= 0xFF; p.write_bytes(bytes(b))
    with pytest.raises(ValueError, match="checksum"):
        read_snapshot(copy)


def test_immutable_and_deterministic(fixture_files, snapshot_dir, tmp_path):
    osm, dem = fixture_files
    with pytest.raises(FileExistsError):
        build_snapshot(osm, RasterDem([dem]), snapshot_dir)
    again = build_snapshot(osm, RasterDem([dem]), tmp_path / "g2")
    assert again["graph_version"] == json.loads((snapshot_dir / "metadata.json").read_text())["graph_version"]
    assert not list(tmp_path.glob(".*tmp*"))


def test_cli_build(fixture_files, tmp_path):
    osm, dem = fixture_files
    out = tmp_path / "cli"
    r = subprocess.run([sys.executable, "-m", "ecoroute_graph", "build", "--osm", str(osm),
                        "--dem-file", str(dem), "--out", str(out)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    summary = json.loads(r.stdout)
    assert summary["counts"]["nodes"] > 0 and (out / "metadata.json").exists()
    r = subprocess.run([sys.executable, "-m", "ecoroute_graph", "build", "--osm", str(osm),
                        "--dem-file", str(dem), "--out", str(out)], capture_output=True, text=True)
    assert r.returncode == 2 and "immutable" in r.stderr
