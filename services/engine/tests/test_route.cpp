// Snapping, path evaluation, uncertainty maths, Pareto / Jaccard / spectrum selection.
#include "doctest/doctest.h"
#include "fixture.h"
#include "metric/metric.h"
#include "route/evaluate.h"
#include "route/snap.h"
#include "route/spectrum.h"
#include "route/uncertainty.h"
#include "snapshot/energy.h"

using namespace ecoroute;

TEST_CASE("snapping finds the nearest edge, its fraction and the twin") {
  fx::World w(fx::GridSpec{.rows = 3, .cols = 3});
  const auto& gi = w.grid;
  SnapIndex idx(*w.graph);
  // 40 % along the edge (0,0) -> (0,1), 12 m north of it
  int u = gi.node(0, 0), v = gi.node(0, 1);
  double lat = gi.lat[u] + 12.0 / fx::kMPerDegLat, lon = gi.lon[u] + 0.4 * (gi.lon[v] - gi.lon[u]);
  auto s = idx.nearest(lat, lon, 250);
  REQUIRE(s);
  int e = gi.edge.at({u, v}), r = gi.edge.at({v, u});
  CHECK((int(s->edge) == e || int(s->edge) == r));
  const double f_uv = int(s->edge) == e ? s->frac : 1 - s->frac;
  CHECK(f_uv == doctest::Approx(0.4).epsilon(0.01));
  CHECK(s->dist_m == doctest::Approx(12.0).epsilon(0.02));
  auto t = idx.twin(*s);
  REQUIRE(t);
  CHECK(int(t->edge) == (int(s->edge) == e ? r : e));
  CHECK(t->frac == doctest::Approx(1 - s->frac));
  CHECK_FALSE(idx.nearest(lat + 0.05, lon, 250));  // ~5.5 km away
  auto pts = edge_points(*w.graph, unsigned(e), 0.25, 0.75);
  REQUIRE(pts.size() == 3);  // start, the geometry midpoint, end
  CHECK(pts.front().second == doctest::Approx(gi.lon[u] + 0.25 * (gi.lon[v] - gi.lon[u])));
}

TEST_CASE("one-way edges have no twin") {
  fx::GridSpec gs{.rows = 2, .cols = 2};
  gs.one_way = {{0, 1}};
  fx::World w(gs);
  SnapIndex idx(*w.graph);
  const auto& gi = w.grid;
  auto s = idx.nearest(gi.lat[0], (gi.lon[0] + gi.lon[1]) / 2, 50);
  REQUIRE(s);
  CHECK(int(s->edge) == gi.edge.at({0, 1}));
  CHECK_FALSE(idx.twin(*s));
}

TEST_CASE("evaluate_path sums partial first/last edges and turn deltas") {
  fx::World w(fx::GridSpec{.rows = 2, .cols = 3});
  auto es = EnergySnapshot::load(w.energy_dir);
  TurnGraph tg = TurnGraph::build(*w.graph);
  auto m = ProfileMetric::build(*w.graph, tg, *es, es->profile("car_petrol"));
  const auto& gi = w.grid;
  unsigned e1 = unsigned(gi.edge.at({0, 1})), e2 = unsigned(gi.edge.at({1, 2}));
  unsigned arc = ~0u;
  for (unsigned a = tg.first_out[e1]; a < tg.first_out[e1 + 1]; ++a)
    if (tg.arc_head[a] == e2) arc = a;
  REQUIRE(arc != ~0u);
  Snap from{e1, 0.25, 0, 0, 0}, to{e2, 0.5, 0, 0, 0};
  RouteEval r = evaluate_path(*w.graph, tg, *es, *m, from, to, {e1, e2}, {arc});
  CHECK(r.distance_m == doctest::Approx(0.75 * 150 + 0.5 * 150));
  CHECK(r.time_s == doctest::Approx(0.75 * m->node_time[e1] + 0.5 * m->node_time[e2] + m->arc_time_delta[arc]));
  const double mj = 0.75 * es->energy_mean.row(0)[e1] + 0.5 * es->energy_mean.row(0)[e2] +
                    es->turn_energy_delta.row(0)[tg.arc_turn[arc]];
  CHECK(r.channel_mj[0] == doctest::Approx(mj));
  CHECK(r.impact == doctest::Approx(mj * 73.8));
  // same edge, target ahead
  RouteEval s = evaluate_path(*w.graph, tg, *es, *m, from, Snap{e1, 0.75, 0, 0, 0}, {e1}, {});
  CHECK(s.distance_m == doctest::Approx(0.5 * 150));
  CHECK_THROWS(evaluate_path(*w.graph, tg, *es, *m, from, to, {e1, e2}, {}));
  CHECK_THROWS(evaluate_path(*w.graph, tg, *es, *m, from, to, {e2, e1}, {arc}));
}

