from fastapi import FastAPI, Request, HTTPException, status
from contextlib import asynccontextmanager

from app.core.config import Settings
from app.engine.pool import EnginePool

from app.api.schemas import RouteRequest

@asynccontextmanager
async def lifespan(app):
    """Starts the engine pool when the API starts and stops it when the API shuts down.

    The API only accepts requests after this reaches yield, so if the pool can't start
    then the API doesn't start either.

    Args:
        app: The FastAPI app. The pool is stored in app.state.pool for the endpoints.
    """
    pool = EnginePool(Settings())
    
    try:
        await pool.start()
        app.state.pool = pool
        yield
    finally:
        await pool.stop()


app = FastAPI(title="EcoRoute API", lifespan=lifespan)

@app.get("/healthz")
def health():
    """Tells that the API is running. It doesn't check the engine workers."""
    return {"status": "ok"}

@app.post("/api/v1/route")
async def get_route(body: RouteRequest, request: Request):
    """Finds the routes between two points using a worker from the engine pool.

    Args:
        body: The start, the end and the vehicle profile. FastAPI has already checked it.
        request: The HTTP request.

    Returns:
        The raw answer of the engine.

    Raises:
        HTTPException: With status 500 if the pool couldn't get an answer from the engine.
    """
    command = {
        "cmd":      "route",
        "from":     [body.start_lat, body.start_lon],
        "to":       [body.end_lat, body.end_lon],
        "profile":  body.profile
    }
    try:
        response = await app.state.pool.send(command)
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An unexpected error occurred on the server. Engine pool failed to send."
        )
    else:
        return response
