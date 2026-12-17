// A routable dataset = a graph bundle (graph, turn graph, CCH index, snap index; shared by every
// energy snapshot of the same graph version) + one energy snapshot + caches of profile metrics and
// customized p levels (LRU within a byte budget).
#pragma once
#include <functional>
#include <list>
#include <map>
#include <memory>
#include <string>
#include <unordered_map>

#include "engine/config.h"
#include "route/snap.h"
#include "search/cch_index.h"
#include "snapshot/energy.h"

namespace ecoroute {

using Log = std::function<void(const std::string&)>;

struct GraphBundle {
  std::shared_ptr<const Graph> graph;
  TurnGraph tg;
  std::unique_ptr<CchIndex> cch;
  std::unique_ptr<SnapIndex> snap;
  RoutingKit::CustomizableContractionHierarchyQuery query;  // single-threaded use
  bool query_ready = false;

  static std::shared_ptr<GraphBundle> load(const std::string& dir, const EngineConfig& cfg, const Log& log);
  RoutingKit::CustomizableContractionHierarchyQuery& query_for(const CustomizedLevel& lvl);
};

template <class V>
class Lru {
 public:
  explicit Lru(std::size_t budget) : budget_(budget) {}
  std::shared_ptr<V> get(const std::string& k) {
    auto it = map_.find(k);
    if (it == map_.end()) return nullptr;
    order_.splice(order_.begin(), order_, it->second.pos);
    return it->second.value;
  }
  void put(const std::string& k, std::shared_ptr<V> v, std::size_t bytes) {
    order_.push_front(k);
    map_[k] = {v, bytes, order_.begin()};
    used_ += bytes;
    while (used_ > budget_ && order_.size() > 1) {
      auto& e = map_[order_.back()];
      used_ -= e.bytes;
      map_.erase(order_.back());
      order_.pop_back();
      ++evictions_;
    }
  }
  std::size_t size() const { return map_.size(); }
  std::size_t used() const { return used_; }
  std::size_t evictions() const { return evictions_; }

 private:
  struct Entry {
    std::shared_ptr<V> value;
    std::size_t bytes;
    std::list<std::string>::iterator pos;
  };
  std::size_t budget_, used_ = 0, evictions_ = 0;
  std::list<std::string> order_;
  std::unordered_map<std::string, Entry> map_;
};

class Dataset {
 public:
  Dataset(std::shared_ptr<GraphBundle> bundle, std::shared_ptr<const EnergySnapshot> energy, const EngineConfig& cfg,
          Log log);
  const std::string& version() const { return energy_->version; }
  const EnergySnapshot& energy() const { return *energy_; }
  GraphBundle& bundle() { return *bundle_; }
  const Graph& graph() const { return *bundle_->graph; }
  std::shared_ptr<const ProfileMetric> metric(const std::string& profile);
  std::shared_ptr<CustomizedLevel> level(const std::string& profile, double p);
  std::vector<std::string> precustomize(const std::vector<std::string>& profiles);
  json cache_stats() const;

 private:
  std::shared_ptr<GraphBundle> bundle_;
  std::shared_ptr<const EnergySnapshot> energy_;
  EngineConfig cfg_;
  Log log_;
  Lru<const ProfileMetric> metrics_;
  Lru<CustomizedLevel> levels_;
  std::size_t customizations_ = 0;
};

std::string p_key(double p);

}  // namespace ecoroute
