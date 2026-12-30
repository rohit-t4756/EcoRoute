// The only module that knows the backend's HTTP contract (see README.md). When
// the API changes, update buildRouteRequest / parseRouteResponse here; the UI
// only sees { routes, profile, warnings } in the shape built below.

export const ROUTE_PATH = '/api/v1/route';

// UI vehicle choice -> engine profile id
export const PROFILES = {
  petrol: 'car_medium_petrol',
  diesel: 'car_medium_diesel',
  hybrid: 'car_medium_hev',
  electric: 'car_medium_bev',
};

// Problem Details `code` -> what the user can do about it
const ERROR_MESSAGES = {
  origin_off_road: 'The start point is too far from any road we cover.',
  destination_off_road: 'The destination is too far from any road we cover.',
  no_route: 'No drivable route connects these two points.',
  unknown_profile: "This vehicle isn't available right now.",
  no_active_dataset: 'Routing is starting up. Try again in a moment.',
};

export class RouteApiError extends Error {
  constructor(message, { status, code } = {}) {
    super(message);
    this.name = 'RouteApiError';
    this.status = status;
    this.code = code;
  }
}

export function buildRouteRequest(origin, destination, vehicle) {
  if (!Object.hasOwn(PROFILES, vehicle)) throw new Error(`Unknown vehicle: ${vehicle}`);
  return {
    start_lon: origin.longitude,
    start_lat: origin.latitude,
    end_lon: destination.longitude,
    end_lat: destination.latitude,
    profile: PROFILES[vehicle],
  };
}

function parseFeature({ geometry, properties } = {}) {
  if (geometry?.type !== 'LineString' || !Array.isArray(properties?.p) || properties.p.length === 0) return null;
  return {
    geometry,
    levels: properties.p, // trade-offs that produced this route: 0 = lowest impact, 1 = fastest
    tags: properties.tags ?? [],
    distanceM: properties.distance_m,
    timeS: properties.time_s?.mean,
    impact: properties.impact?.mean,
    energy: (properties.energy ?? []).map((e) => ({ carrier: e.carrier, ...e.amount })),
    ecoLabel: properties.eco?.label === true,
  };
}

// GeoJSON FeatureCollection, one Feature per route, lowest impact first.
export function parseRouteResponse(data) {
  const features = data?.type === 'FeatureCollection' && Array.isArray(data.features) ? data.features : [];
  return {
    routes: features.map(parseFeature).filter(Boolean),
    profile: {
      impactKind: data?.profile?.impact_kind ?? null, // 'co2_g' | 'energy_mj'
      validated: data?.profile ? !/unvalidated/i.test(data.profile.validation_status ?? 'unvalidated') : null,
    },
    warnings: data?.warnings ?? [],
  };
}

async function toError(res) {
  let problem = {};
  try {
    problem = (await res.json()) ?? {};
  } catch {
    // not JSON, for example a proxy's error page
  }
  const { status } = res;
  const fallback =
    status === 429 || status === 503
      ? 'EcoRoute is busy. Try again in a moment.'
      : `Something went wrong (error ${status}). Try again.`;
  return new RouteApiError(ERROR_MESSAGES[problem.code] ?? fallback, { status, code: problem.code });
}

export async function fetchRoutes(origin, destination, vehicle, { baseUrl, fetchImpl = fetch } = {}) {
  let res;
  try {
    res = await fetchImpl(`${baseUrl}${ROUTE_PATH}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(buildRouteRequest(origin, destination, vehicle)),
    });
  } catch (err) {
    if (err instanceof TypeError) throw new RouteApiError("Can't reach EcoRoute. Check your connection.");
    throw err;
  }
  if (!res.ok) throw await toError(res);
  const parsed = parseRouteResponse(await res.json());
  if (parsed.routes.length === 0) throw new RouteApiError('EcoRoute returned no usable route.');
  return parsed;
}
