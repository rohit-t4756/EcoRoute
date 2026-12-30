// Engine: route optimality vs a brute-force search, turn restrictions, same-edge targets, constraint
// mode, cold start, prepare/activate/rollback and the --serve CLI.
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <random>
#include <sstream>

#include "doctest/doctest.h"
#include "engine/engine.h"
#include "fixture.h"
#include "metric/metric.h"
#include "objective/objective.h"
#include "route/snap.h"

using namespace ecoroute;

namespace {

const Log quiet = [](const std::string&) {};

json ok(const json& r) {
  INFO(r.dump());
  REQUIRE(r.at("ok").get<bool>());
  return r.at("result");
}

json route_cmd(double flat, double flon, double tlat, double tlon, const std::string& profile, json extra = json::object()) {
  json c = {{"cmd", "route"}, {"from", {flat, flon}}, {"to", {tlat, tlon}}, {"profile", profile}};
  for (auto& [k, v] : extra.items()) c[k] = v;
  return c;
}

Engine ready_engine(const fx::World& w, EngineConfig cfg = {}) {
  Engine e(cfg, quiet);
  auto v = ok(e.handle({{"cmd", "prepare"}, {"graph", w.graph_dir}, {"energy", w.energy_dir}}))["version"];
  ok(e.handle({{"cmd", "activate"}, {"version", v}}));
  return e;
}

// exact optimum of p*time/T + (1-p)*impact/C between two snapped points (doubles, Bellman-Ford)
double brute_force(const Graph& g, const TurnGraph& tg, const ProfileMetric& m, const SnapIndex& idx, Snap from,
                   Snap to, double p) {
  std::vector<Snap> fc{from}, tc{to};
  if (auto t = idx.twin(from)) fc.push_back(*t);
  if (auto t = idx.twin(to)) tc.push_back(*t);
  const double inf = std::numeric_limits<double>::infinity();
  std::vector<double> d(g.n_edges, inf);
  auto o = [&](std::size_t e) { return objective_node(m, e, p); };
  for (const Snap& s : fc) {
    bool behind = false;
    for (const Snap& t : tc) behind = behind || (t.edge == s.edge && t.frac < s.frac);
    if (!behind) {
      d[s.edge] = std::min(d[s.edge], (1 - s.frac) * o(s.edge));
    } else {
      for (unsigned a = tg.first_out[s.edge]; a < tg.first_out[s.edge + 1]; ++a)
        d[tg.arc_head[a]] = std::min(d[tg.arc_head[a]],
                                     (1 - s.frac) * o(s.edge) + o(tg.arc_head[a]) + objective_arc_delta(m, a, p));
    }
  }
  for (std::size_t round = 0; round <= g.n_edges; ++round) {
    bool changed = false;
    for (std::size_t a = 0; a < tg.n_arcs(); ++a) {
      double c = d[tg.arc_tail[a]] + o(tg.arc_head[a]) + objective_arc_delta(m, a, p);
      if (c < d[tg.arc_head[a]] - 1e-12) {
        d[tg.arc_head[a]] = c;
        changed = true;
      }
    }
    if (!changed) break;
  }
  double best = inf;
  for (const Snap& t : tc) best = std::min(best, d[t.edge] - (1 - t.frac) * o(t.edge));
  return best;
}

}  // namespace

