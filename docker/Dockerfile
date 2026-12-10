# syntax=docker/dockerfile:1
# All EcoRoute backend images, one build target per service. Build context is
# the repository root:  docker build -f docker/Dockerfile --target api .
# docker-compose.yml selects the target per service. The frontend image is
# built from services/frontend/Dockerfile.

FROM python:3.11-slim AS python-base
WORKDIR /app
ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# --- FastAPI gateway -------------------------------------------------------
FROM python-base AS api
COPY requirements/api.txt requirements/
RUN pip install -r requirements/api.txt
COPY services/engine/client ./services/engine/client
RUN pip install --no-deps ./services/engine/client
COPY app/__init__.py app/main.py app/models.py ./app/
# Legacy location: app/main.py still adds routing-engine/integration to sys.path
# (see the agent note at the top of app/main.py). Drop this line once main.py
# imports the engine client package instead.
COPY services/engine/gateway/grpc_transport.py ./routing-engine/integration/
EXPOSE 8000
CMD ["uvicorn","app.main:app","--host","0.0.0.0","--port","8000"]

# --- ML traffic worker -----------------------------------------------------
FROM python-base AS ml
COPY requirements/ml.txt requirements/
RUN pip install -r requirements/ml.txt
COPY services/ml/pyproject.toml ./services/ml/
COPY services/ml/ecoroute_ml ./services/ml/ecoroute_ml
RUN pip install --no-deps ./services/ml
CMD ["python","-m","ecoroute_ml"]

# --- Map ingest (compose profile "ingest") ---------------------------------
FROM python-base AS ingest
COPY requirements/ingest.txt requirements/
RUN pip install -r requirements/ingest.txt
COPY scripts/database/ingest_map.py ./scripts/database/ingest_map.py
CMD ["python","scripts/database/ingest_map.py"]

# --- C++ routing engine + gRPC server --------------------------------------
FROM python-base AS routing
RUN apt-get update && apt-get install -y --no-install-recommends \
    g++ cmake ninja-build zlib1g-dev libgomp1 libpq5 && rm -rf /var/lib/apt/lists/*
COPY requirements/routing.txt requirements/
RUN pip install -r requirements/routing.txt
COPY services/engine ./services/engine
RUN pip install --no-deps ./services/engine/client
RUN cmake -S services/engine -B services/engine/build/release -G Ninja \
      -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF -DECOROUTE_BUILD_BENCHMARKS=OFF \
    && cmake --build services/engine/build/release --parallel 4
EXPOSE 50051
CMD ["sh","-c","python services/engine/scripts/prepare_graph.py && python services/engine/gateway/grpc_server.py"]
