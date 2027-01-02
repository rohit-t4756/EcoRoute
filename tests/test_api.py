"""Tests of the route endpoint and the engine pool, using tests/fake_engine.py as the engine."""
import asyncio
import os
from pathlib import Path

import pytest

HERE = Path(__file__).parent

# app.main reads the settings when it is imported, so these have to be set first.
os.environ["GRAPH_DIR"] = str(HERE)
os.environ["ENERGY_DIR"] = str(HERE)
os.environ["ENGINE_PATH"] = str(HERE / "fake_engine.py")
os.environ["NUM_WORKERS"] = "2"
os.environ["CORS_ORIGINS"] = "http://localhost:5173"

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.engine.pool import EnginePool
from app.main import app

ROUTE = {"start_lon": -83.7, "start_lat": 42.2, "end_lon": -83.6, "end_lat": 42.3, "profile": "car_medium_petrol"}


@pytest.fixture
def client():
    """An API that is running with its own engine pool."""
    with TestClient(app) as test_client:
        yield test_client


def run_with_pool(check, **settings):
    """Starts a pool, runs check(pool) and always stops the pool."""
    async def run():
        pool = EnginePool(Settings(**settings))
        try:
            await pool.start()
            await asyncio.wait_for(check(pool), timeout=20)
        finally:
            await pool.stop()

    asyncio.run(run())


def command(profile: str = "car_medium_petrol", lat: float = 42.2) -> dict:
    """A route command for the engine."""
    return {"cmd": "route", "from": [lat, -83.7], "to": [42.3, -83.6], "profile": profile}


def test_healthz_answers(client):
    assert client.get("/healthz").json() == {"status": "ok"}


def test_route_is_geojson_with_longitude_first(client):
    response = client.post("/api/v1/route", json=ROUTE)

    assert response.status_code == 200
    body = response.json()
    assert body["type"] == "FeatureCollection"
    assert body["profile"] == {"id": "car_medium_petrol"}
    feature = body["features"][0]
    assert feature["geometry"] == {"type": "LineString", "coordinates": [[-83.7, 42.2], [-83.6, 42.3]]}
    assert feature["properties"] == {"distance_m": 100}


@pytest.mark.parametrize("change", [{"start_lat": 91}, {"end_lon": -181}, {"profile": None}])
def test_bad_input_is_refused(client, change):
    assert client.post("/api/v1/route", json={**ROUTE, **change}).status_code == 422


def test_engine_refusal_is_a_problem_details_error(client):
    response = client.post("/api/v1/route", json={**ROUTE, "profile": "unknown"})

    assert response.status_code == 422
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["code"] == "unknown_profile"


def test_api_recovers_after_every_engine_crashed(client):
    for _ in range(2):
        response = client.post("/api/v1/route", json={**ROUTE, "profile": "crash"})
        assert response.status_code == 503
        assert response.json()["code"] == "engine_unavailable"

    assert client.post("/api/v1/route", json=ROUTE).status_code == 200


@pytest.mark.parametrize("origin, allowed", [("http://localhost:5173", True), ("http://evil.example", False)])
def test_only_the_frontend_passes_cors(client, origin, allowed):
    headers = {"Origin": origin, "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type"}
    response = client.options("/api/v1/route", headers=headers)

    assert (response.headers.get("access-control-allow-origin") == origin) is allowed


def test_frozen_engine_times_out_and_is_replaced():
    async def check(pool):
        frozen = pool.workers[0]
        with pytest.raises(TimeoutError):
            await pool.send(command("hang"))

        assert (await pool.send(command()))["ok"]    # waits for the replacement
        assert pool.workers != [frozen]
        assert await asyncio.wait_for(frozen.process.wait(), timeout=5) != 0

    run_with_pool(check, num_workers=1, route_get_timeout_seconds=1)


def test_overlapping_requests_get_their_own_answers():
    async def check(pool):
        lats = [n / 10 for n in range(200)]
        answers = await asyncio.gather(*[pool.send(command(lat=lat)) for lat in lats])

        assert [a["result"]["routes"][0]["geometry"][0][0] for a in answers] == lats

    run_with_pool(check, num_workers=3)


@pytest.mark.parametrize("config, expected", [(None, []), (HERE / "fake_engine.py", ["--config", str(HERE / "fake_engine.py")])])
def test_engine_gets_its_config_file_only_if_it_is_set(config, expected):
    async def check(pool):
        answer = await pool.send({"cmd": "health"})
        assert [a for a in answer["result"]["args"] if a not in ("--quiet", "--serve")] == expected

    run_with_pool(check, num_workers=1, engine_config_path=config)
