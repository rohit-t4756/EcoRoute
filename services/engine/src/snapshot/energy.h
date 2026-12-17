// Energy snapshot (ecoroute.energy/1, written by `python -m ecoroute_energy run-once`):
// per-edge time and per-(profile, carrier) energy channels, per-turn deltas, per-profile
// validation status, sigma_sys and cold-start table.
#pragma once
#include <map>
#include <memory>
#include <optional>
#include <string>
#include <vector>

#include "common/columns.h"
#include "graph/graph.h"

namespace ecoroute {

struct Channel {
  int row = 0;
  std::string profile, carrier, fuel, boundary;
  std::optional<double> co2_g_per_mj;  // none: no sourced factor (LPG) or no grid factor configured
  std::string co2_note;
  std::string sale_unit;               // fuel: L or kg
  double lhv_mj_per_sale_unit = 0.0;   // fuel only
  double kwh_per_mj = 1.0 / 3.6;       // grid only
};

struct ProfileInfo {
  std::string id, vehicle_class, powertrain, kind, validation_status, sigma_sys_source;
  double sigma_sys = 0.0;
  std::vector<int> channels;
  bool co2_available = false, charge_sustaining = false;
  std::vector<double> cold_start_fuel_mj;  // per EnergySnapshot::cold_start_temps_c
  std::string cold_start_source;
};

struct EnergySnapshot {
  std::string dir, version, graph_version, edge_order_sha256, turn_order_sha256;
  std::string valid_from_utc, valid_until_utc, weather_source;
  bool weather_fallback = false;
  bool validation_matches = true;
  std::size_t n_edges = 0, n_turns = 0, n_channels = 0;
  double time_sigma_spatial = 0.0;
  Column<float> time_mean, time_p10, time_p90, stops_mean, temp_c, turn_time_delta;
  Column<float> energy_mean, energy_p10, energy_p90, turn_energy_delta;  // channels x edges / turns
  std::vector<Channel> channels;
  std::map<std::string, ProfileInfo> profiles;
  std::vector<double> cold_start_temps_c;

  static std::shared_ptr<const EnergySnapshot> load(const std::string& dir, bool verify = true);
  // throws unless this snapshot was computed for `g` (version, edge and turn order, counts)
  void check_against(const Graph& g) const;
  const ProfileInfo& profile(const std::string& id) const;
};

}  // namespace ecoroute
