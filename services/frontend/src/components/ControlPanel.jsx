const urgencyLabel = (u) => (u < 33 ? 'Eco focused' : u < 67 ? 'Balanced' : 'Speed focused');

export default function ControlPanel({
  originRef, destinationRef, vehicle, onVehicleChange, urgency, onUrgencyChange,
  onFindRoute, canFindRoute, loading, error,
}) {
  return (
    <div className="absolute top-5 left-5 w-80 z-10 rounded-2xl bg-gray-900/85 backdrop-blur-md border border-white/10 shadow-2xl p-6">
      <div className="mb-6">
        <h1 className="text-2xl font-bold text-green-400">EcoRoute</h1>
        <p className="text-xs text-gray-400 mt-1">Greener routes, at your pace</p>
      </div>

      <div className="mb-4 relative z-30">
        <label className="flex items-center gap-2 text-xs font-medium uppercase tracking-wider text-gray-400 mb-2">
          <span className="w-2 h-2 rounded-full bg-blue-500"></span> Source
        </label>
        <div ref={originRef}></div>
      </div>

      <div className="mb-4 relative z-20">
        <label className="flex items-center gap-2 text-xs font-medium uppercase tracking-wider text-gray-400 mb-2">
          <span className="w-2 h-2 rounded-full bg-green-500"></span> Destination
        </label>
        <div ref={destinationRef}></div>
      </div>

      {/* VEHICLE SELECTOR */}
      <div className="mb-6">
        <label className="block text-xs font-medium uppercase tracking-wider text-gray-400 mb-2">
          Vehicle
        </label>
        <select
          value={vehicle}
          onChange={(e) => onVehicleChange(e.target.value)}
          className="w-full h-[42px] px-3 rounded-[10px] bg-white text-black text-sm outline-none cursor-pointer"
        >
          <option value="petrol">Petrol</option>
          <option value="diesel">Diesel</option>
          <option value="hybrid">Hybrid</option>
          <option value="electric">Electric (EV)</option>
        </select>
      </div>

      {/* URGENCY SLIDER */}
      <div className="pt-5 border-t border-white/10">
        <div className="flex justify-between items-center mb-3">
          <label className="text-xs font-medium uppercase tracking-wider text-gray-400">Urgency</label>
          <span className="text-xs font-semibold text-green-400">{urgencyLabel(urgency)}</span>
        </div>

        <input
          type="range"
          min="0"
          max="100"
          value={urgency}
          onChange={(e) => onUrgencyChange(Number(e.target.value))}
          className="urgency-slider w-full"
          style={{
            background: `linear-gradient(to right, #22c55e ${urgency}%, rgba(255,255,255,0.15) ${urgency}%)`,
          }}
        />

        <div className="flex justify-between text-xs text-gray-500 mt-2">
          <span>Max Eco</span>
          <span>Pure Speed</span>
        </div>
      </div>

      {/* FIND ROUTE BUTTON */}
      <button
        onClick={onFindRoute}
        disabled={!canFindRoute || loading}
        className="mt-6 w-full h-[44px] rounded-[10px] bg-green-500 hover:bg-green-400 text-gray-900 text-sm font-semibold transition cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
      >
        {loading ? 'Finding route...' : 'Find route'}
      </button>
      {error && <p role="alert" className="mt-3 text-sm text-red-300">{error}</p>}
    </div>
  );
}
