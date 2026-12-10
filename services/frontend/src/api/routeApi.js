// The only module that knows the backend's HTTP contract. When the API
// changes, update buildRouteRequest / parseRouteResponse here; the UI only
// sees the normalised shape: [{ value: number, geometry: GeoJSON LineString }]
// sorted ascending (lowest value = most eco, highest = fastest).

export const ROUTE_PATH = '/api/v1/route';

// UI vehicle choice -> backend VehicleEnum value
export const VEHICLE_MAP = { petrol: 'ice', diesel: 'ice', hybrid: 'hev', electric: 'ev' };

export function buildRouteRequest(origin, destination, vehicle) {
  if (!(vehicle in VEHICLE_MAP)) throw new Error(`Unknown vehicle: ${vehicle}`);
  return {
    start_lon: origin.longitude,
    start_lat: origin.latitude,
    end_lon: destination.longitude,
    end_lat: destination.latitude,
    vehicle_type: VEHICLE_MAP[vehicle],
    optimise_for: 'balanced', // placeholder: remove once backend no longer requires it
  };
}

// Expected backend format:
// { "route": [ { "1": LineString }, { "5": LineString }, { "10": LineString } ] }
// Anything else yields [] (the backend may still return a placeholder).
export function parseRouteResponse(data) {
  if (!data || !Array.isArray(data.route)) return [];
  return data.route
    .map((item) => {
      const [key, geometry] = Object.entries(item)[0] ?? [];
      return { value: Number(key), geometry };
    })
    .filter((r) => Number.isFinite(r.value) && r.geometry)
    .sort((a, b) => a.value - b.value);
}

export async function fetchRoutes(origin, destination, vehicle, { baseUrl, fetchImpl = fetch } = {}) {
  const res = await fetchImpl(`${baseUrl}${ROUTE_PATH}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(buildRouteRequest(origin, destination, vehicle)),
  });
  if (!res.ok) throw new Error(`Backend error ${res.status}`);
  const data = await res.json();
  const routes = parseRouteResponse(data);
  if (routes.length === 0) console.warn('Backend did not return a route list:', data);
  return routes;
}
