"""Pending owner actions after the services/ restructure (see the agent notes at
the top of docker-compose.yml and app/main.py).

These are strict xfails: they fail today on purpose. When an action is done the
test passes, strict xfail reports XPASS as a failure, and that is the signal to
delete the marker (and the matching agent note).
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.xfail(strict=True, reason="docker-compose.yml frontend still builds ./app/frontend (agent note 1)")
def test_compose_frontend_build_context_exists():
    compose = (ROOT / "docker-compose.yml").read_text()
    contexts = re.findall(r"^\s+build:\s*(\./\S+)\s*$", compose, re.M)
    assert contexts and all((ROOT / c).is_dir() for c in contexts)


@pytest.mark.xfail(strict=True, reason="app/main.py still imports grpc_transport via routing-engine/integration (agent note 1)")
def test_api_imports_the_engine_client_package():
    code = [line for line in (ROOT / "app" / "main.py").read_text().splitlines() if not line.lstrip().startswith("#")]
    assert not any("routing-engine" in line for line in code)
