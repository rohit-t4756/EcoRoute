// Route spectrum selection over the candidate routes of all p levels (already de-duplicated):
//   1. Pareto filter on (time, impact): drop routes another route beats on both (protected routes stay);
//   2. Jaccard de-duplication: drop a route whose length-weighted edge overlap with an already kept
//      route exceeds `jaccard_max` (protected routes are kept first and never dropped);
//   3. at most `max_routes` (protected routes always included), ordered from lowest impact to fastest.
#pragma once
#include <vector>

#include "route/evaluate.h"

namespace ecoroute {

// length-weighted Jaccard similarity: sum_e min(f_a, f_b) len_e / sum_e max(f_a, f_b) len_e
double jaccard(const RouteEval& a, const RouteEval& b, const Graph& g);

// indices of the points not dominated (<= in both coordinates and < in one); exact duplicates keep the first
std::vector<std::size_t> pareto_front(const std::vector<std::pair<double, double>>& time_impact);

std::vector<std::size_t> select_spectrum(const std::vector<RouteEval>& routes, const std::vector<bool>& protect,
                                         const Graph& g, std::size_t max_routes, double jaccard_max);

}  // namespace ecoroute