namespace {
int check_optimal(const fx::World& w, std::vector<const char*> profiles, unsigned seed) {
  EngineConfig cfg;
  cfg.include_edges = true;
  Engine eng = ready_engine(w, cfg);
  auto es = EnergySnapshot::load(w.energy_dir);
  TurnGraph tg = TurnGraph::build(*w.graph);
  SnapIndex idx(*w.graph);
  const auto& gi = w.grid;
  std::mt19937 rng(seed);
  std::uniform_real_distribution<double> LAT(gi.lat.front(), gi.lat.back()), LON(gi.lon.front(), gi.lon.back());
  int checked = 0;
  for (const char* prof : profiles) {
    auto m = ProfileMetric::build(*w.graph, tg, *es, es->profile(prof));
    for (int k = 0; k < 12; ++k) {
      double a = LAT(rng), b = LON(rng), c = LAT(rng), d = LON(rng);
      json r = ok(eng.handle(route_cmd(a, b, c, d, prof, {{"p", 0.3}, {"cold_start", false}, {"max_routes", 10}})));
      CAPTURE(r.dump());
      auto from = *idx.nearest(a, b, 250), to = *idx.nearest(c, d, 250);
      const double T = r["objective"]["t_ref_s_per_km"], C = r["objective"]["impact_ref_per_km"];
      const json& routes = r["routes"];
      REQUIRE(routes.size() >= 1);
      double prev_impact = -1e300, min_time = 1e300, min_impact = 1e300;
      for (const json& rt : routes) {
        const double t = rt["time_s"]["mean"], imp = rt["impact"]["mean"];
        CHECK(imp >= prev_impact - 1e-6);  // lowest impact first
        prev_impact = imp;
        min_time = std::min(min_time, t);
        min_impact = std::min(min_impact, imp);
        for (double p : rt["p"]) {
          const double obj = p * t / T + (1 - p) * imp / C;
          const double want = brute_force(*w.graph, tg, *m, idx, from, to, p);
          CHECK(obj == doctest::Approx(want).epsilon(1e-3).scale(10));
          ++checked;
        }
        REQUIRE(!rt["geometry"].empty());
        const auto& edges = rt["edges"];
        for (std::size_t i = 0; i + 1 < edges.size(); ++i)
          CHECK(w.graph->edge_to[edges[i].get<int>()] == w.graph->edge_from[edges[i + 1].get<int>()]);
      }
      for (const json& rt : routes) {
        auto tags = rt["tags"];
        auto has = [&](const char* s) { return std::find(tags.begin(), tags.end(), s) != tags.end(); };
        if (has("fastest")) CHECK(double(rt["time_s"]["mean"]) == doctest::Approx(min_time));
        if (has("lowest_impact")) CHECK(double(rt["impact"]["mean"]) == doctest::Approx(min_impact));
        if (has("fastest")) CHECK_FALSE(rt["eco"]["label"].get<bool>());
        CHECK(double(rt["time_s"]["lo"]) <= double(rt["time_s"]["mean"]));
        CHECK(double(rt["impact"]["hi"]) >= double(rt["impact"]["mean"]));
      }
      if (std::string(prof) == "van_lpg") CHECK(r["profile"]["impact_kind"] == "energy_mj");
      bool clamp_warning = false;
      for (auto& s : r["warnings"]) clamp_warning = clamp_warning || s.get<std::string>().find("clamped") != std::string::npos;
      CHECK_FALSE(clamp_warning);
    }
  }
  return checked;
}
}  // namespace

TEST_CASE("every returned route is optimal for its p (vs brute force), tags and order are consistent") {
  fx::World w(fx::GridSpec{.rows = 6, .cols = 7, .seed = 3, .elev_amp = 30});
  CHECK(check_optimal(w, {"car_bev", "car_petrol", "van_lpg"}, 4242) > 50);
}

TEST_CASE("optimality holds with regen that needs the Johnson potential") {
  fx::EnergySpec es;
  es.bev_decel_east = true;
  fx::World w(fx::GridSpec{.rows = 6, .cols = 6, .seed = 4}, es);
  CHECK(check_optimal(w, {"car_bev"}, 99) > 15);
}

TEST_CASE("turn restrictions are respected") {
  fx::GridSpec gs{.rows = 3, .cols = 3, .seed = 9};
  const auto& g0 = gs;
  (void)g0;
  auto run = [](const fx::GridSpec& spec) {
    fx::World w(spec);
    EngineConfig cfg;
    cfg.include_edges = true;
    Engine eng = ready_engine(w, cfg);
    const auto& gi = w.grid;
    int n0 = gi.node(0, 0), n1 = gi.node(0, 1), n4 = gi.node(1, 1);
    json r = ok(eng.handle(route_cmd(gi.lat[n0], (gi.lon[n0] + gi.lon[n1]) / 2, (gi.lat[n1] + gi.lat[n4]) / 2,
                                     gi.lon[n1], "car_petrol", {{"p", 1.0}})));
    return std::make_tuple(r, gi.edge.at({n0, n1}), gi.edge.at({n1, n4}));
  };
  auto [free_r, e01, e14] = run(gs);
  bool direct = false;
  for (auto& rt : free_r["routes"]) direct = direct || double(rt["distance_m"]) == doctest::Approx(150.0);
  CHECK(direct);
  gs.banned = {{0, 1, 4}};
  auto [r, a, b] = run(gs);
  for (auto& rt : r["routes"]) {
    const auto& edges = rt["edges"];
    for (std::size_t i = 0; i + 1 < edges.size(); ++i) CHECK_FALSE((edges[i] == a && edges[i + 1] == b));
    CHECK(double(rt["distance_m"]) >= 300.0 - 1e-6);
  }
  (void)e01;
  (void)e14;
}

