/* Two-phase traffic swap (SRS FR-TRAF-3, Change Plan S7.4):
 * prepareTraffic stages a snapshot without affecting queries; activateTraffic
 * flips to it only if the version matches; a failed prepare leaves both the
 * active and any previously staged snapshot untouched. */
#include "ecoroute/engine.hpp"

#include <cstdlib>
#include <iostream>
#include <string>

using namespace ecoroute;

int main() {
    int failures = 0;
    auto check = [&](bool condition, const char* name) {
        if (!condition) { std::cerr << "FAILED: " << name << '\n'; ++failures; }
    };
    const std::string source = ECOROUTE_SOURCE_DIR;
    const std::string updated = source + "/fixtures/toy_traffic_updated";
    const std::string missing = source + "/fixtures/does_not_exist";
    auto options = loadEngineOptions(source + "/config/engine.example.conf");
    check(options.ok(), "configuration");
    if (!options.ok()) return EXIT_FAILURE;
    auto created = Engine::create(options.value());
    check(created.ok(), "engine");
    if (!created.ok()) return EXIT_FAILURE;
    auto& engine = created.value();

    RouteRequest request;
    request.vehicle_profile_id = "petrol_demo";
    request.departure_time_unix_seconds = 1800000000;
    auto traffic_of_route = [&] {
        auto result = engine.routeNodes(1, 4, request);
        return result.ok() ? result.value().traffic_version : std::string("<error>");
    };

    check(engine.status().staged_traffic_version.empty(), "nothing staged at start");

    auto bad = engine.prepareTraffic(missing);
    check(!bad.ok(), "prepare of a missing directory fails");
    check(engine.status().traffic_version == "toy-traffic-v1", "failed prepare keeps active version");
    check(engine.status().staged_traffic_version.empty(), "failed prepare stages nothing");

    auto prepared = engine.prepareTraffic(updated);
    check(prepared.ok(), "prepare of a valid snapshot succeeds");
    check(engine.status().traffic_version == "toy-traffic-v1", "prepare does not change active version");
    check(engine.status().staged_traffic_version == "toy-traffic-v2", "prepare stages the new version");
    check(traffic_of_route() == "toy-traffic-v1", "queries still use the active version after prepare");

    check(!engine.prepareTraffic(missing).ok(), "second bad prepare fails");
    check(engine.status().staged_traffic_version == "toy-traffic-v2",
          "failed prepare leaves the previously staged snapshot");

    auto wrong = engine.activateTraffic("toy-traffic-v9");
    check(!wrong.ok() && wrong.error().code == ErrorCode::VersionMismatch,
          "activate with a version that is not staged is VersionMismatch");
    check(engine.status().traffic_version == "toy-traffic-v1", "rejected activate keeps active version");
    check(engine.status().staged_traffic_version == "toy-traffic-v2", "rejected activate keeps staged slot");

    auto activated = engine.activateTraffic("toy-traffic-v2");
    check(activated.ok(), "activate of the staged version succeeds");
    check(engine.status().traffic_version == "toy-traffic-v2", "activate switches the active version");
    check(engine.status().staged_traffic_version.empty(), "activate empties the staged slot");
    check(traffic_of_route() == "toy-traffic-v2", "queries use the new version after activate");

    auto again = engine.activateTraffic("toy-traffic-v2");
    check(!again.ok() && again.error().code == ErrorCode::VersionMismatch,
          "activate with nothing staged is VersionMismatch");

    // prepare+activate must be observationally identical to update.
    auto reference = Engine::create(options.value());
    check(reference.ok() && reference.value().updateTraffic(updated).ok(), "reference update");
    if (reference.ok()) {
        auto a = engine.routeNodes(1, 4, request);
        auto b = reference.value().routeNodes(1, 4, request);
        check(a.ok() && b.ok() && routeResponseJson(a.value()) == routeResponseJson(b.value()),
              "prepare+activate gives the same response as update");
    }

    // engineStatusJson carries the additive field.
    check(engineStatusJson(engine.status()).find("\"staged_traffic_version\"") != std::string::npos,
          "status JSON includes staged_traffic_version");
    return failures ? EXIT_FAILURE : EXIT_SUCCESS;
}
