// CCH over the turn-expanded graph (RoutingKit). The nested-dissection order (inertial flow on edge
// midpoints) is cached per graph version in `cache_dir` (`cch_order_<graph version>.bin`);
// customizations use RoutingKit's OpenMP parallel customization.
#pragma once
#include <functional>
#include <memory>
#include <string>

#include <routingkit/customizable_contraction_hierarchy.h>

#include "objective/objective.h"
#include "search/query.h"

namespace ecoroute {

struct CustomizedLevel {
  LevelWeights weights;
  RoutingKit::CustomizableContractionHierarchyMetric metric;
  std::size_t bytes() const { return weights.bytes() + metric.forward.size() * 8; }
};

class CchIndex {
 public:
  using Log = std::function<void(const std::string&)>;
  CchIndex(const TurnGraph& tg, const std::string& graph_version, const std::string& cache_dir, unsigned threads,
           const Log& log);
  CchIndex(const CchIndex&) = delete;
  CchIndex& operator=(const CchIndex&) = delete;

  // takes ownership of the weights (the metric points into them) and customizes
  std::shared_ptr<CustomizedLevel> customize(LevelWeights w) const;
  PathResult query(RoutingKit::CustomizableContractionHierarchyQuery& q, const CustomizedLevel& level,
                   std::vector<Endpoint> sources, std::vector<Endpoint> targets) const;
  const RoutingKit::CustomizableContractionHierarchy& cch() const { return cch_; }
  bool order_from_cache() const { return order_from_cache_; }

  static std::vector<unsigned> load_order(const std::string& path, std::size_t n_nodes);
  static void save_order(const std::string& path, const std::vector<unsigned>& order);

 private:
  RoutingKit::CustomizableContractionHierarchy cch_;
  mutable RoutingKit::CustomizableContractionHierarchyParallelization par_;  // thread-safe per RoutingKit docs
  unsigned threads_;
  bool order_from_cache_ = false;
};

}  // namespace ecoroute
