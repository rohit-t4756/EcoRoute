// The engine: datasets (graph + energy snapshot) are prepared off to the side, then activated
// atomically; the previous active dataset is kept for rollback. A failed prepare never touches the
// active dataset. Single-threaded: one caller at a time (the --serve loop).
#pragma once
#include <map>
#include <optional>
#include <stdexcept>
#include <string>
#include <utility>

#include "engine/dataset.h"

namespace ecoroute {

// a client error (bad request, unknown version, no route); everything else is a server-side failure
// `code` is a stable, machine-readable reason (docs/data_contracts.md); messages may change.
struct RequestError : std::invalid_argument {
  explicit RequestError(const std::string& message, std::string code = "invalid_request")
      : std::invalid_argument(message), code(std::move(code)) {}
  std::string code;
};

json error_json(const char* kind, const std::string& code, const std::string& message);

struct RouteRequest {
  double from_lat = 0, from_lon = 0, to_lat = 0, to_lon = 0;
  std::string profile;
  std::optional<double> p;                  // selected trade-off; default EngineConfig::default_p
  std::optional<std::size_t> max_routes;
  std::optional<double> max_time_increase;  // constraint mode: at most this fraction slower than the fastest
  bool cold_start = true;
  std::optional<std::string> now_utc;       // ISO-8601 Z; default: the clock (only for the validity check)
  static RouteRequest from_json(const json& j);
};

class Engine {
 public:
  Engine(EngineConfig cfg, Log log);
  json prepare(const std::string& graph_dir, const std::string& energy_dir);
  json activate(const std::string& version);
  json rollback();
  json health() const;
  json route(const RouteRequest& req);
  // one --serve command -> one response object {"ok": true, "result": ...} | {"ok": false, "error": ...}; never throws
  json handle(const json& cmd);
  const EngineConfig& config() const { return cfg_; }

 private:
  std::shared_ptr<GraphBundle> bundle_for(const std::string& graph_dir, const std::string& graph_version);
  EngineConfig cfg_;
  Log log_;
  std::shared_ptr<Dataset> active_, previous_;
  std::vector<std::shared_ptr<Dataset>> prepared_;
  std::map<std::string, std::weak_ptr<GraphBundle>> bundles_;  // by graph version
};

std::string utc_now_iso();

}  // namespace ecoroute
