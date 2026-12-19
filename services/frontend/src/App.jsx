import { useMemo, useRef, useState } from 'react';
import Map, { Marker } from 'react-map-gl';
import 'mapbox-gl/dist/mapbox-gl.css';

import { API_BASE_URL, INITIAL_VIEW, MAPBOX_TOKEN } from './config.js';
import { fetchRoutes } from './api/routeApi.js';
import { selectRoutes } from './routeSelection.js';
import { useGeocoders } from './hooks/useGeocoders.js';
import { useRouteLayers } from './hooks/useRouteLayers.js';
import ControlPanel from './components/ControlPanel.jsx';
import AnalyticsCard from './components/AnalyticsCard.jsx';

// Placeholder until the backend returns per-route savings.
const NO_ANALYTICS = { co2: 0, fuel: 0, minutesAdded: 0 };

const inputKey = (origin, destination, vehicle) => JSON.stringify([origin, destination, vehicle]);

function App() {
  const [viewState, setViewState] = useState(INITIAL_VIEW);
  const [map, setMap] = useState(null);

  const [originCoords, setOriginCoords] = useState(null);
  const [destinationCoords, setDestinationCoords] = useState(null);
  const [urgency, setUrgency] = useState(50);
  const [vehicle, setVehicle] = useState('petrol');
  const [loading, setLoading] = useState(false);

  // Routes are kept with the inputs they were fetched for; changing a pin or
  // the vehicle hides them until "Find route" is pressed again.
  const [result, setResult] = useState({ key: null, routes: [] });
  const currentKey = inputKey(originCoords, destinationCoords, vehicle);

  // The slider picks from routes in memory (no API call).
  const { fastest, selected } = useMemo(
    () => selectRoutes(result.key === currentKey ? result.routes : [], urgency),
    [result, currentKey, urgency],
  );

  const originRef = useRef(null);
  const destinationRef = useRef(null);
  useGeocoders(map, MAPBOX_TOKEN, [
    { ref: originRef, placeholder: 'Search source...', onPick: setOriginCoords },
    { ref: destinationRef, placeholder: 'Search destination...', onPick: setDestinationCoords },
  ]);
  useRouteLayers(map, fastest, selected);

  const handleFindRoute = async () => {
    if (!originCoords || !destinationCoords) return;
    setLoading(true);
    try {
      const found = await fetchRoutes(originCoords, destinationCoords, vehicle, { baseUrl: API_BASE_URL });
      setResult({ key: currentKey, routes: found });
    } catch (err) {
      console.error('Route fetch failed', err);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="relative w-screen h-screen overflow-hidden">
      <Map
        {...viewState}
        onMove={(evt) => setViewState(evt.viewState)}
        onLoad={(evt) => setMap(evt.target)}
        mapStyle="mapbox://styles/mapbox/standard"
        mapboxAccessToken={MAPBOX_TOKEN}
        style={{ width: '100%', height: '100%' }}
      >
        {originCoords && (
          <Marker longitude={originCoords.longitude} latitude={originCoords.latitude} anchor="bottom" color="#3b82f6" />
        )}
        {destinationCoords && (
          <Marker longitude={destinationCoords.longitude} latitude={destinationCoords.latitude} anchor="bottom" color="#22c55e" />
        )}
      </Map>

      <ControlPanel
        originRef={originRef}
        destinationRef={destinationRef}
        vehicle={vehicle}
        onVehicleChange={setVehicle}
        urgency={urgency}
        onUrgencyChange={setUrgency}
        onFindRoute={handleFindRoute}
        canFindRoute={Boolean(originCoords && destinationCoords)}
        loading={loading}
      />

      {originCoords && destinationCoords && <AnalyticsCard analytics={NO_ANALYTICS} />}
    </div>
  );
}

export default App;
