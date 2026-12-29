// Engine configuration (JSON file, all keys optional; defaults below).
#pragma once
#include <string>
#include <vector>

#include "common/json.h"
#include "objective/objective.h"
#include "route/uncertainty.h"

namespace ecoroute {

struct EngineConfig {
  std::vector<double> levels{1.0, 0.9, 0.75, 0.5, 0.25, 0.1, 0.0};  // pre-customized p levels per profile
  double default_p = 0.5;
  std::size_t max_routes = 5;
  double jaccard_max = 0.8;
  EcoRule eco;
  double snap_max_m = 250.0;
  std::size_t metric_cache_mb = 2048;          // customized levels + profile metrics, per dataset
  std::vector<std::string> precustomize_profiles;  // ["*"] = every profile of the snapshot
  std::string cache_dir;                       // CCH order cache; empty = no cache
  unsigned threads = 0;                        // customization threads; 0 = all
  int max_extra_customizations = 3;            // constraint-mode bisection steps
  ObjectiveConfig objective;
  bool verify_checksums = true;
  bool include_geometry = true;
  bool include_edges = false;
  std::size_t max_prepared = 2;                // staged datasets kept besides active and previous

  static EngineConfig from_json(const json& j);
  json to_json() const;
};

}  // namespace ecoroute