TEST_CASE("destination behind the origin on a one-way edge loops around the block") {
  fx::GridSpec gs{.rows = 3, .cols = 3, .seed = 2};
  gs.one_way = {{0, 1}};
  fx::World w(gs);
  EngineConfig cfg;
  cfg.include_edges = true;
  Engine eng = ready_engine(w, cfg);
  const auto& gi = w.grid;
  const int e01 = gi.edge.at({0, 1});
  const double lat = gi.lat[0];
  auto lon_at = [&](double f) { return gi.lon[0] + f * (gi.lon[1] - gi.lon[0]); };
  json r = ok(eng.handle(route_cmd(lat, lon_at(0.6), lat, lon_at(0.3), "car_petrol")));
  for (auto& rt : r["routes"]) {
    CHECK(rt["edges"].front() == e01);
    CHECK(rt["edges"].back() == e01);
    CHECK(rt["edges"].size() >= 5);
    CHECK(double(rt["distance_m"]) >= 0.4 * 150 + 3 * 150 + 0.3 * 150 - 1);
  }
  // ahead on the same edge: the single-edge piece
  json ahead = ok(eng.handle(route_cmd(lat, lon_at(0.3), lat, lon_at(0.6), "car_petrol")));
  CHECK(double(ahead["routes"][0]["distance_m"]) == doctest::Approx(0.3 * 150).epsilon(0.01));
  CHECK(ahead["routes"].size() == 1);
}

TEST_CASE("constraint mode returns the lowest-impact route within the time limit") {
  fx::World w(fx::GridSpec{.rows = 7, .cols = 7, .seed = 13, .elev_amp = 40});
  Engine eng = ready_engine(w);
  const auto& gi = w.grid;
  const double a = gi.lat.front(), b = gi.lon.front() + 1e-5, c = gi.lat.back(), d = gi.lon.back() - 1e-5;
  for (double x : {0.0, 0.05, 0.3, 2.0}) {
    CAPTURE(x);
    json r = ok(eng.handle(route_cmd(a, b, c, d, "car_bev", {{"max_time_increase", x}, {"max_routes", 10}})));
    const json& con = r["constraint"];
    REQUIRE(con.is_object());
    CHECK(con["extra_customizations"].get<int>() <= 3);
    double t_fast = 1e300, i_fast = 0;
    for (auto& rt : r["routes"])
      if (double(rt["time_s"]["mean"]) < t_fast) t_fast = rt["time_s"]["mean"], i_fast = rt["impact"]["mean"];
    const double limit = t_fast * (1 + x);
    CHECK(double(con["time_limit_s"]) == doctest::Approx(limit).epsilon(1e-4));
    CHECK(double(con["time_s"]) <= limit + 1e-3);
    CHECK(double(con["impact"]) <= i_fast + 1e-3);
    bool tagged = false;
    for (auto& rt : r["routes"]) {
      auto tags = rt["tags"];
      if (std::find(tags.begin(), tags.end(), "constraint") != tags.end()) {
        tagged = true;
        CHECK(double(rt["time_s"]["mean"]) == doctest::Approx(double(con["time_s"])));
      }
      if (double(rt["time_s"]["mean"]) <= limit) CHECK(double(con["impact"]) <= double(rt["impact"]["mean"]) + 1e-3);
    }
    CHECK(tagged);
    CHECK(r["routes"][con["route_index"].get<std::size_t>()]["tags"].dump().find("constraint") != std::string::npos);
  }
  // with cold start (petrol) the summary uses the same totals as the routes
  json pc = ok(eng.handle(route_cmd(a, b, c, d, "car_petrol", {{"max_time_increase", 0.2}})));
  REQUIRE(pc["cold_start"].is_object());
  CHECK(double(pc["constraint"]["impact"]) ==
        double(pc["routes"][pc["constraint"]["route_index"].get<std::size_t>()]["impact"]["mean"]));
  json none = ok(eng.handle(route_cmd(a, b, c, d, "car_bev")));
  CHECK(none["constraint"].is_null());
  json bad = eng.handle(route_cmd(a, b, c, d, "car_bev", {{"max_time_increase", -0.1}}));
  CHECK_FALSE(bad["ok"].get<bool>());
}

