import { test } from 'node:test';
import assert from 'node:assert/strict';
import { compareRoutes, selectRoutes } from './routeSelection.js';

const route = (levels, tags, timeS, impact, energy) => ({ levels, tags, timeS, impact, energy, ecoLabel: false });
const litres = (mean) => [{ carrier: 'fuel', unit: 'L', mean }];
// Shape and values like a real engine reply: lowest impact first.
const eco = route([0.25, 0.1, 0], ['lowest_impact'], 790, 1598, litres(0.68));
const mid = route([0.5, 0.5], ['selected'], 771, 1613, litres(0.69));
const fast = route([1, 0.9, 0.75], ['fastest'], 761, 1650, litres(0.7));
const routes = [eco, mid, fast];

test('no routes selects nothing', () => {
  assert.deepEqual(selectRoutes([], 50), { fastest: null, selected: null });
  assert.equal(compareRoutes(null, null, 'co2_g'), null);
});

test('the gray line is always the fastest route', () => {
  for (const urgency of [0, 50, 100]) assert.equal(selectRoutes(routes, urgency).fastest, fast);
});

test('the slider picks the route made for the nearest trade-off', () => {
  const picks = { 0: eco, 30: eco, 45: mid, 60: mid, 70: fast, 100: fast };
  for (const [urgency, expected] of Object.entries(picks)) {
    assert.equal(selectRoutes(routes, Number(urgency)).selected, expected, `urgency ${urgency}`);
  }
});

test('a tie goes to the greener route', () => {
  const a = route([0.25], [], 2, 1, []);
  const b = route([0.75], ['fastest'], 1, 2, []);
  assert.equal(selectRoutes([a, b], 50).selected, a);
});

test('a single route is both lines', () => {
  assert.deepEqual(selectRoutes([fast], 10), { fastest: fast, selected: fast });
});

test('compareRoutes reports savings against the fastest route', () => {
  const c = compareRoutes(eco, fast, 'co2_g');
  assert.equal(c.co2SavedG, 52);
  assert.equal(c.energySaved.length, 1);
  assert.equal(c.energySaved[0].unit, 'L');
  assert.ok(Math.abs(c.energySaved[0].amount - 0.02) < 1e-9);
  assert.ok(Math.abs(c.minutesAdded - 29 / 60) < 1e-9);
  assert.equal(c.isFastest, false);
});

test('compareRoutes gives no CO2 figure when the impact is energy', () => {
  assert.equal(compareRoutes(eco, fast, 'energy_mj').co2SavedG, null);
});
