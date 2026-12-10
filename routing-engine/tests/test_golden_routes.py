"""Default-config route output stays byte-identical to tests/golden/.

Usage (via ctest): test_golden_routes.py <ecoroute_cli> <routing-engine dir>
Golden lines were produced by the pre-change CLI; regenerate only for an
intended, documented response change.
"""
import pathlib
import subprocess
import sys

exe, root = map(pathlib.Path, sys.argv[1:])
golden = (root / "tests/golden/toy_routes_fixed.jsonl").read_text().splitlines()
for preference, expected in zip(["0", "0.3", "0.5", "1"], golden, strict=True):
    actual = subprocess.run(
        [str(exe), "--config", str(root / "config/engine.example.conf"), "--source", "1",
         "--target", "4", "--vehicle", "petrol_demo", "--preference", preference,
         "--departure", "1800000000"],
        text=True, capture_output=True, timeout=30, check=True).stdout.rstrip("\n")
    assert actual == expected, f"p={preference}\nexpected {expected}\nactual   {actual}"
print("ok")
