#include "engine/config.h"

#include <algorithm>
#include <stdexcept>

namespace ecoroute {

EngineConfig EngineConfig::from_json(const json& j) {
  EngineConfig c;
  static const std::vector<std::string> known{
      "levels", "default_p", "max_routes", "jaccard_max", "eco", "snap_max_m", "metric_cache_mb",
      "precustomize_profiles", "cache_dir", "threads", "max_extra_customizations", "objective",
      "verify_checksums", "include_geometry", "include_edges", "max_prepared"};
  for (const auto& [k, v] : j.items()) {
    (void)v;
    if (std::find(known.begin(), known.end(), k) == known.end()) throw std::invalid_argument("unknown config key " + k);
  }
  c.levels = j.value("levels", c.levels);
  c.default_p = j.value("default_p", c.default_p);
  c.max_routes = j.value("max_routes", c.max_routes);
  c.jaccard_max = j.value("jaccard_max", c.jaccard_max);
  if (j.contains("eco")) {
    c.eco.z = j["eco"].value("z", c.eco.z);
    c.eco.min_saving_frac = j["eco"].value("min_saving_frac", c.eco.min_saving_frac);
    c.eco.min_saving_abs = j["eco"].value("min_saving_abs", c.eco.min_saving_abs);
  }
  c.snap_max_m = j.value("snap_max_m", c.snap_max_m);
  c.metric_cache_mb = j.value("metric_cache_mb", c.metric_cache_mb);
  c.precustomize_profiles = j.value("precustomize_profiles", c.precustomize_profiles);
  c.cache_dir = j.value("cache_dir", c.cache_dir);
  c.threads = j.value("threads", c.threads);
  c.max_extra_customizations = j.value("max_extra_customizations", c.max_extra_customizations);
  if (j.contains("objective")) {
    c.objective.scale = j["objective"].value("scale", c.objective.scale);
    c.objective.min_dz_m = j["objective"].value("min_dz_m", c.objective.min_dz_m);
  }
  c.verify_checksums = j.value("verify_checksums", c.verify_checksums);
  c.include_geometry = j.value("include_geometry", c.include_geometry);
  c.include_edges = j.value("include_edges", c.include_edges);
  c.max_prepared = j.value("max_prepared", c.max_prepared);
  for (double p : c.levels)
    if (!(p >= 0 && p <= 1)) throw std::invalid_argument("levels must be in [0, 1]");
  if (!(c.default_p >= 0 && c.default_p <= 1)) throw std::invalid_argument("default_p must be in [0, 1]");
  if (c.max_routes < 1) throw std::invalid_argument("max_routes must be >= 1");
  return c;
}

json EngineConfig::to_json() const {
  return {{"levels", levels}, {"default_p", default_p}, {"max_routes", max_routes}, {"jaccard_max", jaccard_max},
          {"eco", {{"z", eco.z}, {"min_saving_frac", eco.min_saving_frac}, {"min_saving_abs", eco.min_saving_abs}}},
          {"snap_max_m", snap_max_m}, {"metric_cache_mb", metric_cache_mb},
          {"precustomize_profiles", precustomize_profiles}, {"cache_dir", cache_dir}, {"threads", threads},
          {"max_extra_customizations", max_extra_customizations},
          {"objective", {{"scale", objective.scale}, {"min_dz_m", objective.min_dz_m}}},
          {"verify_checksums", verify_checksums}, {"include_geometry", include_geometry},
          {"include_edges", include_edges}, {"max_prepared", max_prepared}};
}

}  // namespace ecoroute
