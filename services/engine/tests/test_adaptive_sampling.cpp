/* Adaptive preference sampling (task 8; Change Plan F2.2 is referenced but its
 * thresholds are not specified, so the defaults are UNTUNED placeholders and
 * the strategy is off by default).
 *
 * Hand-built graph, source 1 -> target 99, objective f(p) = p*t/60 + (1-p)*c/100:
 *   A (100 s, 400 g)  optimal p > ~0.64
 *   B (150 s, 250 g)  optimal around 0.5          5 arcs: b1..b5
 *   C (200 s, 180 g)  optimal p in ~(0.15, 0.46)  found only by bisection (0.25)
 *   D (300 s, 150 g)  optimal p < ~0.15
 *   G (180 s, 220 g)  Pareto-optimal, never scalarization-optimal; shares b1..b3
 *   E (210 s, 260 g)  strictly dominated by B
 *   H (150 s, 250 g)  ties B exactly on (time, CO2e), disjoint arcs
 * G, E and H are injected through the objective provider to exercise filters;
 * the exact provider gives their private arcs a prohibitive weight so natural
 * search competes only among A-D (H ties B at every p otherwise). */
#include "graph/road_network.hpp"
#include "graph/routing_graph.hpp"
#include "runtime/configuration.hpp"
#include "search/alternatives.hpp"
#include "search/cch_adapter.hpp"
#include "search/cch_order.hpp"
#include "search/dijkstra.hpp"
#include "ecoroute/engine.hpp"

#include <algorithm>
#include <cmath>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <map>
#include <set>
#include <sstream>
#include <string>
#include <vector>

using namespace ecoroute;
namespace fs = std::filesystem;

namespace {
int failures = 0;
void check(bool condition, const std::string& name) {
    if (!condition) { std::cerr << "FAILED: " << name << '\n'; ++failures; }
}

struct Arc { RoadSegmentId id; RoadNodeId from, to; double seconds, grams; };
const std::vector<Arc> ARCS = {
    {11, 1, 10, 50, 200}, {12, 10, 99, 50, 200},                       // A
    {21, 1, 20, 30, 50}, {22, 20, 21, 30, 50}, {23, 21, 22, 30, 50},   // B (shared with G)
    {24, 22, 23, 30, 50}, {25, 23, 99, 30, 50},                        // B
    {31, 1, 30, 100, 90}, {32, 30, 99, 100, 90},                       // C
    {41, 1, 40, 150, 75}, {42, 40, 99, 150, 75},                       // D
    {71, 22, 70, 45, 35}, {72, 70, 99, 45, 35},                        // G = 21,22,23,71,72
    {51, 1, 50, 105, 130}, {52, 50, 99, 105, 130},                     // E
    {61, 1, 60, 75, 125}, {62, 60, 99, 75, 125},                       // H
};
const std::vector<RoadSegmentId> PATH_A{11, 12}, PATH_B{21, 22, 23, 24, 25}, PATH_C{31, 32},
    PATH_D{41, 42}, PATH_G{21, 22, 23, 71, 72}, PATH_E{51, 52}, PATH_H{61, 62};
} // namespace

