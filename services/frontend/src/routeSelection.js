// Pure slider logic: which in-memory route each map line shows.
// routes: [{ value, geometry }] sorted ascending; urgency: 0 (eco) .. 100 (speed).
export function selectRoutes(routes, urgency) {
  if (!routes || routes.length === 0) return { fastest: null, selected: null };
  const min = routes[0].value;
  const max = routes[routes.length - 1].value;
  const target = min + (urgency / 100) * (max - min);
  const selected = routes.reduce((best, r) =>
    Math.abs(r.value - target) < Math.abs(best.value - target) ? r : best
  );
  return { fastest: routes[routes.length - 1].geometry, selected: selected.geometry };
}
