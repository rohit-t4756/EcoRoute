"""Shared setup for the ML pipeline and ML service tests."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for path in (ROOT, ROOT / "scripts" / "ml_pipeline"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))
