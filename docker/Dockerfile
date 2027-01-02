FROM python:3.11-slim AS python-base
WORKDIR /ecoroute
ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1


# ------------------------------------------------------------------- Routing
FROM python-base AS engine-build
RUN apt-get update && apt-get install -y --no-install-recommends \
    g++ cmake ninja-build
COPY services/engine ./services/engine
RUN cmake -S services/engine -B services/engine/build/release -G Ninja \
      -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF
RUN cmake --build services/engine/build/release --parallel 4


# ------------------------------------------------------------------- API
FROM python-base AS api
RUN apt-get update && apt-get install -y libgomp1 && rm -rf /var/lib/apt/lists/*
COPY --from=engine-build /ecoroute/services/engine/build/release/ecoroute_route /usr/local/bin/
COPY requirements/api.txt requirements/
RUN pip install -r requirements/api.txt
COPY docker/engine.json /etc/ecoroute/engine.json
ENV ENGINE_PATH=/usr/local/bin/ecoroute_route \
    ENGINE_CONFIG_PATH=/etc/ecoroute/engine.json
COPY app ./app/
EXPOSE 8000
CMD ["uvicorn","app.main:app","--host","0.0.0.0","--port","8000"]
