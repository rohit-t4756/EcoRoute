"""Frontend boundaries that must hold without a Node toolchain: config comes
from VITE_* env vars, and only src/api/routeApi.js knows the backend contract."""
from __future__ import annotations

import json
import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[1] / "services" / "frontend"
SRC = FRONTEND / "src"


def sources():
    return {p.relative_to(SRC).as_posix(): p.read_text(encoding="utf-8")
            for p in SRC.rglob("*") if p.suffix in {".js", ".jsx"} and not p.name.endswith(".test.js")}


def test_no_mapbox_token_in_source():
    for name, text in sources().items():
        assert not re.search(r"\bpk\.eyJ", text), name


def test_api_address_only_in_config():
    for name, text in sources().items():
        if name != "config.js":
            assert "localhost:8000" not in text, name
            assert "import.meta.env" not in text, name


def test_route_endpoint_only_in_route_api():
    for name, text in sources().items():
        if name != "api/routeApi.js":
            assert "/api/v1/route" not in text, name


def test_env_example_lists_every_vite_variable_used():
    used = set(re.findall(r"import\.meta\.env\.(VITE_\w+)", (SRC / "config.js").read_text()))
    listed = set(re.findall(r"^(VITE_\w+)=", (FRONTEND / ".env.example").read_text(), re.M))
    assert used and used == listed


def test_node_unit_tests_are_wired():
    assert json.loads((FRONTEND / "package.json").read_text())["scripts"]["test"] == "node --test"
    assert list(SRC.rglob("*.test.js"))
