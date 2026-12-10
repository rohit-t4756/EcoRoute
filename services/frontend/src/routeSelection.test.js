import { test } from 'node:test';
import assert from 'node:assert/strict';
import { selectRoutes } from './routeSelection.js';

const routes = [{ value: 1, geometry: 'eco' }, { value: 5, geometry: 'mid' }, { value: 10, geometry: 'fast' }];

test('no routes selects nothing', () => {
  assert.deepEqual(selectRoutes([], 50), { fastest: null, selected: null });
});

test('the gray line is always the fastest route', () => {
  for (const urgency of [0, 50, 100]) assert.equal(selectRoutes(routes, urgency).fastest, 'fast');
});

test('the slider picks the nearest route', () => {
  assert.equal(selectRoutes(routes, 0).selected, 'eco');
  assert.equal(selectRoutes(routes, 45).selected, 'mid');
  assert.equal(selectRoutes(routes, 100).selected, 'fast');
});

test('a single route is both lines', () => {
  assert.deepEqual(selectRoutes([{ value: 3, geometry: 'only' }], 70), { fastest: 'only', selected: 'only' });
});
