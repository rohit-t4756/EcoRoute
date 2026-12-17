#include "route/evaluate.h"

#include <algorithm>
#include <stdexcept>

namespace ecoroute {

RouteEval evaluate_path(const Graph& g, const TurnGraph& tg, const EnergySnapshot& es, const ProfileMetric& m,
                        const Snap& from, const Snap& to, const std::vector<unsigned>& nodes,
                        const std::vector<unsigned>& arcs) {
  if (nodes.empty() || arcs.size() + 1 != nodes.size()) throw std::logic_error("path: arcs must join its nodes");
  RouteEval r;
  r.nodes = nodes;
  r.arcs = arcs;
  r.from = from;
  r.to = to;
  if (nodes.size() == 1) {
    r.uses.push_back({nodes[0], std::max(0.0, to.frac - from.frac)});
  } else {
    r.uses.push_back({nodes.front(), 1.0 - from.frac});
    for (std::size_t i = 1; i + 1 < nodes.size(); ++i) r.uses.push_back({nodes[i], 1.0});
    r.uses.push_back({nodes.back(), to.frac});
  }
  const std::size_t nc = m.channels.size();
  r.channel_mj.assign(nc, 0.0);
  r.channel_var.assign(nc, 0.0);
  for (const EdgeUse& u : r.uses) {
    const double f = u.frac;
    r.distance_m += f * g.edge_length_m[u.edge];
    r.time_s += f * m.node_time[u.edge];
    r.time_var += (f * m.node_time_sd[u.edge]) * (f * m.node_time_sd[u.edge]);
    r.impact += f * m.node_impact[u.edge];
    r.impact_var += (f * m.node_impact_sd[u.edge]) * (f * m.node_impact_sd[u.edge]);
    r.stops += f * es.stops_mean[u.edge];
    for (std::size_t k = 0; k < nc; ++k) {
      const int row = m.channels[k];
      double sd = std::max(0.0, double(es.energy_p90.row(row)[u.edge]) - es.energy_p10.row(row)[u.edge]) / kP10P90Width;
      r.channel_mj[k] += f * es.energy_mean.row(row)[u.edge];
      r.channel_var[k] += (f * sd) * (f * sd);
    }
  }
  for (std::size_t i = 0; i < arcs.size(); ++i) {
    const unsigned a = arcs[i];
    if (tg.arc_tail[a] != nodes[i] || tg.arc_head[a] != nodes[i + 1]) throw std::logic_error("path: arc mismatch");
    r.time_s += m.arc_time_delta[a];
    r.impact += m.arc_impact_delta[a];
    for (std::size_t k = 0; k < nc; ++k) r.channel_mj[k] += es.turn_energy_delta.row(m.channels[k])[tg.arc_turn[a]];
  }
  return r;
}

}  // namespace ecoroute
