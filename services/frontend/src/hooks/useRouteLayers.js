import { useEffect } from 'react';

const EMPTY = { type: 'LineString', coordinates: [] };
const feature = (geometry) => ({ type: 'Feature', geometry: geometry || EMPTY });

// Gray "fastest" line under a green "selected" line; data updates without remounting the map.
export function useRouteLayers(map, fastest, selected) {
  useEffect(() => {
    if (!map || map.getSource('fastest')) return;
    map.addSource('fastest', { type: 'geojson', data: feature(null) });
    map.addSource('eco', { type: 'geojson', data: feature(null) });
    map.addLayer({
      id: 'fastest-line', type: 'line', source: 'fastest',
      layout: { 'line-cap': 'round', 'line-join': 'round' },
      paint: { 'line-color': '#64748b', 'line-width': 5, 'line-opacity': 0.8 },
    });
    map.addLayer({
      id: 'eco-line', type: 'line', source: 'eco',
      layout: { 'line-cap': 'round', 'line-join': 'round' },
      paint: { 'line-color': '#22c55e', 'line-width': 6 },
    });
  }, [map]);

  useEffect(() => {
    if (!map || !map.getSource('fastest')) return;
    map.getSource('fastest').setData(feature(fastest));
    map.getSource('eco').setData(feature(selected));
  }, [map, fastest, selected]);
}
