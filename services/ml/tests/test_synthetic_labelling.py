"""Honest labelling of the synthetic training data (task 4; SRS assumption 2.3).

The congestion labels come from a hand-written formula, not observed traffic.
The model card must say so, and the code must not describe the data as
realistic or calibrated.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest


SERVICE = Path(__file__).resolve().parents[1]  # services/ml
CARD = SERVICE / "MODEL_CARD.md"


def card_text():
    return CARD.read_text(encoding="utf-8").lower()


def test_model_card_states_labels_are_synthetic():
    text = card_text()
    assert "synthetic" in text
    assert "formula" in text
    assert "not validated against observed traffic" in text


def test_model_card_describes_weather_source_and_fallback():
    text = card_text()
    assert "open-meteo" in text
    assert "fallback" in text and "random" in text


def test_model_card_has_limitations_and_metrics_pointer():
    text = card_text()
    assert "## known limitations" in text
    assert "metrics.json" in text
    assert "asia/kolkata" in text


@pytest.mark.parametrize("path", sorted(str(p.relative_to(SERVICE))
                                         for p in (SERVICE / "ecoroute_ml").rglob("*.py")))
def test_code_does_not_overstate_realism(path):
    text = (SERVICE / path).read_text(encoding="utf-8").lower()
    assert not re.search(r"highly realistic|realistic pune|calibrated pune|realistic micro", text)
