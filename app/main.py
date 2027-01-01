from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from contextlib import asynccontextmanager

from app.core.config import Settings
from app.engine.pool import EnginePool

from app.api.schemas import RouteRequest
from app.api.errors import STATUS_CODES, problem
from app.api.geojson import to_feature_collection

settings = Settings()

@asynccontextmanager
async def lifespan(app):
    """Starts the engine pool when the API starts and stops it when the API shuts down.

    The API only accepts requests after this reaches yield, so if the pool can't start
    then the API doesn't start either.

    Args:
        app: The FastAPI app. The pool is stored in app.state.pool for the endpoints.
    """
    pool = EnginePool(settings)
    
    try:
        await pool.start()
        app.state.pool = pool
        yield
    finally:
        await pool.stop()


app = FastAPI(title="EcoRoute API", lifespan=lifespan)
app.add_middleware(
    middleware_class=CORSMiddleware,
    allow_origins=settings.cors_origins.split(","),
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"]
)

@app.get("/healthz")
def health():
    """Tells that the API is running. It doesn't check the engine workers."""
    return {"status": "ok"}

@app.post("/api/v1/route")
async def get_route(body: RouteRequest):
    """Finds the routes between two points using a worker from the engine pool.

    Args:
        body: The start, the end and the vehicle profile. FastAPI has already checked it.

    Returns:
        The routes as a GeoJSON FeatureCollection, or a Problem Details error. That is a 504
        if it took too long, a 503 if the engine failed, or the status from STATUS_CODES if
        the engine refused the request.
    """
    command = {
        "cmd":      "route",
        "from":     [body.start_lat, body.start_lon],
        "to":       [body.end_lat, body.end_lon],
        "profile":  body.profile
    }
    try:
        response = await app.state.pool.send(command)
    except TimeoutError:
        return problem(504, "timeout", "Engine failed to respond in time.")
    except Exception:
        return problem(503, "engine_unavailable", "Engine worker unable to complete request.")
    else:
        if response['ok'] is False:
            code = response['error']['code']
            message = response['error']['message']
            return problem(STATUS_CODES.get(code, 500), code=code, detail=message)
        return to_feature_collection(response['result'])
