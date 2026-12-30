import { test } from 'node:test';
import assert from 'node:assert/strict';
import { buildRouteRequest, fetchRoutes, parseRouteResponse, RouteApiError, ROUTE_PATH } from './routeApi.js';

// Arbitrary synthetic coordinates (no real place).
const origin = { longitude: 10.25, latitude: 20.5 };
const destination = { longitude: 10.75, latitude: 21.0 };

const feature = (p, tags, extra = {}) => ({
  type: 'Feature',
  geometry: { type: 'LineString', coordinates: [[10.25, 20.5], [10.75, 21]] },
  properties: {
    p, tags, distance_m: 8000,
    time_s: { mean: 790, lo: 677, hi: 903, sd: 88 },
    impact: { mean: 1598, lo: 1225, hi: 1970, sd: 291 },
    energy: [{ carrier: 'fuel', fuel: 'gasoline', amount: { mean: 0.68, lo: 0.52, hi: 0.84, unit: 'L' } }],
    eco: { label: true, saving: 53 },
    ...extra,
  },
});
const collection = (features, extra = {}) => ({
  type: 'FeatureCollection',
  features,
  profile: { id: 'car_medium_petrol', impact_kind: 'co2_g', validation_status: 'validated vs real measurements' },
  warnings: [],
  ...extra,
});
const reply = (status, body) => async () => ({ ok: status < 400, status, json: async () => body });
const options = (fetchImpl) => ({ baseUrl: '', fetchImpl });

test('buildRouteRequest sends the pins and a real engine profile', () => {
  assert.deepEqual(buildRouteRequest(origin, destination, 'diesel'), {
    start_lon: 10.25, start_lat: 20.5, end_lon: 10.75, end_lat: 21.0, profile: 'car_medium_diesel',
  });
});

test('buildRouteRequest rejects an unknown vehicle', () => {
  for (const v of ['rocket', 'toString']) {
    assert.throws(() => buildRouteRequest(origin, destination, v), /Unknown vehicle/);
  }
});

test('parseRouteResponse keeps the backend order and the fields the UI uses', () => {
  const { routes, profile } = parseRouteResponse(collection([feature([0], ['lowest_impact']), feature([1], ['fastest'])]));
  assert.deepEqual(routes.map((r) => r.levels), [[0], [1]]);
  assert.deepEqual(routes[0], {
    geometry: feature([0], []).geometry, levels: [0], tags: ['lowest_impact'], distanceM: 8000, timeS: 790,
    impact: 1598, energy: [{ carrier: 'fuel', mean: 0.68, lo: 0.52, hi: 0.84, unit: 'L' }], ecoLabel: true,
  });
  assert.deepEqual(profile, { impactKind: 'co2_g', validated: true });
});

test('parseRouteResponse flags unvalidated vehicles', () => {
  const profile = { impact_kind: 'energy_mj', validation_status: 'physics-only, unvalidated' };
  assert.deepEqual(parseRouteResponse(collection([], { profile })).profile, { impactKind: 'energy_mj', validated: false });
});

test('parseRouteResponse ignores anything that is not a route', () => {
  for (const bad of [null, {}, 'x', { route: [] }, { type: 'FeatureCollection' }]) {
    assert.deepEqual(parseRouteResponse(bad).routes, []);
  }
  const noGeometry = { ...feature([0], []), geometry: null };
  assert.deepEqual(parseRouteResponse(collection([noGeometry, {}, feature([], [])])).routes, []);
});

test('fetchRoutes posts JSON to baseUrl + ROUTE_PATH and parses the reply', async () => {
  const calls = [];
  const fetchImpl = async (url, init) => {
    calls.push({ url, init });
    return { ok: true, status: 200, json: async () => collection([feature([0, 1], ['fastest'])]) };
  };
  const { routes } = await fetchRoutes(origin, destination, 'petrol', { baseUrl: 'http://api:8000', fetchImpl });
  assert.equal(calls[0].url, `http://api:8000${ROUTE_PATH}`);
  assert.equal(calls[0].init.method, 'POST');
  assert.equal(JSON.parse(calls[0].init.body).profile, 'car_medium_petrol');
  assert.equal(routes.length, 1);
});

test('fetchRoutes explains a Problem Details error by its code', async () => {
  const problem = { type: 'about:blank', title: 'No route', status: 404, code: 'no_route', detail: 'internal wording' };
  await assert.rejects(fetchRoutes(origin, destination, 'petrol', options(reply(404, problem))), (err) => {
    assert.ok(err instanceof RouteApiError);
    assert.equal(err.code, 'no_route');
    assert.match(err.message, /No drivable route/);
    return true;
  });
});

test('fetchRoutes copes with errors that are not Problem Details', async () => {
  const html = async () => ({ ok: false, status: 503, json: async () => { throw new SyntaxError('<html>'); } });
  await assert.rejects(fetchRoutes(origin, destination, 'petrol', options(html)), /busy/);
  await assert.rejects(fetchRoutes(origin, destination, 'petrol', options(reply(500, null))), /error 500/);
  const offline = async () => { throw new TypeError('fetch failed'); };
  await assert.rejects(fetchRoutes(origin, destination, 'petrol', options(offline)), /Can't reach/);
});

test('fetchRoutes rejects a success without routes', async () => {
  await assert.rejects(fetchRoutes(origin, destination, 'petrol', options(reply(200, collection([])))), /no usable route/);
});
