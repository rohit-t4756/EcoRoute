#include "turns/turn_graph.h"

#include <numeric>

namespace ecoroute {

TurnGraph TurnGraph::build(const Graph& g) {
  TurnGraph t;
  t.n_nodes = g.n_edges;
  std::vector<unsigned> turns;
  for (std::size_t i = 0; i < g.n_turns; ++i)
    if (g.turn_allowed[i]) turns.push_back(unsigned(i));
  std::stable_sort(turns.begin(), turns.end(),
                   [&](unsigned a, unsigned b) { return g.turn_in[a] < g.turn_in[b]; });
  t.first_out.assign(t.n_nodes + 1, 0);
  for (unsigned i : turns) {
    t.arc_tail.push_back(unsigned(g.turn_in[i]));
    t.arc_head.push_back(unsigned(g.turn_out[i]));
    t.arc_turn.push_back(i);
    ++t.first_out[g.turn_in[i] + 1];
  }
  std::partial_sum(t.first_out.begin(), t.first_out.end(), t.first_out.begin());
  t.node_lat.resize(t.n_nodes);
  t.node_lon.resize(t.n_nodes);
  t.node_dz.resize(t.n_nodes);
  t.node_z_head.resize(t.n_nodes);
  for (std::size_t e = 0; e < t.n_nodes; ++e) {
    auto a = g.edge_from[e], b = g.edge_to[e];
    t.node_lat[e] = float((g.node_lat[a] + g.node_lat[b]) / 2);
    t.node_lon[e] = float((g.node_lon[a] + g.node_lon[b]) / 2);
    t.node_dz[e] = double(g.node_elev[b]) - double(g.node_elev[a]);
    t.node_z_head[e] = double(g.node_elev[b]);
  }
  return t;
}

}  // namespace ecoroute
