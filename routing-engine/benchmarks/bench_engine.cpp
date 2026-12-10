/*
 * File: bench_engine.cpp
 * Purpose: End-to-end Engine latency around traffic updates on a SYNTHETIC grid.
 *
 * Measures what a routing worker sees after each traffic publication:
 *   - update_ms:       Engine::updateTraffic wall time
 *   - first_query_ms:  first routeNodes call per profile after the update
 *                      (objective and route caches are cold for that profile)
 *   - warm_query_ms:   a second, different node pair for the same profile and
 *                      preference (objectives cached, route cache miss)
 *   - prepare_ms / activate_ms: the two-phase swap on further snapshots
 *
 * All data is synthetic: grid geometry, traffic factors and the demo vehicle
 * profiles in config/vehicle_profiles.example.csv. The numbers describe this
 * engine on this machine, not any city.
 *
 * Usage: ecoroute_bench_engine [target_arcs=75000] [rounds=5] [preference=0.5]
 *                              [warm_up=default|none] [strategy=fixed|adaptive]
 * warm_up=none disables objective warm-up, reproducing pre-warm-up behaviour.
 * After the update rounds, 200 seeded node pairs are routed for the first
 * profile to compare alternative-route strategies (latency, routes returned).
 */
#include "ecoroute/engine.hpp"
#include "synthetic_grid.hpp"

#include <algorithm>
#include <charconv>
#include <chrono>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <random>
#include <stdexcept>
#include <string>
#include <vector>
#ifndef _WIN32
#include <sys/resource.h>
#endif

#ifndef ECOROUTE_SOURCE_DIR
#error "ECOROUTE_SOURCE_DIR must be defined by the build."
#endif

using namespace ecoroute;
namespace fs = std::filesystem;
namespace {
using Clock = std::chrono::steady_clock;
constexpr std::int64_t DEPARTURE = 1800000000;
constexpr std::uint32_t SEED = 20261025u;

double milliseconds(Clock::time_point start) {
    return std::chrono::duration<double, std::milli>(Clock::now() - start).count();
}
template <class T>
T take(Result<T> result) {
    if (!result.ok()) throw std::runtime_error(result.error().message);
    return std::move(result.value());
}
void require(Result<void> result) {
    if (!result.ok()) throw std::runtime_error(result.error().message);
}
unsigned long parseUnsigned(const std::string& text, unsigned long low, unsigned long high) {
    unsigned long value = 0;
    const auto parsed = std::from_chars(text.data(), text.data() + text.size(), value);
    if (parsed.ec != std::errc{} || parsed.ptr != text.data() + text.size() || value < low || value > high)
        throw std::runtime_error("Invalid benchmark argument: " + text);
    return value;
}
double parsePreference(const std::string& text) {
    std::size_t used = 0;
    const double value = std::stod(text, &used);
    if (used != text.size() || !(value >= 0.0 && value <= 1.0))
        throw std::runtime_error("Preference must be in [0, 1].");
    return value;
}

void writeGraph(const fs::path& directory, const bench::SyntheticGrid& grid) {
    fs::create_directories(directory);
    std::ofstream(directory / "metadata.txt") << "schema_version=1\ngraph_version=synthetic-grid-v1\n";
    std::ofstream nodes(directory / "nodes.csv");
    nodes << std::setprecision(10) << "node_id,latitude,longitude,elevation_meters\n";
    for (const auto& node : grid.nodes)
        nodes << node.id << ',' << node.location.latitude << ',' << node.location.longitude << ",0\n";
    std::ofstream edges(directory / "edges.csv");
    edges << "edge_id,from_node_id,to_node_id,length_meters,speed_limit_kph,road_class\n";
    for (const auto& edge : grid.edges)
        edges << edge.id << ',' << edge.from << ',' << edge.to << ',' << edge.length_meters << ','
              << *edge.speed_limit_kph << ",synthetic\n";
}

// Synthetic multipliers in [1.0, 1.9]; each version differs so a publish is never a no-op.
void writeTraffic(const fs::path& directory, const bench::SyntheticGrid& grid, unsigned version) {
    fs::create_directories(directory);
    std::ofstream(directory / "metadata.txt")
        << "schema_version=1\ngraph_version=synthetic-grid-v1\ntraffic_version=synthetic-traffic-"
        << version << "\nvalid_from_unix_seconds=" << 1700000000 + version
        << "\nvalid_until_unix_seconds=2000000000\n";
    std::ofstream factors(directory / "factors.csv");
    factors << "edge_id,travel_time_multiplier\n";
    for (const auto& edge : grid.edges)
        factors << edge.id << ',' << 1.0 + static_cast<double>((edge.id * 7 + version * 13) % 10) / 10.0
                << '\n';
}

std::vector<std::string> profileIds(const fs::path& csv) {
    std::ifstream input(csv);
    std::string line;
    std::getline(input, line);
    std::vector<std::string> ids;
    while (std::getline(input, line))
        if (!line.empty()) ids.push_back(line.substr(0, line.find(',')));
    return ids;
}

std::uint64_t peakResidentBytes() {
#if defined(_WIN32)
    return 0;
#else
    rusage info{};
    if (getrusage(RUSAGE_SELF, &info) != 0) return 0;
#ifdef __APPLE__
    return static_cast<std::uint64_t>(info.ru_maxrss);
#else
    return static_cast<std::uint64_t>(info.ru_maxrss) * 1024;
#endif
#endif
}

struct Summary {
    double median = 0, max = 0;
};
Summary summarize(std::vector<double> values) {
    if (values.empty()) return {};
    std::sort(values.begin(), values.end());
    const auto n = values.size();
    const double median = n % 2 ? values[n / 2] : (values[n / 2 - 1] + values[n / 2]) / 2;
    return {median, values.back()};
}
} // namespace

