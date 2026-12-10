import { useEffect } from 'react';
import MapboxGeocoder from '@mapbox/mapbox-gl-geocoder';
import mapboxgl from 'mapbox-gl';
import '@mapbox/mapbox-gl-geocoder/dist/mapbox-gl-geocoder.css';

const toCoords = (e) => ({ longitude: e.result.center[0], latitude: e.result.center[1] });

// Mounts a Mapbox search box into each container; reports picks via onPick / onClear.
export function useGeocoders(map, accessToken, fields) {
  useEffect(() => {
    if (!map) return;
    const mounted = fields.map(({ ref, placeholder, onPick }) => {
      const container = ref.current;
      if (!container) return null;
      container.innerHTML = '';
      const geocoder = new MapboxGeocoder({ accessToken, mapboxgl, placeholder, marker: false });
      geocoder.on('result', (e) => onPick(toCoords(e)));
      geocoder.on('clear', () => onPick(null));
      container.appendChild(geocoder.onAdd(map));
      return container;
    });
    return () => mounted.forEach((container) => { if (container) container.innerHTML = ''; });
    // fields are stable refs and state setters; re-mount only for a new map or token
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [map, accessToken]);
}