TEST_CASE("cold start adds the origin-temperature fuel to totals without changing routes") {
  fx::World w(fx::GridSpec{.rows = 4, .cols = 4, .seed = 21});
  Engine eng = ready_engine(w);
  const auto& gi = w.grid;
  const double a = gi.lat.front(), b = gi.lon.front() + 1e-5, c = gi.lat.back(), d = gi.lon.back() - 1e-5;
  json cold = ok(eng.handle(route_cmd(a, b, c, d, "car_petrol")));
  json warm = ok(eng.handle(route_cmd(a, b, c, d, "car_petrol", {{"cold_start", false}})));
  REQUIRE(cold["cold_start"].is_object());
  CHECK(warm["cold_start"].is_null());
  CHECK(double(cold["cold_start"]["temp_c"]) == doctest::Approx(-5));
  CHECK(double(cold["cold_start"]["fuel_mj"]) == doctest::Approx(4.25));  // between -10 C (5.0) and 0 C (3.5)
  CHECK(double(cold["cold_start"]["impact"]) == doctest::Approx(4.25 * 73.8));
  CHECK_FALSE(cold["cold_start"]["affects_ranking"].get<bool>());
  REQUIRE(cold["routes"].size() == warm["routes"].size());
  for (std::size_t i = 0; i < cold["routes"].size(); ++i) {
    const auto &x = cold["routes"][i], &y = warm["routes"][i];
    CHECK(double(x["distance_m"]) == double(y["distance_m"]));
    CHECK(double(x["energy"][0]["mj"]["mean"]) == doctest::Approx(double(y["energy"][0]["mj"]["mean"]) + 4.25).epsilon(1e-4));
    CHECK(double(x["impact"]["mean"]) == doctest::Approx(double(y["impact"]["mean"]) + 4.25 * 73.8).epsilon(1e-4));
    CHECK(x["energy"][0]["amount"]["unit"] == "L");
  }
  json bev = ok(eng.handle(route_cmd(a, b, c, d, "car_bev")));
  CHECK(bev["cold_start"].is_null());
  CHECK(bev["routes"][0]["energy"][0]["amount"]["unit"] == "kWh");
}

TEST_CASE("warnings: validity window, weather fallback, unvalidated profile") {
  fx::EnergySpec es;
  es.weather_fallback = true;
  es.valid_from = "2026-06-01T10:00:00Z";
  es.valid_until = "2026-06-01T11:00:00Z";
  fx::World w(fx::GridSpec{.rows = 3, .cols = 3}, es);
  Engine eng = ready_engine(w);
  const auto& gi = w.grid;
  auto has = [](const json& r, const char* s) {
    for (auto& x : r["warnings"])
      if (x.get<std::string>().find(s) != std::string::npos) return true;
    return false;
  };
  json in = ok(eng.handle(route_cmd(gi.lat[0], gi.lon[0], gi.lat[8], gi.lon[8], "car_bev",
                                    {{"now_utc", "2026-06-01T10:30:00Z"}})));
  CHECK(in["validity"]["within"].get<bool>());
  CHECK(has(in, "standard conditions"));
  CHECK(has(in, "physics-only, unvalidated"));
  json out = ok(eng.handle(route_cmd(gi.lat[0], gi.lon[0], gi.lat[8], gi.lon[8], "car_petrol",
                                     {{"now_utc", "2026-06-01T11:00:00Z"}})));
  CHECK_FALSE(out["validity"]["within"].get<bool>());
  CHECK(has(out, "valid 2026-06-01T10:00:00Z"));
  CHECK_FALSE(has(out, "physics-only"));
}

