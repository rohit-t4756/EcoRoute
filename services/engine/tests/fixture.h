// Test helpers: write small graph + energy snapshot directories in the real on-disk formats
// (ecoroute.graph/1, ecoroute.energy/1) so tests exercise the same loaders as production.
#pragma once
#include <unistd.h>

#include <algorithm>
#include <atomic>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <map>
#include <random>
#include <string>
#include <tuple>
#include <vector>

#include "common/json.h"
#include "common/sha256.h"
#include "graph/graph.h"

namespace fx {

namespace fs = std::filesystem;
using ecoroute::json;

struct TempDir {
  fs::path path;
  TempDir() {
    static std::atomic<int> n{0};
    path = fs::temp_directory_path() / ("ecoroute_test_" + std::to_string(::getpid()) + "_" + std::to_string(n++));
    fs::remove_all(path);
    fs::create_directories(path);
  }
  ~TempDir() {
    std::error_code ec;
    fs::remove_all(path, ec);
  }
  std::string sub(const std::string& s) const { return (path / s).string(); }
};

template <class T>
json write_array(const fs::path& dir, const std::string& name, const std::vector<T>& v, std::vector<std::size_t> shape,
                 const char* dtype) {
  std::ofstream out(dir / (name + ".bin"), std::ios::binary);
  out.write(reinterpret_cast<const char*>(v.data()), std::streamsize(v.size() * sizeof(T)));
  return {{"file", name + ".bin"}, {"dtype", dtype}, {"shape", shape},
          {"sha256", ecoroute::sha256_hex(v.data(), v.size() * sizeof(T))}};
}

constexpr double kMPerDegLat = 111320.0;

struct GridSpec {
  int rows = 5, cols = 5;
  double spacing_m = 150, lat0 = -33.9, lon0 = 151.2;  // any place works; the engine is location-free
  unsigned seed = 1;
  double elev_amp = 25;
  bool uturns = false;
  std::vector<std::tuple<int, int, int>> banned;  // (from node, via node, to node)
  std::vector<std::pair<int, int>> one_way;       // (u, v): only u -> v exists
};

struct GridInfo {
  std::string version;
  int rows = 0, cols = 0;
  std::vector<double> lat, lon;
  std::map<std::pair<int, int>, int> edge;  // (u, v) -> edge id
  int node(int r, int c) const { return r * cols + c; }
};

inline GridInfo write_grid(const std::string& dir, const GridSpec& s) {
  fs::create_directories(dir);
  GridInfo gi;
  gi.rows = s.rows;
  gi.cols = s.cols;
  std::mt19937 rng(s.seed);
  std::uniform_real_distribution<double> U(0, 1);
  const int n = s.rows * s.cols;
  const double dlat = s.spacing_m / kMPerDegLat, dlon = s.spacing_m / (kMPerDegLat * std::cos(s.lat0 * M_PI / 180));
  std::vector<float> elev(n);
  for (int r = 0; r < s.rows; ++r)
    for (int c = 0; c < s.cols; ++c) {
      gi.lat.push_back(s.lat0 + r * dlat);
      gi.lon.push_back(s.lon0 + c * dlon);
      elev[gi.node(r, c)] = float(s.elev_amp * U(rng));
    }
  std::vector<std::int32_t> ef, et, rev;
  std::vector<float> len;
  std::vector<std::int64_t> goff{0};
  std::vector<double> glat, glon;
  auto oneway = [&](int u, int v) {
    for (auto& [a, b] : s.one_way)
      if ((a == u && b == v) || (a == v && b == u)) return true;
    return false;
  };
  auto forbidden = [&](int u, int v) {
    for (auto& [a, b] : s.one_way)
      if (a == v && b == u) return true;
    return false;
  };
  auto add_edge = [&](int u, int v) {
    gi.edge[{u, v}] = int(ef.size());
    ef.push_back(u);
    et.push_back(v);
    rev.push_back(-1);
    len.push_back(float(s.spacing_m));
    for (double t : {0.0, 0.5, 1.0}) {
      glat.push_back(gi.lat[u] + t * (gi.lat[v] - gi.lat[u]));
      glon.push_back(gi.lon[u] + t * (gi.lon[v] - gi.lon[u]));
    }
    goff.push_back(std::int64_t(glat.size()));
  };
  for (int r = 0; r < s.rows; ++r)
    for (int c = 0; c < s.cols; ++c) {
      int u = gi.node(r, c);
      std::vector<int> nb;
      if (c + 1 < s.cols) nb.push_back(gi.node(r, c + 1));
      if (r + 1 < s.rows) nb.push_back(gi.node(r + 1, c));
      for (int v : nb) {
        if (!forbidden(u, v)) add_edge(u, v);
        if (!forbidden(v, u)) add_edge(v, u);
        if (!oneway(u, v)) {
          int a = gi.edge.at({u, v}), b = gi.edge.at({v, u});
          rev[a] = b;
          rev[b] = a;
        }
      }
    }
  // turns: every (in, out) pair meeting at a node; class from the heading change
  const std::vector<std::string> names{"straight", "left", "right", "u_turn"};
  std::vector<std::int32_t> tin, tout;
  std::vector<std::uint8_t> allowed, cls;
  auto heading = [&](int e) {
    return std::atan2((gi.lat[et[e]] - gi.lat[ef[e]]) / dlat, (gi.lon[et[e]] - gi.lon[ef[e]]) / dlon);
  };
  for (std::size_t a = 0; a < ef.size(); ++a)
    for (std::size_t b = 0; b < ef.size(); ++b) {
      if (et[a] != ef[b]) continue;
      double d = heading(int(b)) - heading(int(a));
      while (d > M_PI) d -= 2 * M_PI;
      while (d < -M_PI) d += 2 * M_PI;
      std::uint8_t k = std::fabs(d) < 0.3 ? 0 : (std::fabs(d) > 2.8 ? 3 : (d > 0 ? 1 : 2));
      bool ok = k != 3 || s.uturns;
      for (auto& [x, y, z] : s.banned)
        if (ef[a] == x && et[a] == y && et[b] == z) ok = false;
      tin.push_back(std::int32_t(a));
      tout.push_back(std::int32_t(b));
      allowed.push_back(ok ? 1 : 0);
      cls.push_back(k);
    }
  const std::size_t ne = ef.size(), nt = tin.size();
  json arrays;
  fs::path d(dir);
  arrays["node_lat"] = write_array(d, "node_lat", gi.lat, {std::size_t(n)}, "<f8");
  arrays["node_lon"] = write_array(d, "node_lon", gi.lon, {std::size_t(n)}, "<f8");
  arrays["node_elevation_m"] = write_array(d, "node_elevation_m", elev, {std::size_t(n)}, "<f4");
  arrays["edge_from"] = write_array(d, "edge_from", ef, {ne}, "<i4");
  arrays["edge_to"] = write_array(d, "edge_to", et, {ne}, "<i4");
  arrays["edge_reverse"] = write_array(d, "edge_reverse", rev, {ne}, "<i4");
  arrays["edge_length_m"] = write_array(d, "edge_length_m", len, {ne}, "<f4");
  arrays["edge_geom_offset"] = write_array(d, "edge_geom_offset", goff, {ne + 1}, "<i8");
  arrays["geom_lat"] = write_array(d, "geom_lat", glat, {glat.size()}, "<f8");
  arrays["geom_lon"] = write_array(d, "geom_lon", glon, {glon.size()}, "<f8");
  arrays["turn_in_edge"] = write_array(d, "turn_in_edge", tin, {nt}, "<i4");
  arrays["turn_out_edge"] = write_array(d, "turn_out_edge", tout, {nt}, "<i4");
  arrays["turn_allowed"] = write_array(d, "turn_allowed", allowed, {nt}, "|u1");
  arrays["turn_class"] = write_array(d, "turn_class", cls, {nt}, "|u1");
  gi.version = "grid-" + std::to_string(s.seed) + "-" + std::to_string(s.rows) + "x" + std::to_string(s.cols) + "-" +
               std::to_string(nt) + "-" + std::to_string(std::count(allowed.begin(), allowed.end(), 1));
  json meta = {{"schema", "ecoroute.graph/1"}, {"graph_version", gi.version}, {"arrays", arrays},
               {"enums", {{"turn_class", names}}}};
  std::ofstream(d / "metadata.json") << meta.dump(1);
  return gi;
}

struct EnergySpec {
  std::string version = "energy-a";
  unsigned seed = 7;
  double temp_c = -5;
  std::string valid_from = "2026-01-01T00:00:00Z", valid_until = "2100-01-01T00:00:00Z";
  bool weather_fallback = false;
  double straight_turn_energy_mj = 0.0;  // < 0 makes arcs the potential cannot fix (clamping)
  bool turn_braking = true;  // combustion: a turn's delta is in-edge braking, up to -60 % of the in-edge energy
                             // (as in real snapshots), which can exceed a short / downhill head edge
  double speed_lo = 8, speed_hi = 25;    // m/s
  // bev: half the eastbound edges regenerate (deceleration) regardless of slope: negative arcs no
  // single elevation factor fixes; no negative cycle (every cycle has as many westbound edges)
  bool bev_decel_east = false;
};

// profiles: car_petrol (fuel, CO2, cold start), car_bev (grid, CO2, negative energy downhill),
// van_lpg (fuel without a CO2 factor -> impact in MJ)
inline void write_energy(const std::string& dir, const ecoroute::Graph& g, const EnergySpec& s) {
  fs::create_directories(dir);
  std::mt19937 rng(s.seed);
  std::uniform_real_distribution<double> U(0, 1);
  const std::size_t ne = g.n_edges, nt = g.n_turns, nc = 3;
  std::vector<float> tm(ne), t10(ne), t90(ne), stops(ne), temp(ne, float(s.temp_c)), ttd(nt);
  std::vector<float> em(nc * ne), e10(nc * ne), e90(nc * ne), ted(nc * nt);
  const double per_km[nc] = {2.4, 0.55, 2.8}, per_m_up[nc] = {0.045, 0.011, 0.05};
  for (std::size_t e = 0; e < ne; ++e) {
    const double L = g.edge_length_m[e], v = s.speed_lo + (s.speed_hi - s.speed_lo) * U(rng);
    tm[e] = float(L / v);
    t10[e] = float(0.8 * L / v);
    t90[e] = float(1.35 * L / v);
    stops[e] = float(0.3 * U(rng));
    const double dz = double(g.node_elev[g.edge_to[e]]) - g.node_elev[g.edge_from[e]];
    for (std::size_t c = 0; c < nc; ++c) {
      double mean = per_km[c] * L / 1000 * (0.8 + 0.4 * U(rng)) + per_m_up[c] * dz;
      const bool east = g.node_lon[g.edge_to[e]] > g.node_lon[g.edge_from[e]] + 1e-9;
      if (c == 1 && s.bev_decel_east && east && U(rng) < 0.5) mean -= 1.5 * per_km[c] * L / 1000 * 0.8;
      if (c != 1) mean = std::max(mean, 0.05 * per_km[c] * L / 1000);  // combustion: no negative fuel
      em[c * ne + e] = float(mean);
      e10[c * ne + e] = float(mean - 0.1 * std::fabs(mean) - 0.02);
      e90[c * ne + e] = float(mean + 0.15 * std::fabs(mean) + 0.02);
    }
  }
  for (std::size_t t = 0; t < nt; ++t) {
    const int k = g.turn_class[t];
    ttd[t] = float((k == 0 ? 0.0 : k == 2 ? 2.0 : k == 1 ? 5.0 : 12.0) + U(rng));
    for (std::size_t c = 0; c < nc; ++c) {
      const double e_in = em[c * ne + std::size_t(g.turn_in[t])];
      if (k == 0)
        ted[c * nt + t] = float(s.straight_turn_energy_mj);
      else if (s.turn_braking && c != 1)
        ted[c * nt + t] = float(-0.6 * U(rng) * e_in);
      else
        ted[c * nt + t] = float(0.02 + 0.05 * U(rng));
    }
  }
  json arrays;
  fs::path d(dir);
  arrays["edge_time_s_mean"] = write_array(d, "edge_time_s_mean", tm, {ne}, "<f4");
  arrays["edge_time_s_p10"] = write_array(d, "edge_time_s_p10", t10, {ne}, "<f4");
  arrays["edge_time_s_p90"] = write_array(d, "edge_time_s_p90", t90, {ne}, "<f4");
  arrays["edge_stops_mean"] = write_array(d, "edge_stops_mean", stops, {ne}, "<f4");
  arrays["edge_temp_c"] = write_array(d, "edge_temp_c", temp, {ne}, "<f4");
  arrays["turn_time_delta_s"] = write_array(d, "turn_time_delta_s", ttd, {nt}, "<f4");
  arrays["edge_energy_mj_mean"] = write_array(d, "edge_energy_mj_mean", em, {nc, ne}, "<f4");
  arrays["edge_energy_mj_p10"] = write_array(d, "edge_energy_mj_p10", e10, {nc, ne}, "<f4");
  arrays["edge_energy_mj_p90"] = write_array(d, "edge_energy_mj_p90", e90, {nc, ne}, "<f4");
  arrays["turn_energy_delta_mj"] = write_array(d, "turn_energy_delta_mj", ted, {nc, nt}, "<f4");
  json channels = json::array(
      {{{"row", 0}, {"profile", "car_petrol"}, {"carrier", "fuel"}, {"fuel", "petrol"}, {"boundary", "tank"},
        {"co2_g_per_mj", 73.8}, {"sale_unit", "L"}, {"lhv_mj_per_sale_unit", 31.6}},
       {{"row", 1}, {"profile", "car_bev"}, {"carrier", "grid"}, {"boundary", "plug"}, {"co2_g_per_mj", 110.0},
        {"kwh_per_mj", 1.0 / 3.6}},
       {{"row", 2}, {"profile", "van_lpg"}, {"carrier", "fuel"}, {"fuel", "lpg"}, {"boundary", "tank"},
        {"co2_g_per_mj", nullptr}, {"co2_note", "no sourced factor"}, {"sale_unit", "L"},
        {"lhv_mj_per_sale_unit", 24.0}}});
  json profiles = {
      {"car_petrol", {{"validation_status", "validated on test data"}, {"sigma_sys", 0.08}, {"channels", {0}},
                      {"co2_available", true}, {"kind", "combustion"}}},
      {"car_bev", {{"validation_status", "physics-only, unvalidated"}, {"sigma_sys", 0.15}, {"channels", {1}},
                   {"co2_available", true}, {"kind", "battery"}}},
      {"van_lpg", {{"validation_status", "physics-only, unvalidated"}, {"sigma_sys", 0.2}, {"channels", {2}},
                   {"co2_available", false}, {"kind", "combustion"}}}};
  json m = {{"schema", "ecoroute.energy/1"},
            {"energy_version", s.version},
            {"graph", {{"graph_version", g.version}, {"edge_order_sha256", g.edge_order_sha256},
                       {"turn_order_sha256", g.turn_order_sha256}}},
            {"valid_from_utc", s.valid_from},
            {"valid_until_utc", s.valid_until},
            {"weather", {{"fallback", s.weather_fallback}, {"source", "test"}}},
            {"validation", {{"matches", true}}},
            {"time", {{"sigma_sys_spatial", 0.1}}},
            {"arrays", arrays},
            {"channels", channels},
            {"profiles", profiles},
            {"cold_start", {{"temps_c", {-30, -10, 0, 10, 20, 40}},
                            {"profiles", {{"car_petrol", {{"fuel_mj", {8.0, 5.0, 3.5, 2.0, 1.0, 0.5}},
                                                          {"source", "test"}}}}}}}};
  std::ofstream(d / "manifest.json") << m.dump(1);
}

// a graph + energy pair in a temp dir
struct World {
  TempDir tmp;
  GridInfo grid;
  std::shared_ptr<const ecoroute::Graph> graph;
  std::string graph_dir, energy_dir;
  explicit World(const GridSpec& gs = {}, const EnergySpec& es = {}) {
    graph_dir = tmp.sub("graph");
    energy_dir = tmp.sub(es.version);
    grid = write_grid(graph_dir, gs);
    graph = ecoroute::Graph::load(graph_dir);
    write_energy(energy_dir, *graph, es);
  }
  std::string add_energy(const EnergySpec& es) {
    auto d = tmp.sub(es.version);
    write_energy(d, *graph, es);
    return d;
  }
};

}  // namespace fx
