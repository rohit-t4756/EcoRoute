#pragma once

/*
 * File: snapshot_manager.hpp
 * Purpose: Prepares and safely publishes immutable traffic/profile metrics.
 * Status: IMPLEMENTED
 * Remaining: External publisher integration and large-network memory measurement.
 */

#include "cost/cost_model.hpp"
#include "cost/traffic_snapshot.hpp"
#include "graph/graph_loader.hpp"

#include <memory>
#include <mutex>
#include <string>
#include <unordered_map>
#include <vector>

namespace ecoroute {

class MetricSnapshot {
public:
    const TrafficSnapshot& traffic() const;
    const std::string& costModelVersion() const;
    const std::vector<RouteMetrics>* profileMetrics(const std::string& id) const;
    std::vector<std::string> profileIds() const;  // sorted

private:
    friend class SnapshotManager;
    MetricSnapshot(TrafficSnapshot traffic, std::string cost_model_version);
    TrafficSnapshot traffic_;
    std::string cost_model_version_;
    std::unordered_map<std::string, std::vector<RouteMetrics>> metrics_;
};

class SnapshotManager {
public:
    static Result<std::unique_ptr<SnapshotManager>> create(
        std::shared_ptr<const LoadedGraphSnapshot> graph,
        std::vector<VehicleProfile> profiles,
        CostModelOptions cost_options,
        std::string cost_model_version,
        TrafficSnapshot initial_traffic
    );

    // Readers retain a complete immutable bundle while updates prepare a new one.
    std::shared_ptr<const MetricSnapshot> current() const;

    // Preparation happens before publication. Any failure retains the old bundle.
    // Reusing the current version with different data and older validity windows
    // is rejected, including when publishers complete out of order.
    Result<void> publish(TrafficSnapshot traffic);

    // Two-phase publication (prepare/activate). stage() prepares a complete
    // bundle into a single staged slot without touching the active one; a
    // failure leaves both the active and any previously staged bundle intact.
    // activate() publishes the staged bundle only if its version matches, after
    // re-checking it against whatever is active at that moment.
    Result<std::shared_ptr<const MetricSnapshot>> stage(TrafficSnapshot traffic);
    Result<std::shared_ptr<const MetricSnapshot>> activate(const std::string& traffic_version);
    std::shared_ptr<const MetricSnapshot> staged() const;

    // The same operations split so callers can work on a prepared bundle
    // (e.g. warm caches) before it becomes visible. checkAgainstActive is a
    // cheap early check; publishPrepared/stagePrepared re-check under the lock.
    Result<std::shared_ptr<const MetricSnapshot>> prepareBundle(TrafficSnapshot traffic) const;
    Result<void> checkAgainstActive(const MetricSnapshot& next) const;
    Result<void> publishPrepared(std::shared_ptr<const MetricSnapshot> next);
    Result<void> stagePrepared(std::shared_ptr<const MetricSnapshot> next);

private:
    SnapshotManager(std::shared_ptr<const LoadedGraphSnapshot> graph,
                    std::vector<VehicleProfile> profiles,
                    CostModelOptions cost_options, std::string cost_model_version);
    Result<std::shared_ptr<const MetricSnapshot>> prepare(TrafficSnapshot traffic) const;
    // Publication rules shared by publish/stage/activate. Sets unchanged when
    // next is byte-for-byte the active bundle's data.
    static Result<void> checkSuccessor(const MetricSnapshot& next, const MetricSnapshot& previous,
                                       bool& unchanged);

    std::shared_ptr<const LoadedGraphSnapshot> graph_;
    std::vector<VehicleProfile> profiles_;
    CostModelOptions cost_options_;
    std::string cost_model_version_;
    std::shared_ptr<const MetricSnapshot> active_;
    std::shared_ptr<const MetricSnapshot> staged_;  // guarded by publication_mutex_
    mutable std::mutex publication_mutex_;
};

} // namespace ecoroute
