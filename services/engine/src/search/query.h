// Multi-source / multi-target shortest-path queries on the turn-expanded graph. Endpoint offsets
// are signed (partial edges and potentials); each group is shifted to be non-negative for the
// search and the shift is added back, so `distance` is in the caller's units.
#pragma once
#include <cstdint>
#include <vector>

namespace ecoroute {

struct Endpoint {
  unsigned node;
  std::int64_t offset;
};

struct PathResult {
  bool found = false;
  std::int64_t distance = 0;
  std::vector<unsigned> nodes;  // turn-graph nodes = road edges, in driving order
  std::vector<unsigned> arcs;   // turn-graph arcs between them
  unsigned source = 0, target = 0;  // the endpoints used (node ids)
};

// shift so that the smallest offset is 0; returns the shift added to every offset
inline std::int64_t shift_offsets(std::vector<Endpoint>& v) {
  if (v.empty()) return 0;
  std::int64_t lo = v.front().offset;
  for (auto& e : v) lo = e.offset < lo ? e.offset : lo;
  for (auto& e : v) e.offset -= lo;
  return lo;
}

}  // namespace ecoroute
