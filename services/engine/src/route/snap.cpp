#include "route/snap.h"

#include <algorithm>
#include <cmath>

namespace ecoroute {
namespace {
constexpr double kMPerDeg = 111320.0;
double seg_len(double la0, double lo0, double la1, double lo1) {
  double c = std::cos((la0 + la1) / 2 * M_PI / 180);
  double dy = (la1 - la0) * kMPerDeg, dx = (lo1 - lo0) * kMPerDeg * c;
  return std::sqrt(dx * dx + dy * dy);
}
}  // namespace

SnapIndex::SnapIndex(const Graph& g, double cell_deg) : g_(g), cell_deg_(cell_deg) {
  const std::size_t np = g.geom_lat.size;
  point_cum_.assign(np, 0.0);
  seg_edge_.assign(np, unsigned(-1));
  edge_geom_len_.assign(g.n_edges, 0.0);
  for (std::size_t e = 0; e < g.n_edges; ++e) {
    auto a = std::size_t(g.geom_offset[e]), b = std::size_t(g.geom_offset[e + 1]);
    double cum = 0.0;
    for (std::size_t k = a; k + 1 < b; ++k) {
      point_cum_[k] = cum;
      cum += seg_len(g.geom_lat[k], g.geom_lon[k], g.geom_lat[k + 1], g.geom_lon[k + 1]);
      seg_edge_[k] = unsigned(e);
      long y0 = long(std::floor(std::min(g.geom_lat[k], g.geom_lat[k + 1]) / cell_deg));
      long y1 = long(std::floor(std::max(g.geom_lat[k], g.geom_lat[k + 1]) / cell_deg));
      long x0 = long(std::floor(std::min(g.geom_lon[k], g.geom_lon[k + 1]) / cell_deg));
      long x1 = long(std::floor(std::max(g.geom_lon[k], g.geom_lon[k + 1]) / cell_deg));
      for (long y = y0; y <= y1; ++y)
        for (long x = x0; x <= x1; ++x) cells_[key(y, x)].push_back(std::uint32_t(k));
    }
    point_cum_[b - 1] = cum;
    edge_geom_len_[e] = cum;
  }
}

std::optional<Snap> SnapIndex::nearest(double lat, double lon, double max_m) const {
  const double c = std::max(0.01, std::cos(lat * M_PI / 180));
  const long ky = long(std::ceil(max_m / (cell_deg_ * kMPerDeg)));
  const long kx = long(std::ceil(max_m / (cell_deg_ * kMPerDeg * c)));
  const long cy = long(std::floor(lat / cell_deg_)), cx = long(std::floor(lon / cell_deg_));
  std::optional<Snap> best;
  for (long y = cy - ky; y <= cy + ky; ++y)
    for (long x = cx - kx; x <= cx + kx; ++x) {
      auto it = cells_.find(key(y, x));
      if (it == cells_.end()) continue;
      for (std::uint32_t k : it->second) {
        // local metric frame around the query point
        double ax = (g_.geom_lon[k] - lon) * kMPerDeg * c, ay = (g_.geom_lat[k] - lat) * kMPerDeg;
        double bx = (g_.geom_lon[k + 1] - lon) * kMPerDeg * c, by = (g_.geom_lat[k + 1] - lat) * kMPerDeg;
        double dx = bx - ax, dy = by - ay, l2 = dx * dx + dy * dy;
        double t = l2 > 0 ? std::clamp(-(ax * dx + ay * dy) / l2, 0.0, 1.0) : 0.0;
        double px = ax + t * dx, py = ay + t * dy, d = std::sqrt(px * px + py * py);
        if (d > max_m || (best && d >= best->dist_m)) continue;
        unsigned e = seg_edge_[k];
        double len = edge_geom_len_[e];
        double along = point_cum_[k] + t * (point_cum_[k + 1] - point_cum_[k]);
        Snap s;
        s.edge = e;
        s.frac = len > 0 ? std::clamp(along / len, 0.0, 1.0) : 0.0;
        s.dist_m = d;
        s.lat = g_.geom_lat[k] + t * (g_.geom_lat[k + 1] - g_.geom_lat[k]);
        s.lon = g_.geom_lon[k] + t * (g_.geom_lon[k + 1] - g_.geom_lon[k]);
        best = s;
      }
    }
  return best;
}

std::optional<Snap> SnapIndex::twin(const Snap& s) const {
  auto r = g_.edge_reverse[s.edge];
  if (r < 0) return std::nullopt;
  Snap t = s;
  t.edge = unsigned(r);
  t.frac = 1.0 - s.frac;
  return t;
}

std::vector<std::pair<double, double>> edge_points(const Graph& g, unsigned e, double f0, double f1) {
  auto a = std::size_t(g.geom_offset[e]), b = std::size_t(g.geom_offset[e + 1]);
  std::vector<double> cum(b - a, 0.0);
  for (std::size_t k = a + 1; k < b; ++k)
    cum[k - a] = cum[k - a - 1] + seg_len(g.geom_lat[k - 1], g.geom_lon[k - 1], g.geom_lat[k], g.geom_lon[k]);
  const double len = cum.back();
  auto at = [&](double f) {
    double target = f * len;
    std::size_t k = a;
    while (k + 2 < b && cum[k + 1 - a] < target) ++k;
    double sl = cum[k + 1 - a] - cum[k - a];
    double t = sl > 0 ? std::clamp((target - cum[k - a]) / sl, 0.0, 1.0) : 0.0;
    return std::make_pair(g.geom_lat[k] + t * (g.geom_lat[k + 1] - g.geom_lat[k]),
                          g.geom_lon[k] + t * (g.geom_lon[k + 1] - g.geom_lon[k]));
  };
  std::vector<std::pair<double, double>> out{at(f0)};
  for (std::size_t k = a; k < b; ++k) {
    double f = len > 0 ? cum[k - a] / len : 0.0;
    if (f > f0 && f < f1) out.emplace_back(g.geom_lat[k], g.geom_lon[k]);
  }
  out.push_back(at(f1));
  return out;
}

}  // namespace ecoroute
