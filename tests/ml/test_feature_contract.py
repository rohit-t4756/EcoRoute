"""One feature contract for training and serving (SRS FR-TRAF-4, Change Plan S4.2).

app/ml/feature_contract.py is the single source of road-tier mapping, peak
hours, feature order and the Asia/Kolkata timezone; the training data
generator, trainer, inference helper and ML service all use it.
"""
from __future__ import annotations

import importlib
from datetime import datetime, timezone

import pytest

pytestmark = pytest.mark.xfail(strict=True, reason="pending M1: app/ml/feature_contract.py")

# 03:00 UTC on Monday 2026-01-05 is 08:30 IST: inside the morning peak.
UTC_INSTANT = datetime(2026, 1, 5, 3, 0, tzinfo=timezone.utc)
EXPECTED_ORDER = (
    "hour", "day_of_week", "is_peak_hour", "road_type", "speed_limit_kmh",
    "lanes", "is_oneway", "rain_mm", "temperature_2m",
)


def contract():
    return importlib.import_module("app.ml.feature_contract")


def test_timezone_and_feature_order():
    c = contract()
    assert c.TIMEZONE.key == "Asia/Kolkata"
    assert tuple(c.FEATURE_ORDER) == EXPECTED_ORDER


def test_time_features_use_ist_for_a_utc_instant():
    hour, day_of_week, is_peak = contract().time_features(UTC_INSTANT)
    assert (hour, day_of_week, is_peak) == (8, 0, 1)


def test_naive_datetimes_are_rejected():
    with pytest.raises(ValueError):
        contract().time_features(datetime(2026, 1, 5, 3, 0))


@pytest.mark.parametrize("hour, peak", [(7, 0), (8, 1), (11, 1), (12, 0), (16, 0), (17, 1), (21, 1), (22, 0)])
def test_peak_hours(hour, peak):
    assert contract().is_peak_hour(hour) == peak


@pytest.mark.parametrize("category, tier", [
    ("alleyways", 0), ("rural_roads", 0), ("district_roads", 1),
    ("arterial_roads", 2),  # training archetypes put arterial corridors in tier 2
    ("express_and_highways", 2), (None, 1), ("", 1), ("unknown_class", 1),
])
def test_road_tier_mapping(category, tier):
    assert contract().road_tier(category) == tier


def test_inference_helper_uses_the_contract():
    inference = importlib.import_module("inference")
    c = contract()
    for category in ["alleyways", "rural_roads", "district_roads", "arterial_roads",
                     "express_and_highways", None, "other"]:
        assert inference.map_road_category_to_tier(category) == c.road_tier(category)


def test_trainer_uses_contract_feature_order():
    trainer = importlib.import_module("train_and_export")
    assert tuple(trainer.FEATURE_ORDER) == tuple(contract().FEATURE_ORDER)


def test_serving_feature_rows_match_the_contract():
    c = contract()
    service = importlib.import_module("app.ml_service")
    edges = {7: ("arterial_roads", 50.0), 8: ("district_roads", None)}
    matrix = service.build_feature_matrix([7, 8, 9], edges, UTC_INSTANT, rain_mm=2.0, temperature_2m=25.0)
    expected = [
        c.feature_row(UTC_INSTANT, c.edge_features("arterial_roads", 50.0), 2.0, 25.0),
        c.feature_row(UTC_INSTANT, c.edge_features("district_roads", None), 2.0, 25.0),
        c.feature_row(UTC_INSTANT, c.edge_features(None, None), 2.0, 25.0),  # unknown edge
    ]
    assert matrix.tolist() == expected
    assert matrix[0].tolist()[:4] == [8, 0, 1, 2]  # IST hour, Monday, peak, arterial tier


def test_archive_query_requests_ist_and_uses_ist_dates(monkeypatch):
    fetch = importlib.import_module("fetch_pune_data")
    requested = {}

    class Response:
        status_code = 200

        @staticmethod
        def json():
            times = [f"2026-01-05T{h:02d}:00" for h in range(24)]
            return {"hourly": {"time": times, "temperature_2m": [25.0] * 24, "precipitation": [0.0] * 24}}

    def fake_get(url, timeout):
        requested["url"] = url
        return Response()

    monkeypatch.setattr(fetch.requests, "get", fake_get)
    # 20:00 UTC on 2026-01-05 is 01:30 IST on 2026-01-06.
    weather = fetch.fetch_pune_weather(days_back=1, now=datetime(2026, 1, 5, 20, 0, tzinfo=timezone.utc))
    assert "timezone=Asia/Kolkata" in requested["url"] or "timezone=Asia%2FKolkata" in requested["url"]
    assert "end_date=2026-01-06" in requested["url"]
    assert str(weather["time"].dt.tz) == "Asia/Kolkata"
    assert weather["time"].iloc[8].hour == 8  # local hour, not shifted


def test_offline_weather_fallback_is_ist(monkeypatch):
    fetch = importlib.import_module("fetch_pune_data")

    def failing_get(url, timeout):
        raise OSError("offline")

    monkeypatch.setattr(fetch.requests, "get", failing_get)
    weather = fetch.fetch_pune_weather(days_back=1, now=UTC_INSTANT)
    assert str(weather["time"].dt.tz) == "Asia/Kolkata"
