// Per-profile metrics on the turn-expanded graph, from the energy snapshot.
//   time      s: edge mean; per-turn delta on arcs
//   impact    what the eco objective minimises: CO2 g = sum over the profile's channels of
//             MJ x g/MJ; if a channel has no CO2 factor (LPG; grid without a configured factor)
//             the profile's impact is its total energy in MJ instead, and says so
//   sd        per-edge standard deviation from the marginal quantiles: (p90 - p10) / 2.563
//             (channels of one profile taken as perfectly correlated)
//   refs      T_ref, C_ref: network medians per km (edges >= 1 m; impact: positive values only)
#pragma once
#include <memory>
#include <string>
#include <vector>

#include "snapshot/energy.h"
#include "turns/turn_graph.h"

namespace ecoroute {

constexpr double kP10P90Width = 2.563;  // (p90 - p10) of a standard normal

struct ProfileMetric {
  std::string profile;
  std::string impact_kind;               // "co2_g" or "energy_mj"
  std::vector<int> channels;             // energy snapshot rows of this profile
  std::vector<double> channel_factor;    // per channel: impact units per MJ
  std::vector<double> node_time, node_time_sd, node_impact, node_impact_sd;   // per edge
  std::vector<double> arc_time_delta, arc_impact_delta;                       // per turn-graph arc
  double t_ref_per_km = 0, impact_ref_per_km = 0;

  static std::shared_ptr<const ProfileMetric> build(const Graph& g, const TurnGraph& tg, const EnergySnapshot& es,
                                                    const ProfileInfo& p);
  std::size_t bytes() const;
};

}  // namespace ecoroute
