"""Honest labelling of the synthetic training data (task 4; SRS assumption 2.3).

The congestion labels come from a hand-written formula, not observed traffic.
The model card must say so, and the code must not describe the data as
realistic or calibrated.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

PENDING = pytest.mark.xfail(strict=True, reason="pending M4: model card + honest wording")

ROOT = Path(__file__).resolve().parents[2]
CARD = ROOT / "app" / "ml" / "MODEL_CARD.md"


def card_text():
    return CARD.read_text(encoding="utf-8").lower()


@PENDING
def test_model_card_states_labels_are_synthetic():
    text = card_text()
    assert "synthetic" in text
    assert "formula" in text
    assert "not validated against observed traffic" in text


@PENDING
def test_model_card_describes_weather_source_and_fallback():
    text = card_text()
    assert "open-meteo" in text
    assert "fallback" in text and "random" in text


@PENDING
def test_model_card_has_limitations_and_metrics_pointer():
    text = card_text()
    assert "## known limitations" in text
    assert "metrics.json" in text
    assert "asia/kolkata" in text


@pytest.mark.parametrize("path", [pytest.param("scripts/ml_pipeline/fetch_pune_data.py", marks=PENDING),
                                  "scripts/ml_pipeline/train_and_export.py",
                                  "scripts/ml_pipeline/inference.py",
                                  "app/ml_service.py"])
def test_code_does_not_overstate_realism(path):
    text = (ROOT / path).read_text(encoding="utf-8").lower()
    assert not re.search(r"highly realistic|realistic pune|calibrated pune|realistic micro", text)
