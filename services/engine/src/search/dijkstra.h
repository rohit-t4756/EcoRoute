// Reference Dijkstra on the turn-expanded graph with the same integer weights as the CCH (tests,
// diagnostics); plus Bellman-Ford on signed weights (tests of the potential reweighting).
#pragma once
#include <cstdint>
#include <vector>

#include "search/query.h"
#include "turns/turn_graph.h"

namespace ecoroute {

PathResult dijkstra(const TurnGraph& tg, const std::vector<unsigned>& arc_weight, std::vector<Endpoint> sources,
                    std::vector<Endpoint> targets);

// single source, signed weights, no negative cycles assumed; returns distance per node (INT64_MAX = unreachable)
std::vector<std::int64_t> bellman_ford(const TurnGraph& tg, const std::vector<std::int64_t>& arc_weight,
                                       unsigned source, std::int64_t source_offset);

}  // namespace ecoroute