TEST_CASE("request errors") {
  fx::World w(fx::GridSpec{.rows = 3, .cols = 3});
  Engine idle(EngineConfig{}, quiet);
  const auto& gi = w.grid;
  json r = idle.handle(route_cmd(gi.lat[0], gi.lon[0], gi.lat[8], gi.lon[8], "car_bev"));
  CHECK_FALSE(r["ok"].get<bool>());
  CHECK(r["error"]["kind"] == "bad_request");
  Engine eng = ready_engine(w);
  auto kind = [&](const json& cmd) {
    json x = eng.handle(cmd);
    return x["ok"].get<bool>() ? std::string("ok") : x["error"]["kind"].get<std::string>();
  };
  CHECK(kind(route_cmd(gi.lat[0], gi.lon[0], gi.lat[8], gi.lon[8], "no_such_profile")) == "bad_request");
  CHECK(kind(route_cmd(gi.lat[0] + 1, gi.lon[0], gi.lat[8], gi.lon[8], "car_bev")) == "bad_request");  // off the map
  CHECK(kind(route_cmd(95, 0, gi.lat[8], gi.lon[8], "car_bev")) == "bad_request");
  CHECK(kind(route_cmd(gi.lat[0], gi.lon[0], gi.lat[8], gi.lon[8], "car_bev", {{"p", 2}})) == "bad_request");
  CHECK(kind({{"cmd", "route"}, {"profile", "car_bev"}}) == "bad_request");
  CHECK(kind({{"cmd", "fly"}}) == "bad_request");
  CHECK(kind(json::array()) == "bad_request");
  json id = eng.handle({{"cmd", "health"}, {"id", 17}});
  CHECK(id["id"] == 17);
}

TEST_CASE("every error carries a stable code") {
  fx::GridSpec gs{.rows = 3, .cols = 3};
  fx::World w(gs);
  const auto& gi = w.grid;
  auto code = [](Engine& e, const json& cmd) {
    json x = e.handle(cmd);
    return x["ok"].get<bool>() ? std::string("ok") : x["error"].value("code", "missing");
  };
  const json good = route_cmd(gi.lat[0], gi.lon[0], gi.lat[8], gi.lon[8], "car_bev");
  Engine idle(EngineConfig{}, quiet);
  CHECK(code(idle, good) == "no_active_dataset");
  CHECK(code(idle, {{"cmd", "rollback"}}) == "unknown_version");
  CHECK(code(idle, {{"cmd", "prepare"}, {"graph", w.graph_dir}, {"energy", w.tmp.sub("missing")}}) == "snapshot_error");

  Engine eng = ready_engine(w);
  CHECK(code(eng, good) == "ok");
  CHECK(code(eng, route_cmd(gi.lat[0], gi.lon[0], gi.lat[8], gi.lon[8], "nope")) == "unknown_profile");
  CHECK(code(eng, route_cmd(gi.lat[0] + 1, gi.lon[0], gi.lat[8], gi.lon[8], "car_bev")) == "origin_off_road");
  CHECK(code(eng, route_cmd(gi.lat[0], gi.lon[0], gi.lat[8] + 1, gi.lon[8], "car_bev")) == "destination_off_road");
  CHECK(code(eng, {{"cmd", "activate"}, {"version", "nope"}}) == "unknown_version");
  CHECK(code(eng, route_cmd(95, 0, gi.lat[8], gi.lon[8], "car_bev")) == "invalid_request");
  CHECK(code(eng, route_cmd(gi.lat[0], gi.lon[0], gi.lat[8], gi.lon[8], "car_bev", {{"p", 2}})) == "invalid_request");
  CHECK(code(eng, route_cmd(gi.lat[0], gi.lon[0], gi.lat[8], gi.lon[8], "car_bev", {{"p", "fast"}})) == "invalid_request");
  CHECK(code(eng, {{"cmd", "fly"}}) == "invalid_request");
  CHECK(code(eng, json::array()) == "invalid_request");

  // every turn out of the origin's road is banned, in both directions
  gs.banned = {{0, 1, 0}, {0, 1, 2}, {0, 1, 4}, {1, 0, 1}, {1, 0, 3}};
  fx::World cut(gs);
  Engine stuck = ready_engine(cut);
  const auto& ci = cut.grid;
  CHECK(code(stuck, route_cmd(ci.lat[0], (ci.lon[0] + ci.lon[1]) / 2, ci.lat[8], ci.lon[8], "car_bev")) == "no_route");
}

