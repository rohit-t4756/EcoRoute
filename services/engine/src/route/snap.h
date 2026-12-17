// Snapping: the nearest point on any edge geometry within `max_m`, found through a uniform grid of
// geometry segments (local equirectangular distances). The result carries the fraction of the
// edge's length before the point, so a route can cost the partial first and last edge.
#pragma once
#include <cstdint>
#include <optional>
#include <unordered_map>
#include <vector>

#include "graph/graph.h"

namespace ecoroute {

struct Snap {
  unsigned edge = 0;
  double frac = 0.0;     // share of the edge before the snapped point, by geometric length
  double dist_m = 0.0;   // query point -> snapped point
  double lat = 0.0, lon = 0.0;
};

class SnapIndex {
 public:
  explicit SnapIndex(const Graph& g, double cell_deg = 0.005);
  std::optional<Snap> nearest(double lat, double lon, double max_m) const;
  // the same location on the opposite-direction twin edge, if there is one
  std::optional<Snap> twin(const Snap& s) const;

 private:
  std::int64_t key(long iy, long ix) const {  // unsigned: cells south / west of 0 have negative indices
    return std::int64_t((std::uint64_t(std::uint32_t(iy)) << 32) | std::uint64_t(std::uint32_t(ix)));
  }
  const Graph& g_;
  double cell_deg_;
  std::vector<double> edge_geom_len_;          // per edge
  std::vector<double> point_cum_;              // per geometry point: length from the edge start
  std::vector<unsigned> seg_edge_;             // per geometry point that starts a segment (else -1)
  std::unordered_map<std::int64_t, std::vector<std::uint32_t>> cells_;  // cell -> segment start points
};

// geometry of edge e between fractions f0 <= f1 (interpolated ends), as (lat, lon)
std::vector<std::pair<double, double>> edge_points(const Graph& g, unsigned e, double f0, double f1);

}  // namespace ecoroute
