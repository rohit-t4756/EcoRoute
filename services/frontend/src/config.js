// Runtime configuration from Vite env vars (VITE_*), see .env.example.
// Nothing environment-specific is hard-coded elsewhere in src/.
export const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000').replace(/\/+$/, '');
export const MAPBOX_TOKEN = import.meta.env.VITE_MAPBOX_TOKEN || '';

export const INITIAL_VIEW = { longitude: 73.8567, latitude: 18.5204, zoom: 12 }; // Pune
