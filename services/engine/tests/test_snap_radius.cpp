/* Snap radius (SRS FR-ROUTE-3): default 250 m, configurable via
 * max_snap_distance_meters, enforced on coordinate requests. */
#include "ecoroute/engine.hpp"

#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <string>

using namespace ecoroute;
namespace fs = std::filesystem;

int main() {
    int failures = 0;
    auto check = [&](bool condition, const char* name) {
        if (!condition) { std::cerr << "FAILED: " << name << '\n'; ++failures; }
    };
    const std::string source = ECOROUTE_SOURCE_DIR;

    check(EngineOptions{}.max_snap_distance_meters == 250.0, "built-in default is 250 m");

    // A config that omits max_snap_distance_meters gets the default.
    const auto config = fs::temp_directory_path() / "ecoroute_test_snap_radius.conf";
    std::ofstream(config) << "graph_file=" << source << "/fixtures/toy_graph\n"
                          << "traffic_file=" << source << "/fixtures/toy_traffic\n"
                          << "vehicle_profiles_file=" << source << "/config/vehicle_profiles.example.csv\n";
    auto options = loadEngineOptions(config.string());
    fs::remove(config);
    check(options.ok(), "config without snap key loads");
    if (!options.ok()) return EXIT_FAILURE;
    check(options.value().max_snap_distance_meters == 250.0, "config without key uses 250 m");

    RouteRequest request;
    request.vehicle_profile_id = "petrol_demo";
    request.departure_time_unix_seconds = 1800000000;
    // About 300 m north of toy node 3 (40.01, -74); node 3 has an outgoing arc.
    request.origin = {40.0127, -74.0};
    request.destination = {40.01, -73.99}; // exactly node 4

    {
        auto engine = Engine::create(options.value());
        check(engine.ok(), "engine with default radius");
        if (engine.ok()) {
            auto result = engine.value().route(request);
            check(!result.ok() && result.error().code == ErrorCode::SnapFailed,
                  "origin ~300 m away is rejected at the 250 m default");
        }
    }
    {
        auto wider = options.value();
        wider.max_snap_distance_meters = 400.0;
        auto engine = Engine::create(wider);
        check(engine.ok(), "engine with 400 m radius");
        if (engine.ok()) {
            auto result = engine.value().route(request);
            check(result.ok(), "origin ~300 m away snaps with a 400 m override");
            if (result.ok()) {
                const double snapped = result.value().origin_snap_distance_meters;
                check(snapped > 250.0 && snapped < 400.0, "reported snap distance is ~300 m");
            }
        }
    }
    return failures ? EXIT_FAILURE : EXIT_SUCCESS;
}
