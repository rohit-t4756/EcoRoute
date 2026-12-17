#include "route/spectrum.h"

#include <algorithm>
#include <numeric>
#include <unordered_map>

namespace ecoroute {

double jaccard(const RouteEval& a, const RouteEval& b, const Graph& g) {
  std::unordered_map<unsigned, std::pair<double, double>> f;
  for (const EdgeUse& u : a.uses) f[u.edge].first += u.frac;
  for (const EdgeUse& u : b.uses) f[u.edge].second += u.frac;
  double inter = 0, uni = 0;
  for (const auto& [e, ab] : f) {
    double len = g.edge_length_m[e];
    inter += std::min(ab.first, ab.second) * len;
    uni += std::max(ab.first, ab.second) * len;
  }
  return uni > 0 ? inter / uni : 1.0;
}

std::vector<std::size_t> pareto_front(const std::vector<std::pair<double, double>>& p) {
  std::vector<std::size_t> out;
  for (std::size_t i = 0; i < p.size(); ++i) {
    bool dominated = false;
    for (std::size_t j = 0; j < p.size() && !dominated; ++j) {
      if (j == i) continue;
      bool le = p[j].first <= p[i].first && p[j].second <= p[i].second;
      bool lt = p[j].first < p[i].first || p[j].second < p[i].second;
      bool same = p[j] == p[i];
      dominated = (le && lt) || (same && j < i);
    }
    if (!dominated) out.push_back(i);
  }
  return out;
}

std::vector<std::size_t> select_spectrum(const std::vector<RouteEval>& routes, const std::vector<bool>& protect,
                                         const Graph& g, std::size_t max_routes, double jaccard_max) {
  std::vector<std::pair<double, double>> pts;
  for (const auto& r : routes) pts.emplace_back(r.time_s, r.impact);
  std::vector<bool> keep(routes.size(), false);
  for (std::size_t i : pareto_front(pts)) keep[i] = true;
  for (std::size_t i = 0; i < routes.size(); ++i) keep[i] = keep[i] || protect[i];

  std::vector<std::size_t> order;
  for (std::size_t i = 0; i < routes.size(); ++i)
    if (keep[i]) order.push_back(i);
  std::sort(order.begin(), order.end(), [&](std::size_t a, std::size_t b) {
    return routes[a].impact != routes[b].impact ? routes[a].impact < routes[b].impact : routes[a].time_s < routes[b].time_s;
  });
  std::vector<std::size_t> kept;
  for (std::size_t i : order)
    if (protect[i]) kept.push_back(i);
  for (std::size_t i : order) {
    if (protect[i]) continue;
    if (kept.size() >= max_routes) break;
    bool similar = false;
    for (std::size_t k : kept) similar = similar || jaccard(routes[i], routes[k], g) > jaccard_max;
    if (!similar) kept.push_back(i);
  }
  std::sort(kept.begin(), kept.end(), [&](std::size_t a, std::size_t b) {
    return routes[a].impact != routes[b].impact ? routes[a].impact < routes[b].impact : routes[a].time_s < routes[b].time_s;
  });
  return kept;
}

}  // namespace ecoroute
