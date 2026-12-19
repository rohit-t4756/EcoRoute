// Runtime configuration from Vite env vars (VITE_*), see .env.example.
// Nothing environment-specific is hard-coded elsewhere in src/.
export const API_BASE_URL = (import.meta.env.VITE_API_URL || 'http://localhost:8000').replace(/\/+$/, '');
export const MAPBOX_TOKEN = import.meta.env.VITE_MAPBOX_TOKEN || '';

// Whole-world view: EcoRoute is not tied to any city or country.
export const INITIAL_VIEW = { longitude: 0, latitude: 20, zoom: 1.5 };
