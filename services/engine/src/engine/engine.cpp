#include "engine/engine.h"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <ctime>

#include "route/evaluate.h"
#include "route/spectrum.h"
#include "route/uncertainty.h"

namespace ecoroute {

namespace {

double ms_since(std::chrono::steady_clock::time_point t0) {
  return std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t0).count();
}

double r6(double x) { return std::round(x * 1e6) / 1e6; }
double r3(double x) { return std::round(x * 1e3) / 1e3; }

double interp(const std::vector<double>& xs, const std::vector<double>& ys, double x) {
  if (xs.empty() || xs.size() != ys.size()) return 0.0;
  if (x <= xs.front()) return ys.front();
  if (x >= xs.back()) return ys.back();
  std::size_t k = std::size_t(std::upper_bound(xs.begin(), xs.end(), x) - xs.begin());
  double t = (x - xs[k - 1]) / (xs[k] - xs[k - 1]);
  return ys[k - 1] + t * (ys[k] - ys[k - 1]);
}

std::pair<double, double> lat_lon(const json& v, const char* what) {
  double lat, lon;
  if (v.is_array() && v.size() == 2) {
    lat = v[0].get<double>();
    lon = v[1].get<double>();
  } else if (v.is_object()) {
    lat = v.at("lat").get<double>();
    lon = v.at("lon").get<double>();
  } else {
    throw RequestError(std::string(what) + " must be [lat, lon] or {\"lat\": .., \"lon\": ..}");
  }
  if (!(lat >= -90 && lat <= 90 && lon >= -180 && lon <= 180)) throw RequestError(std::string(what) + " out of range");
  return {lat, lon};
}

json interval_json(const Interval& i, bool clamp_zero = false) {
  return {{"mean", r3(i.mean)}, {"lo", r3(clamp_zero ? std::max(0.0, i.lo) : i.lo)}, {"hi", r3(i.hi)}, {"sd", r3(i.sd)}};
}

json snap_json(const Snap& s) {
  return {{"lat", r6(s.lat)}, {"lon", r6(s.lon)}, {"edge", s.edge}, {"frac", r6(s.frac)}, {"snap_distance_m", r3(s.dist_m)}};
}

}  // namespace

std::string utc_now_iso() {
  std::time_t t = std::time(nullptr);
  std::tm tm{};
  gmtime_r(&t, &tm);
  char b[32];
  std::strftime(b, sizeof b, "%Y-%m-%dT%H:%M:%SZ", &tm);
  return b;
}

RouteRequest RouteRequest::from_json(const json& j) {
  RouteRequest r;
  if (!j.contains("from") || !j.contains("to") || !j.contains("profile"))
    throw RequestError("route needs from, to and profile");
  std::tie(r.from_lat, r.from_lon) = lat_lon(j.at("from"), "from");
  std::tie(r.to_lat, r.to_lon) = lat_lon(j.at("to"), "to");
  r.profile = j.at("profile").get<std::string>();
  if (j.contains("p") && !j["p"].is_null()) {
    r.p = j["p"].get<double>();
    if (!(*r.p >= 0 && *r.p <= 1)) throw RequestError("p must be in [0, 1]");
  }
  if (j.contains("max_routes") && !j["max_routes"].is_null()) {
    long long n = j["max_routes"].get<long long>();
    if (n < 1 || n > 50) throw RequestError("max_routes must be in [1, 50]");
    r.max_routes = std::size_t(n);
  }
  if (j.contains("max_time_increase") && !j["max_time_increase"].is_null()) {
    r.max_time_increase = j["max_time_increase"].get<double>();
    if (!(*r.max_time_increase >= 0 && *r.max_time_increase <= 10))
      throw RequestError("max_time_increase must be in [0, 10] (a fraction of the fastest time)");
  }
  r.cold_start = j.value("cold_start", true);
  if (j.contains("now_utc") && !j["now_utc"].is_null()) r.now_utc = j["now_utc"].get<std::string>();
  return r;
}

Engine::Engine(EngineConfig cfg, Log log) : cfg_(std::move(cfg)), log_(std::move(log)) {
  if (!log_) log_ = [](const std::string&) {};
}

