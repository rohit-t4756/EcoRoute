/*
 * Coordinates graph loading, immutable traffic metrics, exact objective caching,
 * CCH search, physical evaluation, endpoint snapping and public route selection.
 */
#include "ecoroute/engine.hpp"
#include "graph/graph_loader.hpp"
#include "graph/snapper.hpp"
#include "runtime/configuration.hpp"
#include "runtime/order_cache.hpp"
#include "runtime/snapshot_manager.hpp"
#include "search/alternatives.hpp"
#include "search/cch_adapter.hpp"
#include "search/cch_order.hpp"

#include <algorithm>
#include <atomic>
#include <cmath>
#include <filesystem>
#include <iomanip>
#include <limits>
#include <list>
#include <locale>
#include <mutex>
#include <new>
#include <optional>
#include <sstream>
#include <thread>

namespace ecoroute {
namespace {
template<class T> Result<T> failure(const Error& error) {
    return Result<T>::failure(error.code, error.message);
}
Result<void> validateRequest(const RouteRequest& r) {
    if (!std::isfinite(r.urgency_preference) || r.urgency_preference < 0.0 ||
        r.urgency_preference > 1.0 || r.vehicle_profile_id.empty() ||
        r.departure_time_unix_seconds < 0 ||
        !std::isfinite(r.max_extra_time_ratio) || r.max_extra_time_ratio < 0.0 ||
        !std::isfinite(r.max_extra_time_seconds) || r.max_extra_time_seconds < 0.0 ||
        r.max_routes < 1 || r.max_routes > 3) {
        return Result<void>::failure(ErrorCode::InvalidArgument,
            "Invalid preference, vehicle, departure, detour threshold or route count (1..3).");
    }
    return Result<void>::success();
}
TrafficPolicy trafficPolicy(const EngineOptions& o) {
    return {o.allow_missing_traffic ? MissingTrafficPolicy::FreeFlow : MissingTrafficPolicy::Reject,
            o.max_traffic_multiplier};
}
Result<TrafficSnapshot> loadTrafficDirectory(const std::string& directory, const RoutingGraph& graph,
                                             const std::string& graph_version, const EngineOptions& options) {
    const std::filesystem::path path(directory);
    return loadTrafficSnapshot({path / "metadata.txt", path / "factors.csv"}, graph, graph_version,
                               trafficPolicy(options));
}
bool sameCoordinate(const Coordinate& a, const Coordinate& b) {
    return a.latitude == b.latitude && a.longitude == b.longitude;
}
std::string requestKey(unsigned source, unsigned target, const RouteRequest& r,
                       const SnapResult& from, const SnapResult& to) {
    std::ostringstream out;
    out.imbue(std::locale::classic());
    // Hexadecimal floating-point retains exact double preferences and coordinates.
    out << source << ' ' << target << ' ' << std::quoted(r.vehicle_profile_id) << ' '
        << r.departure_time_unix_seconds << ' ' << r.max_routes << ' ' << std::hexfloat
        << r.urgency_preference << ' ' << r.max_extra_time_ratio << ' '
        << r.max_extra_time_seconds << ' ' << from.distance_meters << ' '
        << to.distance_meters;
    return out.str();
}
} // namespace

struct Engine::Impl {
    EngineOptions options;
    std::shared_ptr<const LoadedGraphSnapshot> graph;
    NodeSnapper snapper;
    std::unique_ptr<SnapshotManager> snapshots;
    mutable CchAdapter topology;

    struct PreparedObjective {
        std::shared_ptr<const MetricSnapshot> snapshot;
        std::string profile;
        double preference;
        std::shared_ptr<CchAdapter> cch;
        double scale;
        double error_bound;
        bool pinned = false;  // warmed at load; not subject to the LRU cap
    };
    struct CachedRoute {
        std::shared_ptr<const MetricSnapshot> snapshot;
        std::string key;
        RouteResponse response;
    };
    mutable std::mutex cache_mutex;
    mutable std::list<PreparedObjective> objectives;
    mutable std::list<CachedRoute> routes;
    // Guarded by cache_mutex.
    mutable std::uint64_t objective_hits = 0;
    mutable std::uint64_t objective_misses = 0;
    std::size_t warmed_objectives = 0;

