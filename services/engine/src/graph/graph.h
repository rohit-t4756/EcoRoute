// Graph snapshot (ecoroute.graph/1, written by services/engine/graph_builder): directed edges,
// node coordinates and elevation, edge geometry, and the turn table with restrictions.
#pragma once
#include <cstdint>
#include <memory>
#include <string>
#include <vector>

#include "common/columns.h"

namespace ecoroute {

struct Graph {
  std::string dir, version, edge_order_sha256, turn_order_sha256;
  std::size_t n_nodes = 0, n_edges = 0, n_turns = 0;
  Column<double> node_lat, node_lon;
  Column<float> node_elev;
  Column<std::int32_t> edge_from, edge_to, edge_reverse;
  Column<float> edge_length_m;
  Column<std::int64_t> geom_offset;
  Column<double> geom_lat, geom_lon;
  Column<std::int32_t> turn_in, turn_out;
  Column<std::uint8_t> turn_allowed, turn_class;
  std::vector<std::string> turn_class_names;

  static std::shared_ptr<const Graph> load(const std::string& dir, bool verify = true);
};

}  // namespace ecoroute
