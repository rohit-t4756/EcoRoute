# services/frontend — EcoRoute web app (React + Vite + Mapbox)

```
src/
├── config.js              VITE_* env vars: API base URL, Mapbox token, initial view
├── api/routeApi.js        the backend HTTP contract (request + response parsing)
├── routeSelection.js      slider logic: which route each map line shows (pure)
├── hooks/useGeocoders.js  Mapbox search boxes
├── hooks/useRouteLayers.js map line layers
├── components/            ControlPanel, AnalyticsCard
└── App.jsx                state and wiring only
```

## Interface to the backend

`src/api/routeApi.js` is the only file that knows the API. If the API changes,
edit `buildRouteRequest` and `parseRouteResponse` there; the rest of the UI only
sees `[{ value, geometry }]` sorted ascending (lowest value = most eco,
highest = fastest; `geometry` is a GeoJSON LineString).

Current expectation (what the UI was written against):

```
POST {VITE_API_BASE_URL}/api/v1/route
  { start_lon, start_lat, end_lon, end_lat, vehicle_type: "ice"|"hev"|"ev", optimise_for: "balanced" }
200
  { "route": [ { "<value>": <LineString> }, ... ] }
```

Any other response shape is treated as "no routes yet" and logged with `console.warn`.

## Configuration

Copy `.env.example` to `.env` in this folder:

| Variable | Default | Meaning |
|---|---|---|
| `VITE_MAPBOX_TOKEN` | none (the map won't load) | Mapbox public token |
| `VITE_API_BASE_URL` | `http://localhost:8000` | API base URL as the browser sees it |

The Docker image copies this folder, `.env` included, and runs the Vite dev
server on port 5173.

## Commands

```
npm ci
npm run dev       # http://localhost:5173
npm test          # node:test unit tests for routeApi and routeSelection
npm run lint
npm run build
```
