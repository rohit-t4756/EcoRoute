#include "graph/graph.h"

#include "common/sha256.h"

namespace ecoroute {

std::shared_ptr<const Graph> Graph::load(const std::string& dir, bool verify) {
  json meta = read_json_file(dir + "/metadata.json");
  if (meta.value("schema", "") != "ecoroute.graph/1")
    throw SnapshotError(dir + ": unsupported graph schema " + meta.value("schema", "?"));
  auto g = std::make_shared<Graph>();
  ColumnDir cols(dir, meta.at("arrays"), verify);
  g->dir = dir;
  g->version = meta.at("graph_version").get<std::string>();
  g->node_lat = cols.get<double>("node_lat");
  g->node_lon = cols.get<double>("node_lon");
  g->node_elev = cols.get<float>("node_elevation_m");
  g->edge_from = cols.get<std::int32_t>("edge_from");
  g->edge_to = cols.get<std::int32_t>("edge_to");
  g->edge_reverse = cols.get<std::int32_t>("edge_reverse");
  g->edge_length_m = cols.get<float>("edge_length_m");
  g->geom_offset = cols.get<std::int64_t>("edge_geom_offset");
  g->geom_lat = cols.get<double>("geom_lat");
  g->geom_lon = cols.get<double>("geom_lon");
  g->turn_in = cols.get<std::int32_t>("turn_in_edge");
  g->turn_out = cols.get<std::int32_t>("turn_out_edge");
  g->turn_allowed = cols.get<std::uint8_t>("turn_allowed");
  g->turn_class = cols.get<std::uint8_t>("turn_class");
  g->turn_class_names = meta.at("enums").at("turn_class").get<std::vector<std::string>>();
  g->n_nodes = g->node_lat.size;
  g->n_edges = g->edge_from.size;
  g->n_turns = g->turn_in.size;

  auto same = [&](std::size_t n, std::size_t want, const char* what) {
    if (n != want) throw SnapshotError(dir + ": inconsistent array length for " + what);
  };
  same(g->node_lon.size, g->n_nodes, "node_lon");
  same(g->node_elev.size, g->n_nodes, "node_elevation_m");
  same(g->edge_to.size, g->n_edges, "edge_to");
  same(g->edge_reverse.size, g->n_edges, "edge_reverse");
  same(g->edge_length_m.size, g->n_edges, "edge_length_m");
  same(g->geom_offset.size, g->n_edges + 1, "edge_geom_offset");
  same(g->geom_lon.size, g->geom_lat.size, "geom_lon");
  same(g->turn_out.size, g->n_turns, "turn_out_edge");
  same(g->turn_allowed.size, g->n_turns, "turn_allowed");
  same(g->turn_class.size, g->n_turns, "turn_class");
  for (std::size_t e = 0; e < g->n_edges; ++e) {
    if (g->edge_from[e] < 0 || std::size_t(g->edge_from[e]) >= g->n_nodes || g->edge_to[e] < 0 ||
        std::size_t(g->edge_to[e]) >= g->n_nodes)
      throw SnapshotError(dir + ": edge " + std::to_string(e) + " has an invalid node");
    if (g->geom_offset[e + 1] - g->geom_offset[e] < 2) throw SnapshotError(dir + ": edge geometry < 2 points");
  }
  if (std::size_t(g->geom_offset[g->n_edges]) != g->geom_lat.size) throw SnapshotError(dir + ": geometry offsets");
  for (std::size_t t = 0; t < g->n_turns; ++t) {
    auto a = g->turn_in[t], b = g->turn_out[t];
    if (a < 0 || b < 0 || std::size_t(a) >= g->n_edges || std::size_t(b) >= g->n_edges ||
        g->edge_to[a] != g->edge_from[b])
      throw SnapshotError(dir + ": turn " + std::to_string(t) + " does not connect its edges");
  }
  // order checksums, as the energy snapshot defines them: sha256(edge_from.bin || edge_to.bin)
  Sha256 eo;
  eo.update(g->edge_from.data, g->n_edges * 4);
  eo.update(g->edge_to.data, g->n_edges * 4);
  g->edge_order_sha256 = eo.hex();
  Sha256 to;
  to.update(g->turn_in.data, g->n_turns * 4);
  to.update(g->turn_out.data, g->n_turns * 4);
  g->turn_order_sha256 = to.hex();
  return g;
}

}  // namespace ecoroute
