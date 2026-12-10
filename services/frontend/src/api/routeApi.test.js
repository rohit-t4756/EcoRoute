import { test } from 'node:test';
import assert from 'node:assert/strict';
import { buildRouteRequest, parseRouteResponse, fetchRoutes, ROUTE_PATH } from './routeApi.js';

const origin = { longitude: 73.844, latitude: 18.513 };
const destination = { longitude: 73.868, latitude: 18.537 };
const line = (n) => ({ type: 'LineString', coordinates: [[n, n], [n + 1, n + 1]] });

test('buildRouteRequest maps pins and vehicle to the backend fields', () => {
  assert.deepEqual(buildRouteRequest(origin, destination, 'electric'), {
    start_lon: 73.844, start_lat: 18.513, end_lon: 73.868, end_lat: 18.537,
    vehicle_type: 'ev', optimise_for: 'balanced',
  });
});

test('buildRouteRequest rejects an unknown vehicle', () => {
  assert.throws(() => buildRouteRequest(origin, destination, 'rocket'), /Unknown vehicle/);
});

test('parseRouteResponse normalises and sorts the route list', () => {
  const data = { route: [{ 10: line(3) }, { 1: line(1) }, { 5: line(2) }] };
  assert.deepEqual(parseRouteResponse(data).map((r) => r.value), [1, 5, 10]);
  assert.deepEqual(parseRouteResponse(data)[0].geometry, line(1));
});

test('parseRouteResponse returns [] for placeholders and bad items', () => {
  assert.deepEqual(parseRouteResponse({ route: 'not yet' }), []);
  assert.deepEqual(parseRouteResponse(null), []);
  assert.deepEqual(parseRouteResponse({ route: [{}, { x: line(1) }] }), []);
});

test('fetchRoutes posts JSON to baseUrl + ROUTE_PATH and parses the reply', async () => {
  const calls = [];
  const fetchImpl = async (url, init) => {
    calls.push({ url, init });
    return { ok: true, json: async () => ({ route: [{ 2: line(2) }, { 1: line(1) }] }) };
  };
  const routes = await fetchRoutes(origin, destination, 'petrol', { baseUrl: 'http://api:8000', fetchImpl });
  assert.equal(calls[0].url, `http://api:8000${ROUTE_PATH}`);
  assert.equal(calls[0].init.method, 'POST');
  assert.equal(JSON.parse(calls[0].init.body).vehicle_type, 'ice');
  assert.deepEqual(routes.map((r) => r.value), [1, 2]);
});

test('fetchRoutes throws on an HTTP error', async () => {
  const fetchImpl = async () => ({ ok: false, status: 503 });
  await assert.rejects(fetchRoutes(origin, destination, 'petrol', { baseUrl: '', fetchImpl }), /503/);
});
