#pragma once
/*
 * File: synthetic_grid.hpp
 * Purpose: Deterministic SYNTHETIC directed grid shared by the benchmarks.
 * Alternating one-way rows, two-way columns and occasional parallel arcs.
 * Not a real road network; results on it are engineering measurements only.
 */
#include "graph/graph_loader.hpp"

#include <cmath>
#include <cstddef>
#include <stdexcept>
#include <utility>
#include <vector>

namespace ecoroute::bench {

// Arc count synthetic(side) produces, without building it.
inline std::size_t syntheticArcCount(unsigned side) {
    if (side < 2) return 0;
    std::size_t count = static_cast<std::size_t>(side) * (side - 1) * 3;
    for (unsigned row = 0; row + 1 < side; ++row)
        for (unsigned column = 0; column < side; ++column)
            if ((row + column) % 17 == 0) ++count;
    return count;
}

// Side whose arc count is closest to target (ties prefer the smaller side).
inline unsigned syntheticSideForArcs(std::size_t target) {
    unsigned best = 2;
    for (unsigned side = 2; side <= 1000; ++side) {
        const auto distance = [&](unsigned s) {
            const auto arcs = syntheticArcCount(s);
            return arcs > target ? arcs - target : target - arcs;
        };
        if (distance(side) < distance(best)) best = side;
        if (syntheticArcCount(side) > target) break;
    }
    return best;
}

struct SyntheticGrid {
    std::vector<RoadNode> nodes;
    std::vector<RoadSegment> edges;
};

inline SyntheticGrid syntheticGridParts(unsigned side) {
    SyntheticGrid grid;
    grid.nodes.reserve(static_cast<std::size_t>(side) * side);
    auto id = [side](unsigned row, unsigned column) {
        return static_cast<RoadNodeId>(row) * side + column + 1;
    };
    auto add = [&](RoadNodeId from, RoadNodeId to, double length) {
        RoadSegment edge;
        edge.id = grid.edges.size() + 1;
        edge.from = from;
        edge.to = to;
        edge.length_meters = length;
        edge.speed_limit_kph = 30.0 + 10.0 * (edge.id % 4);
        grid.edges.push_back(std::move(edge));
    };
    for (unsigned row = 0; row < side; ++row) {
        for (unsigned column = 0; column < side; ++column) {
            grid.nodes.push_back({id(row, column), {40.0 + row * 0.0005, -74.0 + column * 0.0005},
                                  std::nullopt});
            // Alternating one-way streets and two-way cross streets. Adjacent
            // rows provide return paths; occasional parallel arcs exercise mapping.
            if (column + 1 < side) {
                if (row % 2 == 0) add(id(row, column), id(row, column + 1), 45.0);
                else add(id(row, column + 1), id(row, column), 45.0);
            }
            if (row + 1 < side) {
                add(id(row, column), id(row + 1, column), 55.0);
                add(id(row + 1, column), id(row, column), 55.0);
                if ((row + column) % 17 == 0) add(id(row, column), id(row + 1, column), 62.0);
            }
        }
    }
    return grid;
}

} // namespace ecoroute::bench