std::shared_ptr<GraphBundle> Engine::bundle_for(const std::string& graph_dir, const std::string& graph_version) {
  for (auto it = bundles_.begin(); it != bundles_.end();) it = it->second.expired() ? bundles_.erase(it) : std::next(it);
  auto it = bundles_.find(graph_version);
  if (it != bundles_.end())
    if (auto b = it->second.lock()) return b;
  auto b = GraphBundle::load(graph_dir, cfg_, log_);
  if (b->graph->version != graph_version)
    throw SnapshotError("energy snapshot is for graph " + graph_version + ", but " + graph_dir + " holds graph " +
                        b->graph->version);
  bundles_[graph_version] = b;
  return b;
}

json Engine::prepare(const std::string& graph_dir, const std::string& energy_dir) {
  const auto t0 = std::chrono::steady_clock::now();
  auto es = EnergySnapshot::load(energy_dir, cfg_.verify_checksums);
  auto same = [&](const std::shared_ptr<Dataset>& d) {
    if (!d || d->version() != es->version) return false;
    if (d->energy().graph_version != es->graph_version)
      throw SnapshotError("energy version " + es->version + " is already loaded for graph " +
                          d->energy().graph_version + ", not " + es->graph_version);
    return true;
  };
  if (same(active_)) return {{"version", es->version}, {"state", "active"}, {"already", true}};
  if (same(previous_)) return {{"version", es->version}, {"state", "previous"}, {"already", true}};
  for (auto& d : prepared_)
    if (same(d)) return {{"version", es->version}, {"state", "prepared"}, {"already", true}};
  auto bundle = bundle_for(graph_dir, es->graph_version);
  auto ds = std::make_shared<Dataset>(bundle, es, cfg_, log_);
  auto pre = ds->precustomize(cfg_.precustomize_profiles);
  prepared_.push_back(ds);
  while (prepared_.size() > cfg_.max_prepared) prepared_.erase(prepared_.begin());
  log_("prepared energy " + es->version + " on graph " + es->graph_version);
  return {{"version", es->version},
          {"graph_version", es->graph_version},
          {"state", "prepared"},
          {"profiles", es->profiles.size()},
          {"precustomized", pre},
          {"cch_order_from_cache", bundle->cch->order_from_cache()},
          {"ms", std::round(ms_since(t0))}};
}

json Engine::activate(const std::string& version) {
  if (active_ && active_->version() == version) return {{"active", version}, {"already", true}};
  std::shared_ptr<Dataset> ds;
  if (previous_ && previous_->version() == version) {
    ds = previous_;
    previous_.reset();
  } else {
    auto it = std::find_if(prepared_.begin(), prepared_.end(), [&](auto& d) { return d->version() == version; });
    if (it == prepared_.end()) throw RequestError("energy version " + version + " is not prepared", "unknown_version");
    ds = *it;
    prepared_.erase(it);
  }
  previous_ = active_;
  active_ = ds;
  log_("activated " + version);
  return {{"active", version}, {"previous", previous_ ? json(previous_->version()) : json(nullptr)}};
}

json Engine::rollback() {
  if (!previous_) throw RequestError("no previous dataset to roll back to", "unknown_version");
  std::swap(active_, previous_);
  log_("rolled back to " + active_->version());
  return {{"active", active_->version()}, {"previous", previous_ ? json(previous_->version()) : json(nullptr)}};
}

json Engine::health() const {
  json h;
  if (active_) {
    const auto& es = active_->energy();
    h["active"] = {{"version", es.version},
                   {"graph_version", es.graph_version},
                   {"valid_from_utc", es.valid_from_utc},
                   {"valid_until_utc", es.valid_until_utc},
                   {"weather_fallback", es.weather_fallback},
                   {"profiles", es.profiles.size()},
                   {"edges", es.n_edges},
                   {"cache", active_->cache_stats()}};
  } else {
    h["active"] = nullptr;
  }
  h["previous"] = previous_ ? json(previous_->version()) : json(nullptr);
  json prep = json::array();
  for (auto& d : prepared_) prep.push_back(d->version());
  h["prepared"] = prep;
  h["config"] = cfg_.to_json();
  return h;
}

