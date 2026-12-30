# services/frontend — EcoRoute web app (React + Vite + Mapbox)

```
src/
├── config.js              VITE_* env vars: API base URL, Mapbox token, initial view
├── api/routeApi.js        the backend HTTP contract (request + response parsing)
├── routeSelection.js      slider logic and savings against the fastest route (pure)
├── hooks/useGeocoders.js  Mapbox search boxes
├── hooks/useRouteLayers.js map line layers
├── components/            ControlPanel, AnalyticsCard, Attribution
└── App.jsx                state and wiring only
```

## Interface to the backend

`src/api/routeApi.js` is the only file that knows the API. If the API changes,
edit it there; the rest of the UI only sees what `parseRouteResponse` returns.

### Request

```
POST {VITE_API_URL}/api/v1/route
{ "start_lon": …, "start_lat": …, "end_lon": …, "end_lat": …, "profile": "car_medium_petrol" }
```

`profile` is an engine profile id. The UI sends `car_medium_petrol`, `car_medium_diesel`,
`car_medium_hev` or `car_medium_bev`. It sends no preference: the slider picks from the
returned routes without another request.

### Response: a GeoJSON FeatureCollection

One `Feature` per route, in the engine's order (lowest impact first). `properties` is the
engine's route object without `geometry`; the other engine fields sit beside `features`
([fields](../engine/docs/data_contracts.md#the---serve-protocol-json-lines)).

```json
{
  "type": "FeatureCollection",
  "features": [
    {
      "type": "Feature",
      "geometry": { "type": "LineString", "coordinates": [[10.25, 20.5], [10.75, 21.0]] },
      "properties": {
        "tags": ["lowest_impact"],
        "p": [0.25, 0.1, 0.0],
        "distance_m": 7992.6,
        "time_s": { "mean": 789.9, "lo": 676.9, "hi": 902.9, "sd": 88.2 },
        "impact": { "mean": 1597.7, "lo": 1225.1, "hi": 1970.4, "sd": 290.8 },
        "energy": [{ "carrier": "fuel", "amount": { "mean": 0.681, "lo": 0.522, "hi": 0.839, "unit": "L" } }],
        "eco": { "label": false, "saving": 52.6 }
      }
    }
  ],
  "profile": { "id": "car_medium_petrol", "impact_kind": "co2_g", "validation_status": "validated …" },
  "warnings": []
}
```

- **Coordinates are `[lon, lat]`** in GeoJSON. The engine uses `[lat, lon]`, so the API swaps them.
- `impact_kind` is `co2_g` or `energy_mj`. With `energy_mj` the UI shows energy and no CO2.

### Errors: Problem Details (RFC 9457)

`Content-Type: application/problem+json`, with the engine's error `code` as an extra field:

```json
{ "type": "about:blank", "title": "No route", "status": 404, "detail": "…", "code": "no_route" }
```

The UI has its own text for `origin_off_road`, `destination_off_road`, `no_route`,
`unknown_profile` and `no_active_dataset`. Statuses 429 and 503 read as "busy, try again".

## Configuration

Copy `.env.example` to `.env` in this folder:

| Variable | Default | Meaning |
|---|---|---|
| `VITE_MAPBOX_TOKEN` | none (the map won't load) | Mapbox public token |
| `VITE_API_URL` | `http://localhost:8000` | API base URL as the browser sees it |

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
