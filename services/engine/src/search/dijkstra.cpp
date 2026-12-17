#include "search/dijkstra.h"

#include <algorithm>
#include <limits>
#include <queue>

namespace ecoroute {

PathResult dijkstra(const TurnGraph& tg, const std::vector<unsigned>& w, std::vector<Endpoint> sources,
                    std::vector<Endpoint> targets) {
  PathResult r;
  const std::int64_t s_shift = shift_offsets(sources), t_shift = shift_offsets(targets);
  constexpr std::int64_t inf = std::numeric_limits<std::int64_t>::max();
  std::vector<std::int64_t> dist(tg.n_nodes, inf);
  std::vector<unsigned> pred_arc(tg.n_nodes, unsigned(-1));
  std::vector<std::int64_t> target_off(tg.n_nodes, -1);
  for (auto& t : targets) target_off[t.node] = target_off[t.node] < 0 ? t.offset : std::min(target_off[t.node], t.offset);
  using Item = std::pair<std::int64_t, unsigned>;
  std::priority_queue<Item, std::vector<Item>, std::greater<Item>> q;
  for (auto& s : sources)
    if (s.offset < dist[s.node]) {
      dist[s.node] = s.offset;
      q.push({s.offset, s.node});
    }
  std::int64_t best = inf;
  unsigned best_node = unsigned(-1);
  while (!q.empty()) {
    auto [d, u] = q.top();
    q.pop();
    if (d != dist[u]) continue;
    if (d >= best) break;
    if (target_off[u] >= 0 && d + target_off[u] < best) {
      best = d + target_off[u];
      best_node = u;
    }
    for (unsigned a = tg.first_out[u]; a < tg.first_out[u + 1]; ++a) {
      unsigned v = tg.arc_head[a];
      std::int64_t nd = d + w[a];
      if (nd < dist[v]) {
        dist[v] = nd;
        pred_arc[v] = a;
        q.push({nd, v});
      }
    }
  }
  if (best_node == unsigned(-1)) return r;
  r.found = true;
  r.distance = best + s_shift + t_shift;
  r.target = best_node;
  unsigned u = best_node;
  r.nodes.push_back(u);
  // walk back; a node that is a source with its own offset as distance ends the walk
  while (pred_arc[u] != unsigned(-1)) {
    bool is_start = false;
    for (auto& s : sources) is_start |= (s.node == u && s.offset == dist[u]);
    if (is_start) break;
    unsigned a = pred_arc[u];
    r.arcs.push_back(a);
    u = tg.arc_tail[a];
    r.nodes.push_back(u);
  }
  r.source = u;
  std::reverse(r.nodes.begin(), r.nodes.end());
  std::reverse(r.arcs.begin(), r.arcs.end());
  return r;
}

std::vector<std::int64_t> bellman_ford(const TurnGraph& tg, const std::vector<std::int64_t>& w, unsigned source,
                                       std::int64_t source_offset) {
  constexpr std::int64_t inf = std::numeric_limits<std::int64_t>::max();
  std::vector<std::int64_t> d(tg.n_nodes, inf);
  d[source] = source_offset;
  for (std::size_t it = 0; it < tg.n_nodes; ++it) {
    bool changed = false;
    for (std::size_t a = 0; a < tg.n_arcs(); ++a) {
      unsigned u = tg.arc_tail[a], v = tg.arc_head[a];
      if (d[u] != inf && d[u] + w[a] < d[v]) {
        d[v] = d[u] + w[a];
        changed = true;
      }
    }
    if (!changed) break;
  }
  return d;
}

}  // namespace ecoroute
