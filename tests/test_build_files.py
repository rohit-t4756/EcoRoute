"""Build layout: one multi-stage docker/Dockerfile and per-service
requirements/*.txt, all reachable from the root requirements.txt.

Checks that docker-compose.yml, the Dockerfile and the requirements files
agree with each other, so a rename in one place fails here, not in a build.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DOCKERFILE = ROOT / "docker" / "Dockerfile"
SERVICE_TARGETS = {"routing": "routing", "api": "api", "ml_worker": "ml", "map_ingest": "ingest"}


def stages():
    return re.findall(r"^FROM\s+\S+\s+AS\s+(\S+)", DOCKERFILE.read_text(), re.M | re.I)


def compose_builds():
    """service -> (dockerfile, target) for every service with a build: block."""
    builds, service, in_build, entry = {}, None, False, {}
    for line in (ROOT / "docker-compose.yml").read_text().splitlines():
        if m := re.match(r"^  (\w+):\s*$", line):
            service, in_build = m.group(1), False
        elif re.match(r"^    build:\s*$", line):
            in_build, entry = True, {}
            builds[service] = entry
        elif in_build and (m := re.match(r"^      (dockerfile|target):\s*(\S+)", line)):
            entry[m.group(1)] = m.group(2)
        elif not line.startswith("      "):
            in_build = False
    return builds


def included(req: Path, seen=None) -> set[Path]:
    """req plus every file it pulls in with -r, recursively."""
    seen = seen if seen is not None else set()
    seen.add(req.resolve())
    for line in req.read_text().splitlines():
        if m := re.match(r"^\s*-r\s+(\S+)", line):
            child = (req.parent / m.group(1)).resolve()
            assert child.exists(), f"{req} includes missing {child}"
            if child not in seen:
                included(child, seen)
    return seen


@pytest.mark.parametrize("service,target", SERVICE_TARGETS.items())
def test_compose_builds_each_service_from_its_dockerfile_target(service, target):
    assert compose_builds()[service] == {"dockerfile": "docker/Dockerfile", "target": target}
    assert target in stages()


def test_dockerfile_copies_only_existing_requirements_files():
    for path in re.findall(r"^COPY\s+(requirements/\S+)", DOCKERFILE.read_text(), re.M):
        assert (ROOT / path).is_file(), path


def test_root_requirements_installs_every_requirements_file():
    every = {p.resolve() for p in (ROOT / "requirements").glob("*.txt")}
    assert every <= included(ROOT / "requirements.txt")


def test_no_legacy_build_files_at_root():
    assert not list(ROOT.glob("Dockerfile*"))
    assert not list(ROOT.glob("requirements[-_]*.txt"))


def test_dockerfile_copy_sources_exist():
    """Every repository path an image copies must exist, so moving a module
    without updating docker/Dockerfile fails here instead of in docker build."""
    for line in re.findall(r"^COPY\s+(?!--)(.+)$", DOCKERFILE.read_text(), re.M):
        *sources, _destination = line.split()
        for source in sources:
            assert (ROOT / source).exists(), source


def test_dockerfile_commands_run_existing_scripts():
    for script in re.findall(r"python\s+((?:services|scripts)/\S+\.py)", DOCKERFILE.read_text()):
        assert (ROOT / script).is_file(), script