namespace {
RouteEval route_of(std::vector<std::pair<unsigned, double>> uses, double time, double impact) {
  RouteEval r;
  for (auto& [e, f] : uses) {
    r.uses.push_back({e, f});
    r.nodes.push_back(e);
  }
  r.time_s = time;
  r.impact = impact;
  return r;
}
}  // namespace

TEST_CASE("uncertainty: interval, saving and eco label") {
  Interval i = interval(100, 9, 0.04);  // sd = sqrt(9 + 16) = 5
  CHECK(i.sd == doctest::Approx(5));
  CHECK(i.lo == doctest::Approx(100 - kZ90 * 5));
  CHECK(i.hi == doctest::Approx(100 + kZ90 * 5));
  // shared edge 0 cancels; edge 1 only on A (sd 3), edge 2 only on F (sd 4)
  RouteEval a = route_of({{0, 1.0}, {1, 1.0}}, 120, 900);
  RouteEval f = route_of({{0, 1.0}, {2, 1.0}}, 100, 1000);
  std::vector<double> sd{50, 3, 4};
  Saving s = saving_vs(a, f, sd, 0.0);
  CHECK(s.delta == doctest::Approx(100));
  CHECK(s.sd == doctest::Approx(5));
  CHECK(s.lower == doctest::Approx(100 - kZ90 * 5));
  Saving s2 = saving_vs(a, f, sd, 0.03);  // + (100 * 0.03)^2 = 9 -> sd sqrt(34)
  CHECK(s2.sd == doctest::Approx(std::sqrt(34.0)));
  EcoRule rule;  // 3 % of 1000 = 30 needed
  CHECK(eco_label(s, 1000, rule));
  rule.min_saving_frac = 0.1;  // 100 needed, lower bound ~93.6
  CHECK_FALSE(eco_label(s, 1000, rule));
  rule.min_saving_frac = 0.0;
  Saving neg{-5, 1, -6.3};
  CHECK_FALSE(eco_label(neg, 1000, rule));
  Saving noisy{50, 60, 50 - kZ90 * 60};
  CHECK_FALSE(eco_label(noisy, 1000, rule));
}

TEST_CASE("pareto front, jaccard and spectrum selection") {
  CHECK(pareto_front({{10, 5}, {8, 7}, {12, 4}, {11, 6}, {8, 7}}) == std::vector<std::size_t>{0, 1, 2});
  fx::World w(fx::GridSpec{.rows = 2, .cols = 2});
  const Graph& g = *w.graph;  // every edge 150 m
  RouteEval a = route_of({{0, 1}, {1, 1}}, 100, 50);
  RouteEval b = route_of({{0, 1}, {2, 1}}, 90, 60);
  CHECK(jaccard(a, b, g) == doctest::Approx(1.0 / 3));
  CHECK(jaccard(a, a, g) == doctest::Approx(1.0));
  RouteEval half = route_of({{0, 0.5}, {1, 1}}, 95, 52);
  CHECK(jaccard(a, half, g) == doctest::Approx(1.5 / 2));

  // routes: 0 lowest impact, 3 fastest, 1 near-duplicate of 0, 2 dominated, 4 distinct middle
  std::vector<RouteEval> rs{route_of({{0, 1}, {1, 1}}, 100, 50), route_of({{0, 1}, {1, 0.95}}, 99, 51),
                            route_of({{2, 1}}, 120, 70), route_of({{3, 1}}, 80, 90),
                            route_of({{2, 1}, {3, 0.2}}, 90, 60)};
  std::vector<bool> protect{true, false, false, true, false};
  auto keep = select_spectrum(rs, protect, g, 5, 0.8);
  CHECK(keep == std::vector<std::size_t>{0, 4, 3});  // ordered lowest impact -> fastest
  keep = select_spectrum(rs, protect, g, 2, 0.8);
  CHECK(keep == std::vector<std::size_t>{0, 3});
  keep = select_spectrum(rs, protect, g, 1, 0.8);  // protected routes are always kept
  CHECK(keep.size() == 2);
}
