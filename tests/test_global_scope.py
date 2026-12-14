"""EcoRoute is global (docs/redesign/decisions.md, D7): no city, locale or
hard-coded-region ties in tracked files outside the historical records."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Historical records describe the old single-city system on purpose.
EXCLUDED = (
    "docs/archive/",
    "docs/redesign/",
    "services/engine/third_party/",
    "database/init.sql.bak",
    "tests/test_global_scope.py",
)
CITY_TIES = re.compile(r"pune|shivaji|kolkata|R10351626|maharashtra", re.I)


def _tracked_text_files():
    out = subprocess.run(
        ["git", "ls-files", "-co", "--exclude-standard"],
        cwd=ROOT, capture_output=True, text=True, check=True,
    ).stdout.splitlines()
    for rel in out:
        if rel.startswith(EXCLUDED) or "node_modules/" in rel or rel.endswith("package-lock.json"):
            continue
        path = ROOT / rel
        if not path.is_file():
            continue  # deleted in the working tree
        try:
            yield rel, path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue  # binary asset


def test_no_city_or_locale_ties():
    hits = [
        f"{rel}:{n}: {line.strip()}"
        for rel, text in _tracked_text_files()
        for n, line in enumerate(text.splitlines(), 1)
        if CITY_TIES.search(line)
    ]
    assert not hits, "city/locale ties found:\n" + "\n".join(hits)


def test_ingest_requires_a_place_and_has_no_fixed_boundary():
    src = (ROOT / "scripts/database/ingest_map.py").read_text()
    assert "by_osmid" not in src
    assert 'os.getenv("INGEST_ADDRESS", "")' in src
    compose = (ROOT / "docker-compose.yml").read_text()
    assert re.search(r"INGEST_ADDRESS:\s*\$\{INGEST_ADDRESS:-\}", compose)


def test_ingest_writes_only_columns_the_schema_defines():
    schema = (ROOT / "database/init.sql").read_text()
    edges = re.search(r"create table edges \((.*?)\);", schema, re.S | re.I).group(1)
    columns = set(re.findall(r"^\s*([a-z_]+)\s+(?!key\b)", edges, re.M)) - {"foreign"}
    src = (ROOT / "scripts/database/ingest_map.py").read_text()
    written = set(re.findall(r'edges_to_save\["([a-z_]+)"\]\s*=', src))
    written |= {"source_id", "target_id", "distance", "geometry", "id"}  # renamed / inserted columns
    assert written <= columns, f"ingest writes columns missing from init.sql: {written - columns}"
    sql = "\n".join(line.split("--")[0] for line in schema.splitlines())
    assert "road_cat" not in sql  # country-specific taxonomy replaced by OSM highway