json Engine::route(const RouteRequest& req) {
  if (!active_) throw RequestError("no active dataset: prepare and activate one first", "no_active_dataset");
  const auto t0 = std::chrono::steady_clock::now();
  auto ds = active_;  // keeps the dataset alive for this request
  const Graph& g = ds->graph();
  GraphBundle& B = ds->bundle();
  const TurnGraph& tg = B.tg;
  const EnergySnapshot& es = ds->energy();
  if (!es.profiles.count(req.profile)) throw RequestError("unknown profile '" + req.profile + "'", "unknown_profile");
  const ProfileInfo& prof = es.profile(req.profile);
  auto m = ds->metric(req.profile);

  auto from = B.snap->nearest(req.from_lat, req.from_lon, cfg_.snap_max_m);
  if (!from)
    throw RequestError("origin is more than " + std::to_string(int(cfg_.snap_max_m)) + " m from any road", "origin_off_road");
  auto to = B.snap->nearest(req.to_lat, req.to_lon, cfg_.snap_max_m);
  if (!to)
    throw RequestError("destination is more than " + std::to_string(int(cfg_.snap_max_m)) + " m from any road",
                       "destination_off_road");
  std::vector<Snap> fc{*from}, tc{*to};
  if (auto t = B.snap->twin(*from)) fc.push_back(*t);
  if (auto t = B.snap->twin(*to)) tc.push_back(*t);

  std::size_t clamped_max = 0;
  bool negative_cycle = false;
  struct Src {
    std::int64_t offset;
    std::size_t cand;
    long prefix_arc;  // -1: none
  };
  // One query at trade-off p. Offsets carry the partial first / last edge, the turn-delta shift m
  // and the potential: source s at frac f: (1-f)*o(s) + m(s) - phi(s); target t at frac f:
  // phi(t) - (1-f)*o(t) - m(t) (see make_level_weights).
  // A source edge that also holds a target *behind* it starts from its successors instead
  // (otherwise the query would return the single-edge "path" driving backwards).
  auto solve = [&](double p) -> std::optional<RouteEval> {
    auto lvl = ds->level(req.profile, p);
    const LevelWeights& w = lvl->weights;
    clamped_max = std::max(clamped_max, w.clamped);
    negative_cycle = negative_cycle || w.negative_cycle;
    std::map<unsigned, std::pair<std::int64_t, std::size_t>> tgt;
    for (std::size_t i = 0; i < tc.size(); ++i) {
      const Snap& s = tc[i];
      std::int64_t off = w.phi[s.edge] - std::llround((1.0 - s.frac) * double(w.node[s.edge])) - w.shift[s.edge];
      auto it = tgt.find(s.edge);
      if (it == tgt.end() || off < it->second.first) tgt[s.edge] = {off, i};
    }
    std::map<unsigned, Src> src;
    auto add_src = [&](unsigned node, Src v) {
      auto it = src.find(node);
      if (it == src.end() || v.offset < it->second.offset) src[node] = v;
    };
    for (std::size_t i = 0; i < fc.size(); ++i) {
      const Snap& s = fc[i];
      bool behind = false;
      for (const Snap& t : tc) behind = behind || (t.edge == s.edge && t.frac < s.frac);
      const std::int64_t base = std::llround((1.0 - s.frac) * double(w.node[s.edge]));
      if (!behind) {
        add_src(s.edge, {base + w.shift[s.edge] - w.phi[s.edge], i, -1});
      } else {
        for (unsigned a = tg.first_out[s.edge]; a < tg.first_out[s.edge + 1]; ++a) {
          unsigned h = tg.arc_head[a];
          add_src(h, {base + w.arc_raw[a] + w.shift[h] - w.phi[h], i, long(a)});
        }
      }
    }
    if (src.empty()) return std::nullopt;
    std::vector<Endpoint> S, T;
    for (auto& [n, v] : src) S.push_back({n, v.offset});
    for (auto& [n, v] : tgt) T.push_back({n, v.first});
    PathResult r = B.cch->query(B.query_for(*lvl), *lvl, S, T);
    if (!r.found) return std::nullopt;
    const Src& si = src.at(r.source);
    std::vector<unsigned> nodes, arcs;
    if (si.prefix_arc >= 0) {
      nodes.push_back(fc[si.cand].edge);
      arcs.push_back(unsigned(si.prefix_arc));
    }
    nodes.insert(nodes.end(), r.nodes.begin(), r.nodes.end());
    arcs.insert(arcs.end(), r.arcs.begin(), r.arcs.end());
    return evaluate_path(g, tg, es, *m, fc[si.cand], tc[tgt.at(r.target).second], nodes, arcs);
  };

  std::vector<RouteEval> routes;
  std::vector<std::vector<double>> route_ps;
  auto add = [&](RouteEval ev, double p) -> std::size_t {
    for (std::size_t i = 0; i < routes.size(); ++i)
      if (routes[i].nodes == ev.nodes && routes[i].from.frac == ev.from.frac && routes[i].to.frac == ev.to.frac) {
        route_ps[i].push_back(p);
        return i;
      }
    routes.push_back(std::move(ev));
    route_ps.push_back({p});
    return routes.size() - 1;
  };
  std::vector<double> levels = cfg_.levels;
  const double p_sel = req.p.value_or(cfg_.default_p);
  for (double p : levels)
    if (auto ev = solve(p)) add(std::move(*ev), p);
  if (routes.empty())
    throw RequestError("no route between the snapped points (disconnected roads or turn restrictions)", "no_route");
  std::optional<std::size_t> selected;
  if (auto ev = solve(p_sel)) selected = add(std::move(*ev), p_sel);

  auto argmin = [&](auto key) {
    std::size_t b = 0;
    for (std::size_t i = 1; i < routes.size(); ++i)
      if (key(routes[i]) < key(routes[b])) b = i;
    return b;
  };
  const std::size_t fastest = argmin([](const RouteEval& r) { return std::make_pair(r.time_s, r.impact); });
  const std::size_t lowest = argmin([](const RouteEval& r) { return std::make_pair(r.impact, r.time_s); });

  // constraint mode: the lowest-impact route at most max_time_increase slower than the fastest;
  // bisection on p between the cheapest feasible level and the next infeasible one
  json constraint = nullptr;
  std::optional<std::size_t> cidx;
  double c_limit = 0;
  int c_extra = 0;
  if (req.max_time_increase) {
    const double limit = routes[fastest].time_s * (1.0 + *req.max_time_increase);
    std::vector<std::pair<double, std::size_t>> by_p;
    for (std::size_t i = 0; i < routes.size(); ++i)
      for (double p : route_ps[i]) by_p.emplace_back(p, i);
    std::sort(by_p.begin(), by_p.end());
    std::size_t best = fastest;
    for (std::size_t i = 0; i < routes.size(); ++i)
      if (routes[i].time_s <= limit && routes[i].impact < routes[best].impact) best = i;
    std::optional<double> p_lo, p_hi;
    for (auto& [p, i] : by_p)
      if (routes[i].time_s <= limit) {
        p_hi = p;
        break;
      }
    if (p_hi)
      for (auto& [p, i] : by_p)
        if (p < *p_hi && routes[i].time_s > limit) p_lo = p;
    int extra = 0;
    while (p_lo && p_hi && extra < cfg_.max_extra_customizations) {
      const double mid = 0.5 * (*p_lo + *p_hi);
      ++extra;
      auto ev = solve(mid);
      if (!ev) break;
      std::size_t i = add(std::move(*ev), mid);
      if (routes[i].time_s <= limit) {
        p_hi = mid;
        if (routes[i].impact < routes[best].impact) best = i;
      } else {
        p_lo = mid;
      }
    }
    cidx = best;
    c_limit = limit;
    c_extra = extra;
  }

  std::vector<bool> protect(routes.size(), false);
  protect[fastest] = protect[lowest] = true;
  if (selected) protect[*selected] = true;
  if (cidx) protect[*cidx] = true;
  const std::size_t max_routes = req.max_routes.value_or(cfg_.max_routes);
  const std::vector<std::size_t> keep = select_spectrum(routes, protect, g, max_routes, cfg_.jaccard_max);

  // cold start: one-off extra fuel at the origin's temperature; the same for every route of this
  // request, so it changes totals but never the ranking
  int fuel_k = -1;
  for (std::size_t k = 0; k < m->channels.size(); ++k)
    if (es.channels[m->channels[k]].carrier == "fuel") fuel_k = int(k);
  double cold_mj = 0, cold_impact = 0;
  json cold = nullptr;
  if (req.cold_start && fuel_k >= 0 && !prof.cold_start_fuel_mj.empty()) {
    const double temp = es.temp_c[from->edge];
    cold_mj = std::max(0.0, interp(es.cold_start_temps_c, prof.cold_start_fuel_mj, temp));
    cold_impact = cold_mj * m->channel_factor[std::size_t(fuel_k)];
    cold = {{"temp_c", r3(temp)},
            {"fuel_mj", r3(cold_mj)},
            {"impact", r3(cold_impact)},
            {"source", prof.cold_start_source},
            {"affects_ranking", false},
            {"note", "added to every route's totals; identical for all routes from this origin"}};
  }

  const RouteEval& F = routes[fastest];
  auto route_json = [&](std::size_t i) {
    const RouteEval& r = routes[i];
    json tags = json::array();
    if (i == lowest) tags.push_back("lowest_impact");
    if (i == fastest) tags.push_back("fastest");
    if (selected && i == *selected) tags.push_back("selected");
    if (cidx && i == *cidx) tags.push_back("constraint");
    json energy = json::array();
    for (std::size_t k = 0; k < m->channels.size(); ++k) {
      const Channel& ch = es.channels[m->channels[k]];
      const double mj = r.channel_mj[k] + (int(k) == fuel_k ? cold_mj : 0.0);
      const Interval ci = interval(mj, r.channel_var[k], prof.sigma_sys);
      json e = {{"carrier", ch.carrier}, {"boundary", ch.boundary}, {"mj", interval_json(ci)}};
      if (!ch.fuel.empty()) e["fuel"] = ch.fuel;
      if (ch.carrier == "fuel" && ch.lhv_mj_per_sale_unit > 0) {
        const double u = 1.0 / ch.lhv_mj_per_sale_unit;
        e["amount"] = {{"unit", ch.sale_unit}, {"mean", r3(ci.mean * u)}, {"lo", r3(ci.lo * u)}, {"hi", r3(ci.hi * u)}};
      } else if (ch.carrier == "grid") {
        const double u = ch.kwh_per_mj;
        e["amount"] = {{"unit", "kWh"}, {"mean", r3(ci.mean * u)}, {"lo", r3(ci.lo * u)}, {"hi", r3(ci.hi * u)}};
      }
      energy.push_back(e);
    }
    const Saving s = saving_vs(r, F, m->node_impact_sd, prof.sigma_sys, cfg_.eco.z);
    const bool eco = i != fastest && eco_label(s, F.impact, cfg_.eco);
    json out = {{"tags", tags},
                {"p", route_ps[i]},
                {"distance_m", r3(r.distance_m)},
                {"time_s", interval_json(interval(r.time_s, r.time_var, es.time_sigma_spatial), true)},
                {"impact", interval_json(interval(r.impact + cold_impact, r.impact_var, prof.sigma_sys))},
                {"stops", r3(r.stops)},
                {"energy", energy},
                {"eco", {{"label", eco},
                         {"reference", "fastest"},
                         {"saving", r3(s.delta)},
                         {"saving_sd", r3(s.sd)},
                         {"saving_lower", r3(s.lower)},
                         {"saving_frac", F.impact != 0 ? r6(s.delta / std::fabs(F.impact)) : 0.0}}}};
    if (cfg_.include_geometry) {
      json geom = json::array();
      for (std::size_t k = 0; k < r.uses.size(); ++k) {
        const double f0 = k == 0 ? r.from.frac : 0.0;
        const double f1 = k + 1 == r.uses.size() ? r.to.frac : 1.0;
        auto pts = edge_points(g, r.uses[k].edge, f0, f1);
        for (std::size_t q = (k == 0 ? 0 : 1); q < pts.size(); ++q) geom.push_back({r6(pts[q].first), r6(pts[q].second)});
      }
      out["geometry"] = geom;
    }
    if (cfg_.include_edges) out["edges"] = r.nodes;
    return out;
  };
  json rj = json::array();
  for (std::size_t i : keep) rj.push_back(route_json(i));
  if (cidx) {
    const std::size_t pos = std::size_t(std::find(keep.begin(), keep.end(), *cidx) - keep.begin());
    constraint = {{"max_time_increase", *req.max_time_increase},
                  {"time_limit_s", r3(c_limit)},
                  {"extra_customizations", c_extra},
                  {"route_index", pos},  // into "routes"
                  {"time_s", rj[pos]["time_s"]["mean"]},
                  {"impact", rj[pos]["impact"]["mean"]}};
  }

  const std::string now = req.now_utc.value_or(utc_now_iso());
  const bool within = es.valid_from_utc <= now && now < es.valid_until_utc;
  json warnings = json::array();
  if (!within)
    warnings.push_back("energy snapshot is valid " + es.valid_from_utc + " to " + es.valid_until_utc + "; now is " + now);
  if (es.weather_fallback) warnings.push_back("weather fell back to standard conditions in this energy snapshot");
  if (!es.validation_matches)
    warnings.push_back("validation figures were measured on a different surrogate version");
  if (prof.validation_status.find("unvalidated") != std::string::npos)
    warnings.push_back("profile " + prof.id + ": " + prof.validation_status);
  if (m->impact_kind != "co2_g")
    warnings.push_back("no CO2 factor for at least one carrier of this profile: impact is energy (MJ), not CO2");
  if (clamped_max)
    warnings.push_back(std::to_string(clamped_max) + " turn arcs had negative objective weight and were clamped to 0" +
                       (negative_cycle ? " (the energy snapshot has a negative-energy cycle for this profile)" : "") +
                       ": routes at low p may not be optimal");

  return {{"energy_version", es.version},
          {"graph_version", g.version},
          {"profile", {{"id", prof.id},
                       {"validation_status", prof.validation_status},
                       {"sigma_sys", prof.sigma_sys},
                       {"impact_kind", m->impact_kind}}},
          {"from", snap_json(*from)},
          {"to", snap_json(*to)},
          {"p_selected", p_sel},
          {"objective", {{"t_ref_s_per_km", m->t_ref_per_km}, {"impact_ref_per_km", m->impact_ref_per_km},
                         {"definition", "p*time/t_ref + (1-p)*impact/impact_ref (reference-km equivalents)"}}},
          {"routes", rj},
          {"constraint", constraint},
          {"cold_start", cold},
          {"validity", {{"valid_from_utc", es.valid_from_utc}, {"valid_until_utc", es.valid_until_utc},
                        {"now_utc", now}, {"within", within}}},
          {"warnings", warnings},
          {"candidates", routes.size()},
          {"ms", r3(ms_since(t0))}};
}