    Impl(EngineOptions opts, std::shared_ptr<const LoadedGraphSnapshot> loaded,
         NodeSnapper index, std::unique_ptr<SnapshotManager> manager, CchAdapter hierarchy)
        : options(std::move(opts)), graph(std::move(loaded)), snapper(std::move(index)),
          snapshots(std::move(manager)), topology(std::move(hierarchy)) {}

    static bool matches(const PreparedObjective& o, const std::shared_ptr<const MetricSnapshot>& snapshot,
                        const std::string& profile, double preference) {
        return o.snapshot == snapshot && o.profile == profile && o.preference == preference;
    }

    // Builds one customized objective. Thread-safe: reads the shared topology only.
    Result<PreparedObjective> customize(const std::shared_ptr<const MetricSnapshot>& snapshot,
                                        const std::string& profile, double preference) const {
        const auto* metrics = snapshot->profileMetrics(profile);
        if (!metrics) return Result<PreparedObjective>::failure(ErrorCode::UnsupportedProfile,
                                                               "Unknown vehicle profile.");
        WeightBuilderOptions weight_options{options.reference_time_seconds,
                                             options.reference_co2e_grams, options.integer_scale};
        auto weights = buildGraphSafeCchArcWeights(*metrics, preference, weight_options,
                                                   graph->routing_graph.nodeCount());
        if (!weights.ok()) return failure<PreparedObjective>(weights.error());
        const double scale = weights.value().effective_integer_scale;
        const double bound = weights.value().maximum_path_objective_error;
        auto customized = topology.withWeights(std::move(weights.value().arc_weights));
        if (!customized.ok()) return failure<PreparedObjective>(customized.error());
        return Result<PreparedObjective>::success({snapshot, profile, preference,
            std::make_shared<CchAdapter>(std::move(customized.value())), scale, bound});
    }

    // Caller holds cache_mutex. Drops least-recently-used unpinned entries.
    void evictUnpinned() const {
        auto unpinned = static_cast<std::size_t>(std::count_if(objectives.begin(), objectives.end(),
            [](const PreparedObjective& o) { return !o.pinned; }));
        auto it = objectives.end();
        while (unpinned > options.max_cached_objectives && it != objectives.begin()) {
            --it;
            if (!it->pinned) { it = objectives.erase(it); --unpinned; }
        }
    }

    Result<PreparedObjective> objective(const std::shared_ptr<const MetricSnapshot>& snapshot,
                                        const std::string& profile, double preference) const {
        {
            std::lock_guard<std::mutex> lock(cache_mutex);
            for (auto it = objectives.begin(); it != objectives.end(); ++it) {
                if (matches(*it, snapshot, profile, preference)) {
                    objectives.splice(objectives.begin(), objectives, it);
                    ++objective_hits;
                    return Result<PreparedObjective>::success(objectives.front());
                }
            }
            ++objective_misses;
        }
        auto result = customize(snapshot, profile, preference);
        if (!result.ok()) return result;
        std::lock_guard<std::mutex> lock(cache_mutex);
        // A concurrent request may have prepared the same exact objective.
        for (const auto& cached : objectives)
            if (matches(cached, snapshot, profile, preference))
                return Result<PreparedObjective>::success(cached);
        objectives.push_front(result.value());
        evictUnpinned();
        return result;
    }

    // Customizes warm_up_preferences for every profile of a not-yet-visible
    // bundle, in parallel, and pins them. Any failure fails the load.
    Result<void> warm(const std::shared_ptr<const MetricSnapshot>& snapshot) {
        std::vector<std::pair<std::string, double>> tasks;
        for (const auto& profile : snapshot->profileIds())
            for (double preference : options.warm_up_preferences)
                if (std::none_of(tasks.begin(), tasks.end(), [&](const auto& t) {
                        return t.first == profile && t.second == preference; }))
                    tasks.emplace_back(profile, preference);
        std::vector<std::optional<Result<PreparedObjective>>> results(tasks.size());
        std::atomic<std::size_t> next{0};
        auto worker = [&] {
            for (std::size_t i = next++; i < tasks.size(); i = next++) {
                try {
                    results[i] = customize(snapshot, tasks[i].first, tasks[i].second);
                } catch (const std::bad_alloc&) {
                    results[i] = Result<PreparedObjective>::failure(ErrorCode::ResourceExhausted,
                                                                    "Warm-up exhausted memory.");
                } catch (const std::exception& e) {
                    results[i] = Result<PreparedObjective>::failure(ErrorCode::InternalError, e.what());
                }
            }
        };
        const std::size_t thread_count = std::min<std::size_t>(
            tasks.size(), std::max(1u, std::thread::hardware_concurrency()));
        std::vector<std::thread> threads;
        for (std::size_t t = 1; t < thread_count; ++t) threads.emplace_back(worker);
        worker();
        for (auto& thread : threads) thread.join();
        for (auto& result : results)
            if (!result->ok()) return Result<void>::failure(result->error().code,
                "Objective warm-up failed: " + result->error().message);
        std::lock_guard<std::mutex> lock(cache_mutex);
        for (auto& result : results) {
            auto prepared = std::move(result->value());
            prepared.pinned = true;
            objectives.push_front(std::move(prepared));
        }
        warmed_objectives = tasks.size();
        return Result<void>::success();
    }

