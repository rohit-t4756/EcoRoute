"""Download the Vehicle Energy Dataset (VED; Oh, LeBlanc, Peng, IEEE T-ITS 2020; Apache-2.0)
from https://github.com/gsoh/VED into a gitignored data directory, with sha256 checksums.

    python scripts/data/fetch_ved.py [--data-dir data/ved] [--no-extract]

Layout: <data-dir>/raw/<files>, <data-dir>/csv/<weekly csv>, <data-dir>/MANIFEST.json.
Re-running skips files already present with a recorded checksum.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import urllib.parse
import urllib.request
from pathlib import Path

BASE = "https://raw.githubusercontent.com/gsoh/VED/master/Data/"
FILES = ["VED_DynamicData_Part1.7z", "VED_DynamicData_Part2.7z",
         "VED_Static_Data_ICE&HEV.xlsx", "VED_Static_Data_PHEV&EV.xlsx"]
REPO = Path(__file__).resolve().parents[2]


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download(name: str, dest: Path) -> None:
    url = BASE + urllib.parse.quote(name)
    tmp = dest.with_suffix(dest.suffix + ".part")
    with urllib.request.urlopen(url, timeout=300) as r, open(tmp, "wb") as f:
        shutil.copyfileobj(r, f, length=1 << 20)
    tmp.rename(dest)


def extract(archive: Path, out: Path) -> list[str]:
    import py7zr
    out.mkdir(parents=True, exist_ok=True)
    with py7zr.SevenZipFile(archive, "r") as z:
        names = [n for n in z.getnames() if n.lower().endswith(".csv")]
        for n in names:  # refuse absolute or parent-relative member paths
            if Path(n).is_absolute() or ".." in Path(n).parts:
                raise ValueError(f"unsafe path in archive: {n}")
        z.extractall(path=out)
    return names


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--data-dir", default=str(REPO / "data" / "ved"))
    p.add_argument("--no-extract", action="store_true")
    args = p.parse_args(argv)
    root = Path(args.data_dir)
    raw = root / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    manifest_path = root / "MANIFEST.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {"files": {}}
    manifest.update(source="https://github.com/gsoh/VED", licence="Apache-2.0",
                    citation="G. Oh, D. J. LeBlanc, H. Peng, Vehicle Energy Dataset (VED), IEEE T-ITS 2020, doi:10.1109/TITS.2020.3035596")
    for name in FILES:
        dest = raw / name
        recorded = manifest["files"].get(name, {}).get("sha256")
        if dest.exists() and recorded and sha256(dest) == recorded:
            print(f"ok      {name}")
            continue
        print(f"fetch   {name}", flush=True)
        download(name, dest)
        manifest["files"][name] = {"sha256": sha256(dest), "bytes": dest.stat().st_size}
    if not args.no_extract:
        csv_dir = root / "csv"
        members = []
        for name in FILES:
            if name.endswith(".7z"):
                members += extract(raw / name, csv_dir)
        manifest["csv"] = {str(Path(m)): sha256(csv_dir / m) for m in sorted(members)}
        print(f"extracted {len(members)} csv files into {csv_dir}")
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
