// ecoroute_route: route spectrum over a graph snapshot + energy snapshot.
//   one-shot: ecoroute_route --graph G --energy E --from LAT,LON --to LAT,LON --profile ID [options]
//   serve:    ecoroute_route --serve [--graph G --energy E] [--config C]
//             JSON lines on stdin, one response line per command on stdout:
//             {"cmd":"health"} | {"cmd":"prepare","graph":..,"energy":..} | {"cmd":"activate","version":..}
//             {"cmd":"rollback"} | {"cmd":"route","from":[lat,lon],"to":[lat,lon],"profile":..,
//              "p":..,"max_routes":..,"max_time_increase":..,"cold_start":..} | {"cmd":"quit"}
//             an "id" field is echoed back. Logs go to stderr.
#include <cstdlib>
#include <iostream>
#include <string>

#include "common/columns.h"
#include "engine/engine.h"

using namespace ecoroute;

namespace {

const char* kUsage =
    "usage: ecoroute_route --graph DIR --energy DIR --from LAT,LON --to LAT,LON --profile ID\n"
    "                      [--p P] [--max-routes N] [--max-time-increase F] [--no-cold-start]\n"
    "                      [--config FILE] [--cache-dir DIR] [--threads N] [--edges] [--no-geometry]\n"
    "                      [--pretty] [--quiet]\n"
    "       ecoroute_route --serve [--graph DIR --energy DIR] [--config FILE] [--cache-dir DIR] [--quiet]\n";

json lat_lon_arg(const std::string& s) {
  auto c = s.find(',');
  if (c == std::string::npos) throw std::invalid_argument("expected LAT,LON, got " + s);
  return json::array({std::stod(s.substr(0, c)), std::stod(s.substr(c + 1))});
}

}  // namespace

int main(int argc, char** argv) {
  std::string graph, energy, from, to, profile, config, cache_dir;
  json route = {{"cmd", "route"}};
  bool serve = false, pretty = false, quiet = false;
  int threads = -1, edges = -1, geometry = -1;
  try {
    for (int i = 1; i < argc; ++i) {
      std::string a = argv[i];
      auto val = [&]() -> std::string {
        if (i + 1 >= argc) throw std::invalid_argument(a + " needs a value");
        return argv[++i];
      };
      if (a == "--graph") graph = val();
      else if (a == "--energy") energy = val();
      else if (a == "--from") route["from"] = lat_lon_arg(val());
      else if (a == "--to") route["to"] = lat_lon_arg(val());
      else if (a == "--profile") route["profile"] = val();
      else if (a == "--p") route["p"] = std::stod(val());
      else if (a == "--max-routes") route["max_routes"] = std::stoll(val());
      else if (a == "--max-time-increase") route["max_time_increase"] = std::stod(val());
      else if (a == "--no-cold-start") route["cold_start"] = false;
      else if (a == "--config") config = val();
      else if (a == "--cache-dir") cache_dir = val();
      else if (a == "--threads") threads = std::stoi(val());
      else if (a == "--edges") edges = 1;
      else if (a == "--no-geometry") geometry = 0;
      else if (a == "--serve") serve = true;
      else if (a == "--pretty") pretty = true;
      else if (a == "--quiet") quiet = true;
      else if (a == "--help" || a == "-h") {
        std::cout << kUsage;
        return 0;
      } else
        throw std::invalid_argument("unknown option " + a);
    }
    if (graph.empty() != energy.empty()) throw std::invalid_argument("--graph and --energy go together");
    if (!serve && (graph.empty() || !route.contains("from") || !route.contains("to") || !route.contains("profile")))
      throw std::invalid_argument("one-shot mode needs --graph, --energy, --from, --to and --profile");
  } catch (const std::exception& e) {
    std::cerr << "ecoroute_route: " << e.what() << "\n" << kUsage;
    return 2;
  }

  EngineConfig cfg;
  try {
    if (!config.empty()) cfg = EngineConfig::from_json(read_json_file(config));
  } catch (const std::exception& e) {
    std::cerr << "ecoroute_route: config: " << e.what() << "\n";
    return 2;
  }
  if (!cache_dir.empty()) cfg.cache_dir = cache_dir;
  if (threads >= 0) cfg.threads = unsigned(threads);
  if (edges >= 0) cfg.include_edges = edges == 1;
  if (geometry >= 0) cfg.include_geometry = geometry == 1;
  Log log = [quiet](const std::string& s) {
    if (!quiet) std::cerr << "[ecoroute] " << s << std::endl;
  };
  Engine engine(cfg, log);
  auto emit = [&](const json& r) {
    std::cout << (pretty ? r.dump(2) : r.dump(-1, ' ', false, json::error_handler_t::replace)) << std::endl;
  };

  if (!graph.empty()) {
    json p = engine.handle({{"cmd", "prepare"}, {"graph", graph}, {"energy", energy}});
    if (p["ok"]) p = engine.handle({{"cmd", "activate"}, {"version", p["result"]["version"]}});
    if (!p["ok"]) {
      if (serve) {
        log("initial dataset failed: " + p["error"]["message"].get<std::string>());
      } else {
        emit(p);
        return 1;
      }
    }
  }
  if (!serve) {
    json r = engine.handle(route);
    emit(r);
    return r["ok"] ? 0 : 1;
  }
  std::string line;
  while (std::getline(std::cin, line)) {
    if (line.find_first_not_of(" \t\r") == std::string::npos) continue;
    json cmd;
    try {
      cmd = json::parse(line);
    } catch (const json::exception& e) {
      emit({{"ok", false}, {"error", {{"kind", "bad_request"}, {"message", std::string("invalid JSON: ") + e.what()}}}});
      continue;
    }
    if (cmd.is_object() && cmd.value("cmd", "") == "quit") {
      json r = {{"ok", true}, {"result", "bye"}};
      if (cmd.contains("id")) r["id"] = cmd["id"];
      emit(r);
      break;
    }
    emit(engine.handle(cmd));
  }
  return 0;
}
