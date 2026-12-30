// Pure slider and comparison logic over the routes already in memory.

const distanceTo = (route, p) => Math.min(...route.levels.map((level) => Math.abs(level - p)));

// routes: from parseRouteResponse, lowest impact first; urgency: 0 (eco) .. 100 (speed).
// The slider position is the engine's trade-off p: show the route made for the
// nearest p. On a tie the greener route wins, because it comes first.
export function selectRoutes(routes, urgency) {
  if (!routes || routes.length === 0) return { fastest: null, selected: null };
  const p = urgency / 100;
  return {
    fastest: routes.find((r) => r.tags.includes('fastest')) ?? routes[routes.length - 1],
    selected: routes.reduce((best, r) => (distanceTo(r, p) < distanceTo(best, p) ? r : best)),
  };
}

// What the selected route saves against the fastest one.
export function compareRoutes(selected, fastest, impactKind) {
  if (!selected || !fastest) return null;
  // Fuel in litres, electricity in kWh, ... : one entry per unit
  const saved = {};
  for (const e of fastest.energy) saved[e.unit] = (saved[e.unit] ?? 0) + e.mean;
  for (const e of selected.energy) saved[e.unit] = (saved[e.unit] ?? 0) - e.mean;
  return {
    co2SavedG: impactKind === 'co2_g' ? fastest.impact - selected.impact : null,
    energySaved: Object.entries(saved).map(([unit, amount]) => ({ unit, amount })),
    minutesAdded: (selected.timeS - fastest.timeS) / 60,
    isFastest: selected === fastest,
    ecoLabel: selected.ecoLabel,
  };
}