    // Drops cache entries that belong to neither the active nor the staged bundle.
    void retainCurrentSnapshots() {
        const auto active = snapshots->current();
        const auto staged = snapshots->staged();
        std::lock_guard<std::mutex> lock(cache_mutex);
        objectives.remove_if([&](const PreparedObjective& o) { return o.snapshot != active && o.snapshot != staged; });
        routes.remove_if([&](const CachedRoute& r) { return r.snapshot != active && r.snapshot != staged; });
    }

    // Load, prepare, pre-check and warm a bundle that is not yet visible to queries.
    Result<std::shared_ptr<const MetricSnapshot>> prepareWarmBundle(const std::string& directory) {
        using R = Result<std::shared_ptr<const MetricSnapshot>>;
        auto traffic = loadTrafficDirectory(directory, graph->routing_graph, graph->graph_version, options);
        if (!traffic.ok()) return R::failure(traffic.error().code, traffic.error().message);
        auto bundle = snapshots->prepareBundle(std::move(traffic.value()));
        if (!bundle.ok()) return bundle;
        auto valid = snapshots->checkAgainstActive(*bundle.value());
        if (!valid.ok()) return R::failure(valid.error().code, valid.error().message);
        // An identical republish of the active version changes nothing; skip warm-up.
        const bool same_version = bundle.value()->traffic().metadata().traffic_version ==
                                  snapshots->current()->traffic().metadata().traffic_version;
        if (!same_version) {
            auto warmed = warm(bundle.value());
            if (!warmed.ok()) {
                retainCurrentSnapshots();
                return R::failure(warmed.error().code, warmed.error().message);
            }
        }
        return bundle;
    }

