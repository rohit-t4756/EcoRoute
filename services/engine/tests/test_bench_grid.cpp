/* The synthetic benchmark grid: arc-count formula matches the generator, and
 * syntheticSideForArcs picks the closest size for a target arc count. */
#include "../benchmarks/synthetic_grid.hpp"

#include <cstdlib>
#include <iostream>

using namespace ecoroute::bench;

int main() {
    int failures = 0;
    auto check = [&](bool condition, const char* message) {
        if (!condition) { std::cerr << "FAILED: " << message << '\n'; ++failures; }
    };
    for (unsigned side : {2u, 3u, 17u, 18u, 50u, 158u})
        check(syntheticArcCount(side) == syntheticGridParts(side).edges.size(),
              "arc-count formula matches the generator");

    const unsigned side = syntheticSideForArcs(75000);
    const auto arcs = syntheticArcCount(side);
    const auto below = syntheticArcCount(side - 1), above = syntheticArcCount(side + 1);
    auto gap = [](std::size_t a, std::size_t b) { return a > b ? a - b : b - a; };
    check(gap(arcs, 75000) <= gap(below, 75000) && gap(arcs, 75000) <= gap(above, 75000),
          "75k target picks the closest grid side");
    check(gap(arcs, 75000) < 1000, "75k target lands within 1000 arcs");

    const auto grid = syntheticGridParts(4);
    check(grid.nodes.size() == 16, "4x4 grid has 16 nodes");
    for (const auto& edge : grid.edges)
        check(edge.speed_limit_kph.has_value() && edge.length_meters > 0, "edges carry speed and length");
    return failures ? EXIT_FAILURE : EXIT_SUCCESS;
}
