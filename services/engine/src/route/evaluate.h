// Exact route metrics in floating point, summed over the path the search returned: the driven part
// of the first and last edge (by fraction), whole edges between, and the turn deltas of every arc.
// Variances sum the per-edge standard deviations scaled by the driven fraction (edges independent).
#pragma once
#include <vector>

#include "metric/metric.h"
#include "route/snap.h"

namespace ecoroute {

struct EdgeUse {
  unsigned edge;
  double frac;  // share of the edge driven
};

struct RouteEval {
  std::vector<unsigned> nodes, arcs;
  std::vector<EdgeUse> uses;
  Snap from, to;
  double distance_m = 0, time_s = 0, time_var = 0, impact = 0, impact_var = 0, stops = 0;
  std::vector<double> channel_mj, channel_var;  // per profile channel (ProfileMetric::channels order)
};

RouteEval evaluate_path(const Graph& g, const TurnGraph& tg, const EnergySnapshot& es, const ProfileMetric& m,
                        const Snap& from, const Snap& to, const std::vector<unsigned>& nodes,
                        const std::vector<unsigned>& arcs);

}  // namespace ecoroute
