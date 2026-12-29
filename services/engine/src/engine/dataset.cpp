#include "engine/dataset.h"

#include <chrono>
#include <cstdio>

namespace ecoroute {

std::string p_key(double p) {
  char b[32];
  std::snprintf(b, sizeof b, "%.6g", p);
  return b;
}

std::shared_ptr<GraphBundle> GraphBundle::load(const std::string& dir, const EngineConfig& cfg, const Log& log) {
  auto b = std::make_shared<GraphBundle>();
  auto t0 = std::chrono::steady_clock::now();
  b->graph = Graph::load(dir, cfg.verify_checksums);
  b->tg = TurnGraph::build(*b->graph);
  b->cch = std::make_unique<CchIndex>(b->tg, b->graph->version, cfg.cache_dir, cfg.threads, log);
  b->snap = std::make_unique<SnapIndex>(*b->graph);
  auto ms = std::chrono::duration_cast<std::chrono::milliseconds>(std::chrono::steady_clock::now() - t0).count();
  log("graph " + b->graph->version + ": " + std::to_string(b->graph->n_edges) + " edges, " +
      std::to_string(b->tg.n_arcs()) + " allowed turns, loaded in " + std::to_string(ms) + " ms");
  return b;
}

RoutingKit::CustomizableContractionHierarchyQuery& GraphBundle::query_for(const CustomizedLevel& lvl) {
  if (!query_ready) {
    query = RoutingKit::CustomizableContractionHierarchyQuery(lvl.metric);
    query_ready = true;
  }
  return query;
}

Dataset::Dataset(std::shared_ptr<GraphBundle> bundle, std::shared_ptr<const EnergySnapshot> energy,
                 const EngineConfig& cfg, Log log)
    : bundle_(std::move(bundle)),
      energy_(std::move(energy)),
      cfg_(cfg),
      log_(std::move(log)),
      metrics_(cfg.metric_cache_mb * (std::size_t(1) << 20) / 4),
      levels_(cfg.metric_cache_mb * (std::size_t(1) << 20) * 3 / 4) {
  energy_->check_against(*bundle_->graph);
}

std::shared_ptr<const ProfileMetric> Dataset::metric(const std::string& profile) {
  if (auto m = metrics_.get(profile)) return m;
  auto m = ProfileMetric::build(*bundle_->graph, bundle_->tg, *energy_, energy_->profile(profile));
  log_("profile " + profile + ": impact " + m->impact_kind + ", T_ref " + std::to_string(m->t_ref_per_km) +
       " s/km, C_ref " + std::to_string(m->impact_ref_per_km) + " /km");
  metrics_.put(profile, m, m->bytes());
  return m;
}

std::shared_ptr<CustomizedLevel> Dataset::level(const std::string& profile, double p) {
  const std::string key = profile + "|" + p_key(p);
  if (auto l = levels_.get(key)) return l;
  auto m = metric(profile);
  auto lvl = bundle_->cch->customize(make_level_weights(bundle_->tg, *m, p, cfg_.objective));
  ++customizations_;
  if (lvl->weights.clamped)
    log_("profile " + profile + " p=" + p_key(p) + ": " + std::to_string(lvl->weights.clamped) + " negative arcs clamped to 0" +
         (lvl->weights.negative_cycle ? " (the objective has a negative cycle)" : ""));
  levels_.put(key, lvl, lvl->bytes());
  return lvl;
}

std::vector<std::string> Dataset::precustomize(const std::vector<std::string>& profiles) {
  std::vector<std::string> done;
  std::vector<std::string> ids;
  if (profiles.size() == 1 && profiles[0] == "*")
    for (const auto& [id, _] : energy_->profiles) ids.push_back(id);
  else
    ids = profiles;
  for (const auto& id : ids) {
    if (!energy_->profiles.count(id)) {
      log_("precustomize: profile " + id + " not in this energy snapshot, skipped");
      continue;
    }
    for (double p : cfg_.levels) level(id, p);
    done.push_back(id);
  }
  return done;
}

json Dataset::cache_stats() const {
  return {{"levels", levels_.size()}, {"level_bytes", levels_.used()}, {"level_evictions", levels_.evictions()},
          {"metrics", metrics_.size()}, {"metric_bytes", metrics_.used()}, {"customizations", customizations_}};
}

}  // namespace ecoroute