TEST_CASE("prepare / activate / rollback; failures leave the active dataset untouched") {
  fx::World w(fx::GridSpec{.rows = 4, .cols = 5, .seed = 31});
  fx::TempDir cache;
  EngineConfig cfg;
  cfg.cache_dir = cache.path.string();
  cfg.precustomize_profiles = {"car_bev", "not_in_snapshot"};
  Engine eng(cfg, quiet);
  const auto& gi = w.grid;
  json q = route_cmd(gi.lat[0], gi.lon[0], gi.lat.back(), gi.lon.back(), "car_bev");
  auto active = [&]() { return eng.health()["active"].is_null() ? std::string() : eng.health()["active"]["version"].get<std::string>(); };

  json p1 = ok(eng.handle({{"cmd", "prepare"}, {"graph", w.graph_dir}, {"energy", w.energy_dir}}));
  CHECK(p1["version"] == "energy-a");
  CHECK(p1["precustomized"] == json::array({"car_bev"}));
  CHECK_FALSE(p1["cch_order_from_cache"].get<bool>());
  CHECK(active().empty());
  CHECK(eng.health()["prepared"] == json::array({"energy-a"}));
  CHECK(eng.health()["config"]["max_routes"] == 5);
  ok(eng.handle({{"cmd", "activate"}, {"version", "energy-a"}}));
  CHECK(ok(eng.handle(q))["energy_version"] == "energy-a");
  CHECK(eng.health()["active"]["cache"]["customizations"].get<int>() >= 7);

  fx::EnergySpec b;
  b.version = "energy-b";
  b.seed = 99;
  std::string eb = w.add_energy(b);
  json p2 = ok(eng.handle({{"cmd", "prepare"}, {"graph", w.graph_dir}, {"energy", eb}}));
  CHECK(p2["state"] == "prepared");
  CHECK(ok(eng.handle(q))["energy_version"] == "energy-a");  // preparing doesn't switch
  json a2 = ok(eng.handle({{"cmd", "activate"}, {"version", "energy-b"}}));
  CHECK(a2["previous"] == "energy-a");
  CHECK(ok(eng.handle(q))["energy_version"] == "energy-b");
  CHECK(ok(eng.handle({{"cmd", "prepare"}, {"graph", w.graph_dir}, {"energy", eb}}))["already"].get<bool>());

  ok(eng.handle({{"cmd", "rollback"}}));
  CHECK(active() == "energy-a");
  CHECK(ok(eng.handle(q))["energy_version"] == "energy-a");
  ok(eng.handle({{"cmd", "rollback"}}));
  CHECK(active() == "energy-b");
  ok(eng.handle({{"cmd", "activate"}, {"version", "energy-a"}}));  // the previous one can be re-activated directly
  CHECK(active() == "energy-a");

  CHECK(eng.handle({{"cmd", "activate"}, {"version", "nope"}})["error"]["kind"] == "bad_request");
  CHECK(active() == "energy-a");

  // corrupted array: checksum failure
  fx::EnergySpec c;
  c.version = "energy-c";
  std::string ec = w.add_energy(c);
  {
    std::fstream f(ec + "/edge_time_s_mean.bin", std::ios::in | std::ios::out | std::ios::binary);
    f.seekp(0);
    f.put('\x7f');
  }
  json bad = eng.handle({{"cmd", "prepare"}, {"graph", w.graph_dir}, {"energy", ec}});
  CHECK(bad["error"]["kind"] == "snapshot");
  // energy built for a different graph
  fx::World other(fx::GridSpec{.rows = 3, .cols = 3, .seed = 77});
  json wrong = eng.handle({{"cmd", "prepare"}, {"graph", w.graph_dir}, {"energy", other.energy_dir}});
  INFO(wrong.dump());
  CHECK(wrong["error"]["kind"] == "snapshot");
  json missing = eng.handle({{"cmd", "prepare"}, {"graph", w.graph_dir}, {"energy", w.tmp.sub("missing")}});
  CHECK(missing["error"]["kind"] == "snapshot");
  CHECK(active() == "energy-a");
  CHECK(ok(eng.handle(q))["energy_version"] == "energy-a");

  // a fresh engine reuses the cached CCH order
  Engine again(cfg, quiet);
  CHECK(ok(again.handle({{"cmd", "prepare"}, {"graph", w.graph_dir}, {"energy", w.energy_dir}}))["cch_order_from_cache"].get<bool>());
}

TEST_CASE("metric cache stays within its budget") {
  fx::World w(fx::GridSpec{.rows = 4, .cols = 4, .seed = 8});
  EngineConfig cfg;
  cfg.metric_cache_mb = 0;  // budget 0: keeps only the most recent entry
  Engine eng = ready_engine(w, cfg);
  const auto& gi = w.grid;
  for (const char* p : {"car_bev", "car_petrol", "van_lpg"})
    ok(eng.handle(route_cmd(gi.lat[0], gi.lon[0], gi.lat.back(), gi.lon.back(), p)));
  json c = eng.health()["active"]["cache"];
  CHECK(c["levels"] == 1);
  CHECK(c["level_evictions"].get<int>() > 0);
}