json error_json(const char* kind, const std::string& code, const std::string& message) {
  return {{"ok", false}, {"error", {{"kind", kind}, {"code", code}, {"message", message}}}};
}

json Engine::handle(const json& cmd) {
  json out;
  try {
    if (!cmd.is_object() || !cmd.contains("cmd")) throw RequestError("expected an object with \"cmd\"");
    const std::string c = cmd.at("cmd").get<std::string>();
    json res;
    if (c == "health")
      res = health();
    else if (c == "prepare")
      res = prepare(cmd.at("graph").get<std::string>(), cmd.at("energy").get<std::string>());
    else if (c == "activate")
      res = activate(cmd.at("version").get<std::string>());
    else if (c == "rollback")
      res = rollback();
    else if (c == "route")
      res = route(RouteRequest::from_json(cmd));
    else
      throw RequestError("unknown cmd '" + c + "'");
    out = {{"ok", true}, {"result", res}};
  } catch (const RequestError& e) {
    out = error_json("bad_request", e.code, e.what());
  } catch (const json::exception& e) {
    out = error_json("bad_request", "invalid_request", e.what());
  } catch (const SnapshotError& e) {
    out = error_json("snapshot", "snapshot_error", e.what());
  } catch (const std::exception& e) {
    out = error_json("internal", "internal_error", e.what());
  }
  if (cmd.is_object() && cmd.contains("id")) out["id"] = cmd["id"];
  return out;
}

}  // namespace ecoroute
