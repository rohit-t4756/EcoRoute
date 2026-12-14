// Shows zeros until the backend supplies real numbers.
export default function AnalyticsCard({ analytics }) {
  return (
    <div className="absolute bottom-6 left-1/2 -translate-x-1/2 z-10 w-[92%] max-w-xl rounded-2xl bg-gray-900/85 backdrop-blur-md border border-white/10 shadow-2xl p-5">
      <div className="flex items-center justify-between mb-4">
        <h2 className="text-sm font-semibold text-green-400">Your eco impact</h2>
        <div className="flex gap-3 text-xs text-gray-400">
          <span className="flex items-center gap-1">
            <span className="w-3 h-1 rounded bg-slate-500"></span>Fastest
          </span>
          <span className="flex items-center gap-1">
            <span className="w-3 h-1 rounded bg-green-500"></span>Eco
          </span>
        </div>
      </div>
      <div className="grid grid-cols-3 gap-3 text-center">
        <div className="rounded-xl bg-white/5 py-3">
          <p className="text-xl font-bold text-white">{analytics.co2} g</p>
          <p className="text-[11px] text-gray-400 mt-1">CO₂ avoided</p>
        </div>
        <div className="rounded-xl bg-white/5 py-3">
          <p className="text-xl font-bold text-white">{analytics.fuel} ml</p>
          <p className="text-[11px] text-gray-400 mt-1">Fuel saved</p>
        </div>
        <div className="rounded-xl bg-white/5 py-3">
          <p className="text-xl font-bold text-green-400">{analytics.minutesAdded} min</p>
          <p className="text-[11px] text-gray-400 mt-1">Time added</p>
        </div>
      </div>
    </div>
  );
}
