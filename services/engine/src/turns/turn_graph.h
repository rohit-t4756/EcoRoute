// Turn-expanded graph: one node per directed road edge, one arc per ALLOWED turn (in_edge ->
// out_edge), so turn restrictions are enforced by construction and turn costs (junction effects:
// the energy snapshot's per-turn deltas) live on arcs. An arc's metric = the head edge's traversal
// + the turn's delta; a path's metric = its first edge (or the part of it driven) + its arcs.
#pragma once
#include <cstdint>
#include <vector>

#include "graph/graph.h"

namespace ecoroute {

struct TurnGraph {
  std::size_t n_nodes = 0;                 // = graph edges
  std::vector<unsigned> first_out;         // CSR over arcs sorted by tail (size n_nodes + 1)
  std::vector<unsigned> arc_tail, arc_head, arc_turn;  // arc_turn: index into the graph's turn table
  std::vector<float> node_lat, node_lon;   // edge midpoints (for the nested-dissection order)
  std::vector<double> node_dz;             // elevation gain along the edge, m (z(to) - z(from))
  std::vector<double> node_z_head;         // elevation of the edge's head node, m (the potential's height)

  std::size_t n_arcs() const { return arc_head.size(); }
  static TurnGraph build(const Graph& g);
};

}  // namespace ecoroute
