"""Shared setup for the ML pipeline and ML service tests."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for path in (ROOT, ROOT / "scripts" / "ml_pipeline"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))


import pytest  # noqa: E402


@pytest.fixture
def redis_log(monkeypatch):
    """A fakeredis client plus the server-side command log, in wire order.

    Wraps fakeredis' command dispatch (test-only; fakeredis is pinned in
    requirements/dev.txt) so pipelined and MULTI/EXEC commands are visible.
    """
    import fakeredis
    from fakeredis._socket._base import BaseFakeSocket

    log: list[tuple[str, ...]] = []
    original = BaseFakeSocket._process_command

    def recording(self, fields):
        if fields:
            log.append(tuple(f.decode("utf-8", "replace") if isinstance(f, bytes) else str(f)
                             for f in fields[:2]))
        return original(self, fields)

    monkeypatch.setattr(BaseFakeSocket, "_process_command", recording)
    server = fakeredis.FakeServer()
    client = fakeredis.FakeRedis(server=server, decode_responses=True)
    return client, log
