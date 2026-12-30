// Credits the routing data; Mapbox credits its own map tiles.
const link = 'underline hover:text-white';

export default function Attribution() {
  return (
    <p className="absolute bottom-0 left-1/2 -translate-x-1/2 z-10 max-w-[60%] rounded-t bg-gray-900/85 px-2 py-1 text-center text-[11px] text-gray-300">
      Roads © <a className={link} href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>
      {' · '}Weather by <a className={link} href="https://open-meteo.com/">Open-Meteo</a>{' '}
      (<a className={link} href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>)
      {' · '}Elevation: Copernicus DEM
    </p>
  );
}
