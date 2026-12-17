#include "search/cch_index.h"

#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <stdexcept>

#include <routingkit/nested_dissection.h>

namespace ecoroute {
namespace {
constexpr char kMagic[8] = {'E', 'C', 'R', 'O', 'R', 'D', '1', 0};
}

std::vector<unsigned> CchIndex::load_order(const std::string& path, std::size_t n) {
  std::ifstream in(path, std::ios::binary);
  if (!in) return {};
  char magic[8];
  std::uint64_t count = 0;
  in.read(magic, 8);
  in.read(reinterpret_cast<char*>(&count), 8);
  if (!in || std::memcmp(magic, kMagic, 8) != 0 || count != n) return {};
  std::vector<unsigned> order(n);
  in.read(reinterpret_cast<char*>(order.data()), std::streamsize(n * sizeof(unsigned)));
  if (!in) return {};
  std::vector<char> seen(n, 0);  // must be a permutation
  for (unsigned v : order) {
    if (v >= n || seen[v]) return {};
    seen[v] = 1;
  }
  return order;
}

void CchIndex::save_order(const std::string& path, const std::vector<unsigned>& order) {
  std::filesystem::create_directories(std::filesystem::path(path).parent_path());
  std::string tmp = path + ".tmp";
  {
    std::ofstream out(tmp, std::ios::binary);
    std::uint64_t count = order.size();
    out.write(kMagic, 8);
    out.write(reinterpret_cast<const char*>(&count), 8);
    out.write(reinterpret_cast<const char*>(order.data()), std::streamsize(order.size() * sizeof(unsigned)));
    if (!out) throw std::runtime_error("cannot write " + tmp);
  }
  std::filesystem::rename(tmp, path);
}

CchIndex::CchIndex(const TurnGraph& tg, const std::string& graph_version, const std::string& cache_dir,
                   unsigned threads, const Log& log)
    : threads_(threads) {
  const std::string path = cache_dir.empty() ? "" : cache_dir + "/cch_order_" + graph_version + ".bin";
  std::vector<unsigned> order;
  if (!path.empty()) order = load_order(path, tg.n_nodes);
  order_from_cache_ = !order.empty();
  if (order.empty()) {
    log("computing nested-dissection order for " + std::to_string(tg.n_nodes) + " nodes");
    order = RoutingKit::compute_nested_node_dissection_order_using_inertial_flow(
        unsigned(tg.n_nodes), tg.arc_tail, tg.arc_head, tg.node_lat, tg.node_lon);
    if (!path.empty()) save_order(path, order);
  }
  cch_ = RoutingKit::CustomizableContractionHierarchy(order, tg.arc_tail, tg.arc_head);
  par_.reset(cch_);
  log("CCH: " + std::to_string(cch_.cch_arc_count()) + " arcs, order " + (order_from_cache_ ? "from cache" : "computed"));
}

std::shared_ptr<CustomizedLevel> CchIndex::customize(LevelWeights w) const {
  auto lvl = std::make_shared<CustomizedLevel>();
  lvl->weights = std::move(w);
  lvl->metric = RoutingKit::CustomizableContractionHierarchyMetric(cch_, lvl->weights.arc);
  if (threads_ == 1)
    lvl->metric.customize();
  else if (threads_ == 0)
    par_.customize(lvl->metric);
  else
    par_.customize(lvl->metric, threads_);
  return lvl;
}

PathResult CchIndex::query(RoutingKit::CustomizableContractionHierarchyQuery& q, const CustomizedLevel& level,
                           std::vector<Endpoint> sources, std::vector<Endpoint> targets) const {
  PathResult r;
  const std::int64_t s_shift = shift_offsets(sources), t_shift = shift_offsets(targets);
  q.reset(level.metric);
  for (auto& s : sources) {
    if (s.offset >= std::int64_t(RoutingKit::inf_weight)) throw std::overflow_error("source offset too large");
    q.add_source(s.node, unsigned(s.offset));
  }
  for (auto& t : targets) {
    if (t.offset >= std::int64_t(RoutingKit::inf_weight)) throw std::overflow_error("target offset too large");
    q.add_target(t.node, unsigned(t.offset));
  }
  q.run();
  unsigned d = q.get_distance();
  if (d == RoutingKit::inf_weight) return r;
  r.found = true;
  r.distance = std::int64_t(d) + s_shift + t_shift;
  r.nodes = q.get_node_path();
  r.arcs = q.get_arc_path();
  r.source = q.get_used_source();
  r.target = q.get_used_target();
  return r;
}

}  // namespace ecoroute