    Result<RouteResponse> route(const RouteRequest& request, const SnapResult& from,
                                const SnapResult& to) const {
        auto valid = validateRequest(request);
        if (!valid.ok()) return failure<RouteResponse>(valid.error());
        // This shared ownership is the query's snapshot boundary. An update cannot
        // change either traffic factors or physical metrics used below.
        auto snapshot = snapshots->current();
        auto time_valid = snapshot->traffic().validateTime(request.departure_time_unix_seconds);
        if (!time_valid.ok()) return failure<RouteResponse>(time_valid.error());
        const auto* metrics = snapshot->profileMetrics(request.vehicle_profile_id);
        if (!metrics) return Result<RouteResponse>::failure(ErrorCode::UnsupportedProfile, "Unknown vehicle profile.");
        const auto key = requestKey(from.node_index, to.node_index, request, from, to);
        {
            std::lock_guard<std::mutex> lock(cache_mutex);
            for (auto it = routes.begin(); it != routes.end(); ++it) {
                if (it->snapshot == snapshot && it->key == key) {
                    routes.splice(routes.begin(), routes, it);
                    return Result<RouteResponse>::success(routes.front().response);
                }
            }
        }
        AlternativeRouteOptions route_options;
        route_options.verify_graph_identity = false; // bound to this immutable graph at Engine::create
        route_options.selected_time_preference = request.urgency_preference;
        route_options.neighboring_steps_each_side = 0; // Prefetch is opt-in in the lower-level API.
        route_options.max_pool_routes = 3;
        if (options.alternative_strategy == "adaptive") {
            route_options.preference_sampling = PreferenceSampling::Adaptive;
            route_options.adaptive_samples = options.adaptive_samples;
            route_options.max_jaccard_overlap = options.alternative_max_jaccard;
        }
        WeightBuilderOptions weight_options{options.reference_time_seconds,
                                             options.reference_co2e_grams, options.integer_scale};
        auto provider = [&](double preference) -> Result<ObjectivePath> {
            auto prepared = objective(snapshot, request.vehicle_profile_id, preference);
            if (!prepared.ok()) return failure<ObjectivePath>(prepared.error());
            auto path = prepared.value().cch->shortestPath(from.node_index, to.node_index);
            if (!path.ok()) return failure<ObjectivePath>(path.error());
            return Result<ObjectivePath>::success({std::move(path.value()),
                                                   prepared.value().scale, prepared.value().error_bound});
        };
        // The supplied callback uses immutable objective adapters. This topology
        // handle is only read by the generator's graph compatibility check.
        auto candidates = generateAlternativeRoutes(topology,
            graph->routing_graph, *metrics, from.node_index, to.node_index,
            weight_options, route_options, provider);
        if (!candidates.ok()) return failure<RouteResponse>(candidates.error());

        RouteResponse response;
        response.graph_version = graph->graph_version;
        response.traffic_version = snapshot->traffic().metadata().traffic_version;
        response.cost_model_version = snapshot->costModelVersion();
        response.objective_version = options.objective_version;
        response.selected_preference = request.urgency_preference;
        response.snapped_origin = from.location;
        response.snapped_destination = to.location;
        response.origin_snap_distance_meters = from.distance_meters;
        response.destination_snap_distance_meters = to.distance_meters;
        response.warnings.push_back("Energy and CO2e are uncalibrated model estimates.");
        response.warnings.push_back("Nearest-node routing does not model turn restrictions or road access permissions.");
        if (snapshot->traffic().missingFactorCount())
            response.warnings.push_back("Missing traffic factors explicitly use free-flow values.");
        const auto& fastest = candidates.value().front().totals;
        for (const auto& candidate : candidates.value()) {
            Route route;
            route.id = "route-" + std::to_string(response.routes.size() + 1);
            route.metrics = candidate.totals;
            route.matching_preferences = candidate.matching_preferences;
            for (const auto& score : candidate.objective_scores)
                route.objective_scores.push_back({score.time_preference, score.total_cost,
                    score.integer_scale, score.maximum_path_objective_error});
            for (double preference : route.matching_preferences) {
                if (preference == 1.0) route.roles.push_back("fastest");
                if (preference == request.urgency_preference) {
                    route.roles.push_back("selected");
                    response.recommended_route_id = route.id;
                }
                if (preference == 0.0) route.roles.push_back("lowest_emissions");
            }
            route.extra_time_seconds = route.metrics.duration_seconds - fastest.duration_seconds;
            route.co2e_saved_grams = fastest.co2e_grams - route.metrics.co2e_grams;
            const double permitted_ratio_delay = fastest.duration_seconds * request.max_extra_time_ratio;
            route.exceeds_detour_limit = route.extra_time_seconds > permitted_ratio_delay ||
                                          route.extra_time_seconds > request.max_extra_time_seconds;
            route.geometry.push_back(from.location);
            for (auto arc : candidate.path.arc_indices) {
                const auto segment_id = graph->routing_graph.segmentIds()[arc];
                route.road_segment_ids.push_back(segment_id);
                const auto& segment = *graph->network.findSegment(segment_id);
                auto append = [&](const Coordinate& point) {
                    if (!sameCoordinate(route.geometry.back(), point)) route.geometry.push_back(point);
                };
                if (segment.geometry.empty()) {
                    route.geometry_is_approximate = true;
                    append(graph->network.findNode(segment.to)->location);
                } else {
                    for (const auto& point : segment.geometry) append(point);
                    // Geometry validation permits small endpoint tolerance.
                    append(graph->network.findNode(segment.to)->location);
                }
            }
            response.routes.push_back(std::move(route));
        }
        // When a caller requests fewer cards, preserve its exact selected route.
        if (response.routes.size() > request.max_routes) {
            auto selected = std::find_if(response.routes.begin(), response.routes.end(),
                [&](const Route& route) { return route.id == response.recommended_route_id; });
            std::rotate(response.routes.begin(), selected, selected + 1);
            response.routes.resize(request.max_routes);
        }
        if (options.max_cached_routes) {
            std::lock_guard<std::mutex> lock(cache_mutex);
            routes.push_front({snapshot, key, response});
            while (routes.size() > options.max_cached_routes) routes.pop_back();
        }
        return Result<RouteResponse>::success(std::move(response));
    }
};

Engine::Engine(std::unique_ptr<Impl> impl) : impl_(std::move(impl)) {}
Engine::~Engine() = default;
Engine::Engine(Engine&&) noexcept = default;
Engine& Engine::operator=(Engine&&) noexcept = default;

Result<Engine> Engine::create(const EngineOptions& options) {
    try {
        auto valid = validateEngineOptions(options);
        if (!valid.ok()) return failure<Engine>(valid.error());
        const std::filesystem::path directory(options.graph_file);
        auto loaded = loadGraphSnapshot({directory / "metadata.txt", directory / "nodes.csv", directory / "edges.csv"});
        if (!loaded.ok()) return failure<Engine>(loaded.error());
        auto graph = std::make_shared<const LoadedGraphSnapshot>(std::move(loaded.value()));
        auto profiles = loadVehicleProfiles(options.vehicle_profiles_file);
        if (!profiles.ok()) return failure<Engine>(profiles.error());
        auto traffic = [&]() -> Result<TrafficSnapshot> {
            if (!options.traffic_file.empty()) {
                const std::filesystem::path path(options.traffic_file);
                return loadTrafficSnapshot({path / "metadata.txt", path / "factors.csv"},
                    graph->routing_graph, graph->graph_version, trafficPolicy(options));
            }
            return TrafficSnapshot::create(graph->routing_graph, graph->graph_version,
                {graph->graph_version, "explicit-free-flow", 0, std::numeric_limits<std::int64_t>::max()},
                {}, {MissingTrafficPolicy::FreeFlow, options.max_traffic_multiplier});
        }();
        if (!traffic.ok()) return failure<Engine>(traffic.error());
        auto manager = SnapshotManager::create(graph, std::move(profiles.value()),
            {options.fallback_speed_kph}, options.cost_model_version, std::move(traffic.value()));
        if (!manager.ok()) return failure<Engine>(manager.error());
        auto snapper = NodeSnapper::create(graph->network, graph->routing_graph);
        if (!snapper.ok()) return failure<Engine>(snapper.error());
        auto order = options.cch_topology_file.empty()
            ? computeCchNodeOrder(graph->network, graph->routing_graph)
            : loadCchOrder(options.cch_topology_file, *graph);
        if (!order.ok()) return failure<Engine>(order.error());
        auto cch = CchAdapter::create(graph->routing_graph, std::move(order.value()),
                                    std::vector<unsigned>(graph->routing_graph.arcCount(), 0));
        if (!cch.ok()) return failure<Engine>(cch.error());
        auto impl = std::make_unique<Impl>(options, std::move(graph), std::move(snapper.value()),
                                           std::move(manager.value()), std::move(cch.value()));
        auto warmed = impl->warm(impl->snapshots->current());
        if (!warmed.ok()) return failure<Engine>(warmed.error());
        return Result<Engine>::success(Engine(std::move(impl)));
    } catch (const std::bad_alloc&) {
        return Result<Engine>::failure(ErrorCode::ResourceExhausted, "Engine initialization exhausted memory.");
    } catch (const std::exception& e) {
        return Result<Engine>::failure(ErrorCode::InternalError, e.what());
    }
}

Result<RouteResponse> Engine::route(const RouteRequest& request) const {
    if (!impl_) return Result<RouteResponse>::failure(ErrorCode::Unavailable, "Engine is not initialized.");
    try {
        auto valid = validateRequest(request);
        if (!valid.ok()) return failure<RouteResponse>(valid.error());
        const bool self = sameCoordinate(request.origin, request.destination);
        auto from = impl_->snapper.snap(request.origin, impl_->options.max_snap_distance_meters,
                                       self ? SnapRole::Any : SnapRole::Source);
        if (!from.ok()) return failure<RouteResponse>(from.error());
        auto to = self ? from : impl_->snapper.snap(request.destination,
                               impl_->options.max_snap_distance_meters, SnapRole::Target);
        if (!to.ok()) return failure<RouteResponse>(to.error());
        return impl_->route(request, from.value(), to.value());
    } catch (const std::bad_alloc&) {
        return Result<RouteResponse>::failure(ErrorCode::ResourceExhausted, "Routing exhausted memory.");
    } catch (const std::exception& e) {
        return Result<RouteResponse>::failure(ErrorCode::InternalError, e.what());
    }
}

Result<RouteResponse> Engine::routeNodes(std::uint64_t source, std::uint64_t target,
                                         const RouteRequest& request) const {
    if (!impl_) return Result<RouteResponse>::failure(ErrorCode::Unavailable, "Engine is not initialized.");
    try {
        auto from = impl_->graph->routing_graph.findNodeIndex(source);
        auto to = impl_->graph->routing_graph.findNodeIndex(target);
        if (!from || !to) return Result<RouteResponse>::failure(ErrorCode::InvalidArgument, "Unknown external node ID.");
        return impl_->route(request,
            {*from, source, impl_->graph->network.findNode(source)->location, 0.0},
            {*to, target, impl_->graph->network.findNode(target)->location, 0.0});
    } catch (const std::bad_alloc&) {
        return Result<RouteResponse>::failure(ErrorCode::ResourceExhausted, "Routing exhausted memory.");
    } catch (const std::exception& e) {
        return Result<RouteResponse>::failure(ErrorCode::InternalError, e.what());
    }
}

Result<void> Engine::updateTraffic(const std::string& snapshot_directory) {
    if (!impl_) return Result<void>::failure(ErrorCode::Unavailable, "Engine is not initialized.");
    try {
        auto bundle = impl_->prepareWarmBundle(snapshot_directory);
        if (!bundle.ok()) return failure<void>(bundle.error());
        auto published = impl_->snapshots->publishPrepared(bundle.value());
        impl_->retainCurrentSnapshots();
        return published;
    } catch (const std::bad_alloc&) {
        return Result<void>::failure(ErrorCode::ResourceExhausted, "Traffic update exhausted memory.");
    } catch (const std::exception& e) {
        return Result<void>::failure(ErrorCode::InternalError, e.what());
    }
}

Result<void> Engine::prepareTraffic(const std::string& snapshot_directory) {
    if (!impl_) return Result<void>::failure(ErrorCode::Unavailable, "Engine is not initialized.");
    try {
        auto bundle = impl_->prepareWarmBundle(snapshot_directory);
        if (!bundle.ok()) return failure<void>(bundle.error());
        auto staged = impl_->snapshots->stagePrepared(bundle.value());
        impl_->retainCurrentSnapshots();
        return staged;
    } catch (const std::bad_alloc&) {
        return Result<void>::failure(ErrorCode::ResourceExhausted, "Traffic prepare exhausted memory.");
    } catch (const std::exception& e) {
        return Result<void>::failure(ErrorCode::InternalError, e.what());
    }
}

Result<void> Engine::activateTraffic(const std::string& traffic_version) {
    if (!impl_) return Result<void>::failure(ErrorCode::Unavailable, "Engine is not initialized.");
    try {
        auto activated = impl_->snapshots->activate(traffic_version);
        if (!activated.ok()) return failure<void>(activated.error());
        // Objectives warmed during prepare are keyed by the activated bundle and stay.
        impl_->retainCurrentSnapshots();
        return Result<void>::success();
    } catch (const std::bad_alloc&) {
        return Result<void>::failure(ErrorCode::ResourceExhausted, "Traffic activation exhausted memory.");
    } catch (const std::exception& e) {
        return Result<void>::failure(ErrorCode::InternalError, e.what());
    }
}

CacheStatistics Engine::cacheStatistics() const {
    if (!impl_) return {};
    std::lock_guard<std::mutex> lock(impl_->cache_mutex);
    return {impl_->objective_hits, impl_->objective_misses, impl_->warmed_objectives,
            impl_->objectives.size()};
}

EngineStatus Engine::status() const {
    if (!impl_) return {false, {}, {}, "Engine is not initialized.", {}};
    auto snapshot = impl_->snapshots->current();
    auto staged = impl_->snapshots->staged();
    return {true, impl_->graph->graph_version, snapshot->traffic().metadata().traffic_version,
            "Ready; traffic validity is checked against each request departure time.",
            staged ? staged->traffic().metadata().traffic_version : std::string{}};
}
} // namespace ecoroute
