/* Objective warm-up after a traffic load (SRS NFR-PERF-2, Change Plan S7.5):
 * the configured preferences (default 0, 0.5, 1) are customized for every
 * profile when a snapshot loads (create, update, prepare), so the first query
 * at those preferences pays no CCH customization. */
#include "ecoroute/engine.hpp"

#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <string>
#include <vector>

using namespace ecoroute;
namespace fs = std::filesystem;

int main() {
    int failures = 0;
    auto check = [&](bool condition, const char* name) {
        if (!condition) { std::cerr << "FAILED: " << name << '\n'; ++failures; }
    };
    const std::string source = ECOROUTE_SOURCE_DIR;
    const std::string updated = source + "/fixtures/toy_traffic_updated";
    const std::vector<std::string> profiles{"petrol_demo", "diesel_demo", "hybrid_demo", "electric_demo"};

    check(EngineOptions{}.warm_up_preferences == std::vector<double>{0.0, 0.5, 1.0},
          "default warm-up preferences are 0, 0.5, 1");

    auto options = loadEngineOptions(source + "/config/engine.example.conf");
    check(options.ok(), "configuration");
    if (!options.ok()) return EXIT_FAILURE;

    RouteRequest request;
    request.departure_time_unix_seconds = 1800000000;
    request.urgency_preference = 0.5;
    // Every profile at p=0.5 needs objectives 1.0, 0.5 and 0.0.
    auto misses_for_all_profiles = [&](Engine& engine) {
        const auto before = engine.cacheStatistics().objective_misses;
        for (const auto& profile : profiles) {
            request.vehicle_profile_id = profile;
            if (!engine.routeNodes(1, 4, request).ok()) return std::size_t(999);
        }
        return engine.cacheStatistics().objective_misses - before;
    };

    {
        auto engine = Engine::create(options.value());
        check(engine.ok(), "engine");
        if (!engine.ok()) return EXIT_FAILURE;
        // Example config caps max_cached_objectives at 6; warm-up must still fit 4 x 3.
        check(engine.value().cacheStatistics().warmed_objectives == profiles.size() * 3,
              "create warms 3 preferences per profile");
        check(misses_for_all_profiles(engine.value()) == 0, "no customization on first queries after create");

        check(engine.value().updateTraffic(updated).ok(), "update");
        check(engine.value().cacheStatistics().warmed_objectives == profiles.size() * 3,
              "update re-warms for the new snapshot");
        check(misses_for_all_profiles(engine.value()) == 0, "no customization on first queries after update");
    }
    {
        auto engine = Engine::create(options.value());
        check(engine.ok() && engine.value().prepareTraffic(updated).ok(), "prepare");
        if (engine.ok()) {
            check(engine.value().activateTraffic("toy-traffic-v2").ok(), "activate");
            check(misses_for_all_profiles(engine.value()) == 0,
                  "objectives warmed during prepare are used after activate");
        }
    }
    {
        auto cold = options.value();
        cold.warm_up_preferences.clear();
        auto engine = Engine::create(cold);
        check(engine.ok(), "engine without warm-up");
        if (engine.ok()) {
            check(engine.value().cacheStatistics().warmed_objectives == 0, "empty list disables warm-up");
            check(misses_for_all_profiles(engine.value()) > 0, "without warm-up the first queries customize");
        }
    }
    {
        // Config key parsing.
        auto write = [&](const std::string& value) {
            const auto path = fs::temp_directory_path() / "ecoroute_test_warm_up.conf";
            std::ofstream(path) << "graph_file=" << source << "/fixtures/toy_graph\n"
                                << "traffic_file=" << source << "/fixtures/toy_traffic\n"
                                << "vehicle_profiles_file=" << source << "/config/vehicle_profiles.example.csv\n"
                                << "warm_up_preferences=" << value << '\n';
            auto loaded = loadEngineOptions(path.string());
            fs::remove(path);
            return loaded;
        };
        auto custom = write("0.25,0.75");
        check(custom.ok() && custom.value().warm_up_preferences == std::vector<double>{0.25, 0.75},
              "warm_up_preferences parses a list");
        auto empty = write("");
        check(empty.ok() && empty.value().warm_up_preferences.empty(), "empty value disables warm-up");
        check(!write("1.5").ok(), "preference outside [0, 1] is rejected");
        check(!write("0,abc").ok(), "non-numeric preference is rejected");
    }
    return failures ? EXIT_FAILURE : EXIT_SUCCESS;
}