int main() {
    std::vector<RoadNode> nodes;
    for (RoadNodeId id : {1, 10, 20, 21, 22, 23, 30, 40, 50, 60, 70, 99})
        nodes.push_back({id, {40.0 + id * 1e-4, -74.0}, std::nullopt});
    std::vector<RoadSegment> segments;
    for (const auto& arc : ARCS) {
        RoadSegment s;
        s.id = arc.id; s.from = arc.from; s.to = arc.to;
        s.length_meters = 100.0; s.speed_limit_kph = 30.0;
        segments.push_back(s);
    }
    auto network = RoadNetwork::create(std::move(nodes), std::move(segments));
    if (!network.ok()) { std::cerr << "network\n"; return EXIT_FAILURE; }
    auto graph_result = RoutingGraph::create(network.value());
    if (!graph_result.ok()) { std::cerr << "graph\n"; return EXIT_FAILURE; }
    const auto& graph = graph_result.value();
    std::map<RoadSegmentId, unsigned> arc_of;
    std::vector<RouteMetrics> metrics(graph.arcCount());
    for (unsigned i = 0; i < graph.arcCount(); ++i) {
        const auto id = graph.segmentIds()[i];
        arc_of[id] = i;
        for (const auto& arc : ARCS) if (arc.id == id) {
            metrics[i].duration_seconds = arc.seconds;
            metrics[i].co2e_grams = arc.grams;
            metrics[i].distance_meters = 100.0;
        }
    }
    const unsigned source = *graph.findNodeIndex(1), target = *graph.findNodeIndex(99);
    const WeightBuilderOptions weight_options{60.0, 100.0, 1000000};
    auto order = computeCchNodeOrder(network.value(), graph);
    auto initial = buildGraphSafeCchArcWeights(metrics, 1.0, weight_options, graph.nodeCount());
    if (!order.ok() || !initial.ok()) { std::cerr << "order/weights\n"; return EXIT_FAILURE; }
    auto cch_result = CchAdapter::create(graph, std::move(order.value()), initial.value().arc_weights);
    if (!cch_result.ok()) { std::cerr << "cch\n"; return EXIT_FAILURE; }
    auto& cch = cch_result.value();

    auto as_path = [&](const std::vector<RoadSegmentId>& ids) {
        ShortestPath path;
        for (auto id : ids) path.arc_indices.push_back(arc_of.at(id));
        return path;
    };
    auto ids_of = [&](const RouteCandidate& c) {
        std::vector<RoadSegmentId> ids;
        for (auto arc : c.path.arc_indices) ids.push_back(graph.segmentIds()[arc]);
        return ids;
    };
    auto contains = [&](const std::vector<RouteCandidate>& pool, const std::vector<RoadSegmentId>& ids) {
        return std::any_of(pool.begin(), pool.end(), [&](const RouteCandidate& c) { return ids_of(c) == ids; });
    };

    // Exact provider (Dijkstra on the scalarized weights) with optional overrides.
    std::set<double> queried;
    std::map<double, std::vector<RoadSegmentId>> overrides;
    ObjectiveQuery provider = [&](double p) -> Result<ObjectivePath> {
        queried.insert(p);
        auto weights = buildGraphSafeCchArcWeights(metrics, p, weight_options, graph.nodeCount());
        if (!weights.ok()) return Result<ObjectivePath>::failure(weights.error().code, weights.error().message);
        ShortestPath path;
        if (overrides.count(p)) {
            path = as_path(overrides.at(p));
            for (auto arc : path.arc_indices) path.total_cost += weights.value().arc_weights[arc];
        } else {
            auto natural = weights.value().arc_weights;
            for (RoadSegmentId id : {71, 72, 51, 52, 61, 62}) natural[arc_of.at(id)] = 1000000000u;
            auto found = dijkstraShortestPath(graph, natural, source, target);
            if (!found.ok()) return Result<ObjectivePath>::failure(found.error().code, found.error().message);
            path = std::move(found.value());
        }
        return Result<ObjectivePath>::success({std::move(path), weights.value().effective_integer_scale,
                                               weights.value().maximum_path_objective_error});
    };
    auto run = [&](const AlternativeRouteOptions& options) {
        queried.clear();
        return generateAlternativeRoutes(cch, graph, metrics, source, target, weight_options, options, provider);
    };

    AlternativeRouteOptions fixed;
    check(fixed.preference_sampling == PreferenceSampling::Fixed, "fixed sampling is the default");
    fixed.neighboring_steps_each_side = 0;
    fixed.max_pool_routes = 5;
    // C (200 s) and G (180 s) exceed the default 1.5x detour bound for extras
    // relative to A (100 s); that filter is separate, so widen it here and
    // check its interaction explicitly below.
    fixed.max_detour_factor = 3.0;
    auto fixed_pool = run(fixed);
    check(fixed_pool.ok() && fixed_pool.value().size() == 3 && contains(fixed_pool.value(), PATH_A) &&
          contains(fixed_pool.value(), PATH_B) && contains(fixed_pool.value(), PATH_D),
          "fixed sampling finds A, B, D only");
    check(queried == std::set<double>{0.0, 0.5, 1.0}, "fixed sampling queries exactly 0, p, 1");

    AlternativeRouteOptions adaptive = fixed;
    adaptive.preference_sampling = PreferenceSampling::Adaptive;
    adaptive.adaptive_samples = 5;
    auto adaptive_pool = run(adaptive);
    check(adaptive_pool.ok(), "adaptive sampling succeeds");
    check(queried.size() >= 3 && queried.size() <= 5, "adaptive_samples=5 bounds distinct preferences");
    check(queried.count(0.0) && queried.count(0.5) && queried.count(1.0), "adaptive keeps 0, p, 1");
    check(adaptive_pool.ok() && contains(adaptive_pool.value(), PATH_C),
          "adaptive bisection finds C between the eco and selected routes");
    check(adaptive_pool.ok() && contains(adaptive_pool.value(), PATH_A) &&
          contains(adaptive_pool.value(), PATH_B) && contains(adaptive_pool.value(), PATH_D),
          "adaptive keeps the essential routes");
    if (adaptive_pool.ok()) {
        const auto& first = adaptive_pool.value().front();
        check(std::find(first.matching_preferences.begin(), first.matching_preferences.end(), 1.0) !=
              first.matching_preferences.end(), "fastest stays first");
    }

    {
        auto default_detour = adaptive;
        default_detour.max_detour_factor = AlternativeRouteOptions{}.max_detour_factor;
        auto bounded = run(default_detour);
        check(bounded.ok() && queried.count(0.25) && !contains(bounded.value(), PATH_C),
              "adaptive extras still obey the detour bound (C sampled, then filtered at 1.5x)");
    }

    adaptive.adaptive_samples = 7;
    auto seven = run(adaptive);
    check(seven.ok() && queried.size() <= 7, "adaptive_samples=7 bounds distinct preferences");
    // Interval [p, p'] whose endpoints return the same path is never bisected:
    // with linear scalarization that path is optimal across the whole interval.
    check(!queried.count(0.875), "no bisection between two preferences that return the same path");

    // Strict Pareto dominance: E is worse than B on both axes and is dropped.
    adaptive.adaptive_samples = 5;
    overrides = {{0.25, PATH_E}};
    auto dominated = run(adaptive);
    check(dominated.ok() && !contains(dominated.value(), PATH_E), "strictly dominated extra is dropped");
    // Ties are not dominance: H equals B on (time, CO2e) and shares no arcs.
    overrides = {{0.25, PATH_H}};
    auto tie = run(adaptive);
    check(tie.ok() && contains(tie.value(), PATH_H), "an exact tie is not strict dominance");

    // Jaccard overlap: G shares 3 of 7 distinct arcs with B (0.4286).
    overrides = {{0.25, PATH_G}};
    adaptive.max_jaccard_overlap = 0.4;
    auto strict_overlap = run(adaptive);
    check(strict_overlap.ok() && !contains(strict_overlap.value(), PATH_G),
          "extra above the Jaccard threshold is dropped");
    adaptive.max_jaccard_overlap = 0.5;
    auto loose_overlap = run(adaptive);
    check(loose_overlap.ok() && contains(loose_overlap.value(), PATH_G),
          "extra below the Jaccard threshold is kept");
    // Essentials are never removed by the overlap filter.
    overrides = {{0.0, PATH_G}};
    adaptive.max_jaccard_overlap = 0.0;
    auto essentials = run(adaptive);
    check(essentials.ok() && contains(essentials.value(), PATH_G) && contains(essentials.value(), PATH_B),
          "overlapping essential routes are both kept");
    overrides.clear();

    // Validation.
    adaptive.max_jaccard_overlap = 0.5;
    for (unsigned bad : {4u, 8u}) {
        adaptive.adaptive_samples = bad;
        auto result = run(adaptive);
        check(!result.ok() && result.error().code == ErrorCode::InvalidArgument,
              "adaptive_samples outside 5..7 is rejected");
    }
    adaptive.adaptive_samples = 5;
    for (double bad : {-0.1, 1.1, std::nan("")}) {
        adaptive.max_jaccard_overlap = bad;
        auto result = run(adaptive);
        check(!result.ok() && result.error().code == ErrorCode::InvalidArgument,
              "max_jaccard_overlap outside [0, 1] is rejected");
    }

    // Engine configuration: off by default, keys parse and validate.
    check(EngineOptions{}.alternative_strategy == "fixed", "engine default strategy is fixed");
    const std::string root = ECOROUTE_SOURCE_DIR;
    auto load = [&](const std::string& extra) {
        const auto path = fs::temp_directory_path() / "ecoroute_test_adaptive.conf";
        std::ofstream(path) << "graph_file=" << root << "/fixtures/toy_graph\n"
                            << "traffic_file=" << root << "/fixtures/toy_traffic\n"
                            << "vehicle_profiles_file=" << root << "/config/vehicle_profiles.example.csv\n"
                            << extra;
        auto loaded = loadEngineOptions(path.string());
        fs::remove(path);
        return loaded;
    };
    auto configured = load("alternative_strategy=adaptive\nadaptive_samples=6\nalternative_max_jaccard=0.7\n");
    check(configured.ok() && configured.value().alternative_strategy == "adaptive" &&
          configured.value().adaptive_samples == 6 && configured.value().alternative_max_jaccard == 0.7,
          "adaptive config keys parse");
    check(!load("alternative_strategy=greedy\n").ok(), "unknown strategy rejected");
    check(!load("adaptive_samples=9\n").ok(), "adaptive_samples outside 5..7 rejected by config");
    check(!load("alternative_max_jaccard=2\n").ok(), "alternative_max_jaccard outside [0, 1] rejected by config");

    // Default (fixed) engine output is byte-identical to the pre-change golden.
    auto engine = Engine::create(load("").value());
    std::ifstream golden_file(root + "/tests/golden/toy_routes_fixed.jsonl");
    std::string golden_line;
    for (double p : {0.0, 0.3, 0.5, 1.0}) {
        RouteRequest request;
        request.vehicle_profile_id = "petrol_demo";
        request.departure_time_unix_seconds = 1800000000;
        request.urgency_preference = p;
        auto result = engine.value().routeNodes(1, 4, request);
        std::getline(golden_file, golden_line);
        check(result.ok() && routeResponseJson(result.value()) == golden_line,
              "fixed strategy output unchanged at p=" + std::to_string(p));
    }
    // With adaptive enabled the toy routes are still valid responses.
    auto adaptive_engine = Engine::create(configured.value());
    RouteRequest request;
    request.vehicle_profile_id = "petrol_demo";
    request.departure_time_unix_seconds = 1800000000;
    auto adaptive_result = adaptive_engine.value().routeNodes(1, 4, request);
    check(adaptive_result.ok() && !adaptive_result.value().routes.empty() &&
          adaptive_result.value().routes.size() <= 3, "adaptive engine returns 1..3 routes");
    return failures ? EXIT_FAILURE : EXIT_SUCCESS;
}
