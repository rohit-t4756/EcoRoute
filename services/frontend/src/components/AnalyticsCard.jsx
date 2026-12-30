const round = (x, digits = 0) => {
  const r = Number(x.toFixed(digits));
  return Object.is(r, -0) ? 0 : r;
};

const formatAmount = ({ unit, amount }) =>
  unit === 'L' ? `${round(amount * 1000)} ml` : `${round(amount, 2)} ${unit}`;

function Tile({ value, label, accent = false }) {
  return (
    <div className="rounded-xl bg-white/5 py-3">
      <p className={`text-xl font-bold ${accent ? 'text-green-400' : 'text-white'}`}>{value}</p>
      <p className="text-[11px] text-gray-400 mt-1">{label}</p>
    </div>
  );
}

// comparison: from compareRoutes, the selected route against the fastest one.
export default function AnalyticsCard({ comparison, validated }) {
  const { co2SavedG, energySaved, minutesAdded, isFastest, ecoLabel } = comparison;
  return (
    <div className="absolute bottom-10 left-1/2 -translate-x-1/2 z-10 w-[92%] max-w-xl rounded-2xl bg-gray-900/85 backdrop-blur-md border border-white/10 shadow-2xl p-5">
      <div className="flex items-center justify-between mb-4">
        <h2 className="text-sm font-semibold text-green-400">
          {isFastest ? 'This is the fastest route' : 'Compared with the fastest route'}
          {ecoLabel && <span className="ml-2 rounded bg-green-500 px-2 py-0.5 text-[11px] text-gray-900">Eco</span>}
        </h2>
        <div className="flex gap-3 text-xs text-gray-400">
          <span className="flex items-center gap-1">
            <span className="w-3 h-1 rounded bg-slate-500"></span>Fastest
          </span>
          <span className="flex items-center gap-1">
            <span className="w-3 h-1 rounded bg-green-500"></span>Selected
          </span>
        </div>
      </div>
      <div className={`grid gap-3 text-center ${co2SavedG === null ? 'grid-cols-2' : 'grid-cols-3'}`}>
        {co2SavedG !== null && <Tile value={`${round(co2SavedG)} g`} label="CO₂ saved" />}
        <Tile value={energySaved.map(formatAmount).join(' + ') || '–'} label="Energy saved" />
        <Tile value={`${round(minutesAdded, 1)} min`} label="Time added" accent />
      </div>
      {validated === false && (
        <p className="mt-3 text-[11px] text-gray-400">
          Estimates for this vehicle come from physics only and haven&apos;t been checked against real driving data.
        </p>
      )}
    </div>
  );
}