TEST_CASE("config parsing") {
  EngineConfig c = EngineConfig::from_json({{"max_routes", 3}, {"eco", {{"min_saving_frac", 0.05}}}, {"levels", {1, 0}}});
  CHECK(c.max_routes == 3);
  CHECK(c.eco.min_saving_frac == doctest::Approx(0.05));
  CHECK(c.levels.size() == 2);
  CHECK_THROWS(EngineConfig::from_json({{"max_rotues", 3}}));
  CHECK_THROWS(EngineConfig::from_json({{"levels", {1.5}}}));
  CHECK(EngineConfig::from_json(c.to_json()).to_json() == c.to_json());
}

namespace {
std::pair<int, std::string> run(const std::string& cmd) {
  std::string out;
  FILE* f = popen(cmd.c_str(), "r");
  REQUIRE(f);
  char buf[4096];
  std::size_t n;
  while ((n = fread(buf, 1, sizeof buf, f)) > 0) out.append(buf, n);
  int st = pclose(f);
  return {WIFEXITED(st) ? WEXITSTATUS(st) : -1, out};
}
}  // namespace

TEST_CASE("CLI: one-shot and --serve JSON lines") {
  const char* bin = std::getenv("ECOROUTE_ROUTE_BIN");
  if (!bin) {
    MESSAGE("ECOROUTE_ROUTE_BIN not set (run through ctest); skipping CLI test");
    return;
  }
  fx::World w(fx::GridSpec{.rows = 4, .cols = 4, .seed = 41});
  const auto& gi = w.grid;
  std::ostringstream ll;
  ll.precision(10);
  ll << gi.lat[0] << "," << gi.lon[0] << " --to " << gi.lat.back() << "," << gi.lon.back();
  auto [code, out] = run(std::string(bin) + " --quiet --graph " + w.graph_dir + " --energy " + w.energy_dir +
                         " --profile car_petrol --max-time-increase 0.2 --from " + ll.str());
  CHECK(code == 0);
  json r = json::parse(out);
  CHECK(r["ok"].get<bool>());
  CHECK(!r["result"]["routes"].empty());
  CHECK(r["result"]["constraint"].is_object());

  CHECK(run(std::string(bin) + " --bogus 2>/dev/null").first == 2);
  CHECK(run(std::string(bin) + " --quiet --graph " + w.graph_dir + " --energy " + w.energy_dir +
            " --profile nope --from " + ll.str()).first == 1);

  const std::string script = w.tmp.sub("cmds.jsonl");
  {
    std::ofstream f(script);
    f << json({{"cmd", "health"}, {"id", 1}}).dump() << "\n";
    f << "not json\n\n";
    f << json({{"cmd", "prepare"}, {"graph", w.graph_dir}, {"energy", w.energy_dir}, {"id", 2}}).dump() << "\n";
    f << json({{"cmd", "activate"}, {"version", "energy-a"}, {"id", 3}}).dump() << "\n";
    f << route_cmd(gi.lat[0], gi.lon[0], gi.lat.back(), gi.lon.back(), "car_bev", {{"id", "r1"}}).dump() << "\n";
    f << json({{"cmd", "quit"}, {"id", 5}}).dump() << "\n";
    f << json({{"cmd", "health"}, {"id", 6}}).dump() << "\n";  // after quit: never answered
  }
  auto [scode, sout] = run(std::string(bin) + " --serve --quiet < " + script);
  CHECK(scode == 0);
  std::istringstream lines(sout);
  std::vector<json> resp;
  for (std::string line; std::getline(lines, line);) resp.push_back(json::parse(line));
  REQUIRE(resp.size() == 6);
  CHECK(resp[0]["id"] == 1);
  CHECK(resp[0]["result"]["active"].is_null());
  CHECK_FALSE(resp[1]["ok"].get<bool>());
  CHECK(resp[1]["error"]["code"] == "invalid_request");
  CHECK(resp[2]["id"] == 2);
  CHECK(resp[3]["result"]["active"] == "energy-a");
  CHECK(resp[4]["id"] == "r1");
  CHECK(resp[4]["ok"].get<bool>());
  CHECK(resp[5]["result"] == "bye");
}