int main(int argc, char** argv) {
    fs::path work;
    try {
        if (argc > 6) throw std::runtime_error(
            "Usage: ecoroute_bench_engine [target_arcs=75000] [rounds=5] [preference=0.5] "
            "[warm_up=default|none] [strategy=fixed|adaptive]");
        const auto target_arcs = argc > 1 ? parseUnsigned(argv[1], 100, 5000000) : 75000;
        const auto rounds = static_cast<unsigned>(argc > 2 ? parseUnsigned(argv[2], 1, 1000) : 5);
        const double preference = argc > 3 ? parsePreference(argv[3]) : 0.5;
        const std::string warm_up = argc > 4 ? argv[4] : "default";
        if (warm_up != "default" && warm_up != "none") throw std::runtime_error("warm_up must be default or none.");
        const std::string strategy = argc > 5 ? argv[5] : "fixed";
        if (strategy != "fixed" && strategy != "adaptive") throw std::runtime_error("strategy must be fixed or adaptive.");

        const unsigned side = bench::syntheticSideForArcs(target_arcs);
        const auto grid = bench::syntheticGridParts(side);
        work = fs::temp_directory_path() /
               ("ecoroute-bench-engine-" + std::to_string(Clock::now().time_since_epoch().count()));
        writeGraph(work / "graph", grid);
        for (unsigned version = 0; version <= 2 * rounds; ++version)
            writeTraffic(work / ("traffic-" + std::to_string(version)), grid, version);

        EngineOptions options;
        options.graph_file = (work / "graph").string();
        options.traffic_file = (work / "traffic-0").string();
        options.vehicle_profiles_file = ECOROUTE_SOURCE_DIR "/config/vehicle_profiles.example.csv";
        const auto profiles = profileIds(options.vehicle_profiles_file);
        if (warm_up == "none") options.warm_up_preferences.clear();
        options.alternative_strategy = strategy;

        const auto create_start = Clock::now();
        auto engine = take(Engine::create(options));
        const double create_ms = milliseconds(create_start);

        std::mt19937 random(SEED);
        auto node = [&] { return static_cast<std::uint64_t>(random() % grid.nodes.size()) + 1; };
        RouteRequest request;
        request.departure_time_unix_seconds = DEPARTURE;
        request.urgency_preference = preference;

        std::vector<double> update_ms, first_query_ms, first_profile_first_query_ms, warm_query_ms;
        for (unsigned round = 1; round <= rounds; ++round) {
            const auto update_start = Clock::now();
            require(engine.updateTraffic((work / ("traffic-" + std::to_string(round))).string()));
            update_ms.push_back(milliseconds(update_start));
            for (std::size_t p = 0; p < profiles.size(); ++p) {
                request.vehicle_profile_id = profiles[p];
                for (int pass = 0; pass < 2; ++pass) {
                    const auto source = node(), target = node();
                    const auto start = Clock::now();
                    take(engine.routeNodes(source, target, request));
                    const double elapsed = milliseconds(start);
                    if (pass == 0) {
                        first_query_ms.push_back(elapsed);
                        if (p == 0) first_profile_first_query_ms.push_back(elapsed);
                    } else {
                        warm_query_ms.push_back(elapsed);
                    }
                }
            }
        }
        std::vector<double> prepare_ms, activate_ms;
        for (unsigned round = rounds + 1; round <= 2 * rounds; ++round) {
            const auto prepare_start = Clock::now();
            require(engine.prepareTraffic((work / ("traffic-" + std::to_string(round))).string()));
            prepare_ms.push_back(milliseconds(prepare_start));
            const auto activate_start = Clock::now();
            require(engine.activateTraffic("synthetic-traffic-" + std::to_string(round)));
            activate_ms.push_back(milliseconds(activate_start));
        }
        const auto prepare = summarize(prepare_ms), activate = summarize(activate_ms);

        constexpr unsigned SAMPLE_QUERIES = 200;
        std::vector<double> sample_ms;
        std::size_t routes_total = 0, three_route_responses = 0;
        request.vehicle_profile_id = profiles.front();
        for (unsigned i = 0; i < SAMPLE_QUERIES; ++i) {
            const auto source = node(), target = node();
            const auto start = Clock::now();
            auto response = take(engine.routeNodes(source, target, request));
            sample_ms.push_back(milliseconds(start));
            routes_total += response.routes.size();
            three_route_responses += response.routes.size() == 3;
        }
        const auto sample = summarize(sample_ms);
        const auto update = summarize(update_ms), first = summarize(first_query_ms),
                   first_profile = summarize(first_profile_first_query_ms),
                   warm = summarize(warm_query_ms);

        std::cout << std::fixed << std::setprecision(3)
            << "{\n  \"benchmark\": \"engine-update-first-query\""
            << ",\n  \"synthetic\": true"
            << ",\n  \"dataset\": \"synthetic-directed-grid (not a real road network)\""
            << ",\n  \"traffic\": \"synthetic multipliers 1.0-1.9\""
            << ",\n  \"profiles_file\": \"config/vehicle_profiles.example.csv (demo values)\""
            << ",\n  \"seed\": " << SEED
            << ",\n  \"grid_side\": " << side
            << ",\n  \"nodes\": " << grid.nodes.size()
            << ",\n  \"arcs\": " << grid.edges.size()
            << ",\n  \"target_arcs\": " << target_arcs
            << ",\n  \"rounds\": " << rounds
            << ",\n  \"profiles\": " << profiles.size()
            << ",\n  \"preference\": " << preference
            << ",\n  \"warm_up\": \"" << warm_up << "\""
            << ",\n  \"alternative_strategy\": \"" << strategy << "\""
            << ",\n  \"compiler\": \"" << __VERSION__ << "\""
            << ",\n  \"engine_create_ms\": " << create_ms
            << ",\n  \"update_ms_median\": " << update.median
            << ",\n  \"update_ms_max\": " << update.max
            << ",\n  \"prepare_ms_median\": " << prepare.median
            << ",\n  \"activate_ms_median\": " << activate.median
            << ",\n  \"activate_ms_max\": " << activate.max
            << ",\n  \"first_query_after_update_ms_median\": " << first_profile.median
            << ",\n  \"first_query_after_update_ms_max\": " << first_profile.max
            << ",\n  \"first_query_per_profile_ms_median\": " << first.median
            << ",\n  \"first_query_per_profile_ms_max\": " << first.max
            << ",\n  \"warm_query_ms_median\": " << warm.median
            << ",\n  \"warm_query_ms_max\": " << warm.max
            << ",\n  \"sample_queries\": " << SAMPLE_QUERIES
            << ",\n  \"sample_query_ms_median\": " << sample.median
            << ",\n  \"sample_query_ms_max\": " << sample.max
            << ",\n  \"sample_routes_per_response_mean\": "
            << static_cast<double>(routes_total) / SAMPLE_QUERIES
            << ",\n  \"sample_responses_with_3_routes\": " << three_route_responses
            << ",\n  \"peak_resident_bytes\": " << peakResidentBytes()
            << "\n}\n";
        fs::remove_all(work);
        return 0;
    } catch (const std::exception& error) {
        std::error_code ignored;
        if (!work.empty()) fs::remove_all(work, ignored);
        std::cerr << "Benchmark failed: " << error.what() << '\n';
        return 1;
    }
}
