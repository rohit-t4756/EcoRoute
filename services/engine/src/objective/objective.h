// Scalarised objective for slider p in [0, 1] (1 = fastest, 0 = lowest impact) and its integer
// CCH weights.
//
//   o(e) = p * time(e) / T_ref + (1 - p) * impact(e) / C_ref      ("reference km")
// This has the same minimiser as the plan's w = t + lambda * CO2 with
// lambda(p) = ((1 - p) / p) * T_ref / C_ref, but is defined at p = 0 and p = 1.
// Arc a (in -> out): raw(a) = o(out) + o_delta(a), where o_delta mixes the turn's deltas the same way.
//
// Elevation potential: phi(node e) = kappa * z(head of e) gives the reweighted arc
// raw(a) - kappa * dz(out), which is exact for optimality (every path between the same end nodes
// shifts by phi(first) - phi(last)). kappa is chosen from the data: the smallest value that makes
// every downhill arc non-negative if that leaves uphill arcs non-negative; otherwise the candidate
// (0, that value, the largest uphill-safe value) with the fewest negative arcs. Arcs still negative
// are clamped to 0 and counted (`clamped`).
//
// Integer scaling: weight = round(scale * reweighted); `scale` starts at the configured value and
// halves until the sum of all arc weights (a bound on any path) stays below inf_weight / 4.
#pragma once
#include <cstdint>
#include <vector>

#include "metric/metric.h"

namespace ecoroute {

struct ObjectiveConfig {
  double scale = 10000.0;     // integer units per reference km
  double min_dz_m = 0.01;     // |dz| below this counts as flat for the potential
};

struct LevelWeights {
  double p = 1.0, scale = 0.0, kappa = 0.0;
  std::size_t clamped = 0;
  std::size_t johnson_nodes = 0;        // nodes whose potential the exact (Johnson) pass changed
  bool negative_cycle = false;          // the objective has a negative cycle: Johnson impossible, arcs clamped
  std::vector<unsigned> arc;            // reweighted, clamped, scaled: the CCH input weights
  std::vector<std::int64_t> arc_raw;    // scaled raw arc objective (signed)
  std::vector<std::int64_t> node;       // scaled o(e) (signed)
  std::vector<std::int64_t> phi;        // scaled potential per node
  std::vector<std::int64_t> shift;      // scaled m(e): the edge's cheapest outgoing turn delta (see make_level_weights)
  std::size_t bytes() const { return arc.size() * 12 + node.size() * 24; }
};

double objective_node(const ProfileMetric& m, std::size_t e, double p);
double objective_arc_delta(const ProfileMetric& m, std::size_t a, double p);
LevelWeights make_level_weights(const TurnGraph& tg, const ProfileMetric& m, double p, const ObjectiveConfig& cfg = {});

}  // namespace ecoroute
