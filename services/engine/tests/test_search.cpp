// CCH queries vs plain Dijkstra on random turn graphs; order cache; the elevation potential vs Bellman-Ford.
#include <random>

#include "doctest/doctest.h"
#include "fixture.h"
#include "metric/metric.h"
#include "objective/objective.h"
#include "search/cch_index.h"
#include "search/dijkstra.h"
#include "snapshot/energy.h"

using namespace ecoroute;

namespace {

const CchIndex::Log quiet = [](const std::string&) {};

TurnGraph random_turn_graph(std::mt19937& rng, unsigned n, unsigned m) {
  std::uniform_int_distribution<unsigned> N(0, n - 1);
  std::uniform_real_distribution<float> P(0, 1);
  std::vector<std::pair<unsigned, unsigned>> arcs;
  for (unsigned i = 0; i < m; ++i) arcs.emplace_back(N(rng), N(rng));
  std::sort(arcs.begin(), arcs.end());
  TurnGraph tg;
  tg.n_nodes = n;
  tg.first_out.assign(n + 1, 0);
  for (unsigned i = 0; i < arcs.size(); ++i) {
    tg.arc_tail.push_back(arcs[i].first);
    tg.arc_head.push_back(arcs[i].second);
    tg.arc_turn.push_back(i);
    ++tg.first_out[arcs[i].first + 1];
  }
  std::partial_sum(tg.first_out.begin(), tg.first_out.end(), tg.first_out.begin());
  for (unsigned v = 0; v < n; ++v) {
    tg.node_lat.push_back(P(rng));
    tg.node_lon.push_back(P(rng));
  }
  tg.node_dz.assign(n, 0.0);
  tg.node_z_head.assign(n, 0.0);
  return tg;
}

std::int64_t path_cost(const TurnGraph& tg, const std::vector<unsigned>& w, const PathResult& r,
                       const std::vector<Endpoint>& S, const std::vector<Endpoint>& T) {
  std::int64_t c = 0;
  for (std::size_t i = 0; i < r.arcs.size(); ++i) {
    REQUIRE(tg.arc_tail[r.arcs[i]] == r.nodes[i]);
    REQUIRE(tg.arc_head[r.arcs[i]] == r.nodes[i + 1]);
    c += w[r.arcs[i]];
  }
  for (auto& s : S)
    if (s.node == r.nodes.front()) c += s.offset;
  for (auto& t : T)
    if (t.node == r.nodes.back()) c += t.offset;
  return c;
}

}  // namespace

TEST_CASE("CCH matches Dijkstra on random graphs with multi-source/target offsets") {
  std::mt19937 rng(20261216);
  for (int trial = 0; trial < 12; ++trial) {
    const unsigned n = 40 + rng() % 260;
    TurnGraph tg = random_turn_graph(rng, n, n * (2 + rng() % 3));
    CchIndex cch(tg, "random", "", trial % 2 ? 0 : 1, quiet);
    LevelWeights w;
    std::uniform_int_distribution<unsigned> W(0, 2000);
    w.arc.resize(tg.n_arcs());
    for (auto& x : w.arc) x = W(rng);
    const std::vector<unsigned> weights = w.arc;
    auto lvl = cch.customize(std::move(w));
    RoutingKit::CustomizableContractionHierarchyQuery q(lvl->metric);
    for (int k = 0; k < 40; ++k) {
      std::vector<Endpoint> S, T;
      const int ns = 1 + int(rng() % 3), nt = 1 + int(rng() % 3);
      std::vector<unsigned> used;
      for (int i = 0; i < ns; ++i) S.push_back({unsigned(rng() % n), std::int64_t(rng() % 800) - 400});
      for (int i = 0; i < nt; ++i) T.push_back({unsigned(rng() % n), std::int64_t(rng() % 800) - 400});
      // one entry per node (as the engine guarantees)
      auto uniq = [](std::vector<Endpoint>& v) {
        std::sort(v.begin(), v.end(), [](auto& a, auto& b) { return a.node < b.node; });
        v.erase(std::unique(v.begin(), v.end(), [](auto& a, auto& b) { return a.node == b.node; }), v.end());
      };
      uniq(S);
      uniq(T);
      PathResult a = cch.query(q, *lvl, S, T);
      PathResult b = dijkstra(tg, weights, S, T);
      REQUIRE(a.found == b.found);
      if (!a.found) continue;
      CHECK(a.distance == b.distance);
      CHECK(path_cost(tg, weights, a, S, T) == a.distance);
      CHECK(a.nodes.front() == a.source);
      CHECK(a.nodes.back() == a.target);
    }
  }
}

TEST_CASE("CCH order cache round-trips and is reused") {
  std::mt19937 rng(7);
  TurnGraph tg = random_turn_graph(rng, 120, 400);
  fx::TempDir tmp;
  CchIndex a(tg, "gv1", tmp.path.string(), 1, quiet);
  CHECK_FALSE(a.order_from_cache());
  CchIndex b(tg, "gv1", tmp.path.string(), 1, quiet);
  CHECK(b.order_from_cache());
  auto order = CchIndex::load_order((tmp.path / "cch_order_gv1.bin").string(), 120);
  CHECK(order.size() == 120);
  CHECK(CchIndex::load_order((tmp.path / "cch_order_gv1.bin").string(), 121).empty());  // mismatch = cache miss
}

TEST_CASE("elevation potential: CCH on reweighted arcs equals Bellman-Ford on the signed objective") {
  fx::World w(fx::GridSpec{.rows = 6, .cols = 7, .seed = 3, .elev_amp = 30});
  auto es = EnergySnapshot::load(w.energy_dir);
  TurnGraph tg = TurnGraph::build(*w.graph);
  CchIndex cch(tg, w.graph->version, "", 1, quiet);
  std::mt19937 rng(11);
  for (const char* prof : {"car_bev", "car_petrol"}) {
    auto m = ProfileMetric::build(*w.graph, tg, *es, es->profile(prof));
    for (double p : {0.0, 0.2, 0.6, 1.0}) {
      CAPTURE(prof);
      CAPTURE(p);
      LevelWeights lw = make_level_weights(tg, *m, p);
      bool any_negative = std::any_of(lw.arc_raw.begin(), lw.arc_raw.end(), [](auto x) { return x < 0; });
      if (p == 0.0) CHECK(any_negative);  // bev: downhill regen (potential); petrol: braking deltas (shift)
      CHECK(lw.clamped == 0);
      const auto raw = lw.arc_raw;
      const auto phi = lw.phi;
      const auto shift = lw.shift;
      auto lvl = cch.customize(std::move(lw));
      RoutingKit::CustomizableContractionHierarchyQuery q(lvl->metric);
      for (int k = 0; k < 25; ++k) {
        unsigned s = unsigned(rng() % tg.n_nodes), t = unsigned(rng() % tg.n_nodes);
        auto bf = bellman_ford(tg, raw, s, 0);
        PathResult r = cch.query(q, *lvl, {{s, shift[s] - phi[s]}}, {{t, phi[t] - shift[t]}});
        if (bf[t] == std::numeric_limits<std::int64_t>::max()) {
          CHECK_FALSE(r.found);
          continue;
        }
        REQUIRE(r.found);
        std::int64_t true_cost = 0;
        for (unsigned a : r.arcs) true_cost += raw[a];
        const std::int64_t tol = 2 * std::int64_t(r.arcs.size()) + 2;
        CHECK(true_cost >= bf[t]);
        CHECK(true_cost <= bf[t] + tol);
        CHECK(std::llabs(r.distance - bf[t]) <= tol);
      }
    }
  }
}

TEST_CASE("Johnson pass makes arcs non-negative where elevation alone cannot; exact vs Bellman-Ford") {
  fx::EnergySpec es_spec;
  es_spec.bev_decel_east = true;
  fx::World w(fx::GridSpec{.rows = 6, .cols = 6, .seed = 4}, es_spec);
  auto es = EnergySnapshot::load(w.energy_dir);
  TurnGraph tg = TurnGraph::build(*w.graph);
  CchIndex cch(tg, w.graph->version, "", 1, quiet);
  auto m = ProfileMetric::build(*w.graph, tg, *es, es->profile("car_bev"));
  LevelWeights lw = make_level_weights(tg, *m, 0.0);
  CHECK(lw.johnson_nodes > 0);
  CHECK_FALSE(lw.negative_cycle);
  CHECK(lw.clamped == 0);
  const auto raw = lw.arc_raw;
  const auto phi = lw.phi;
  const auto shift = lw.shift;
  auto lvl = cch.customize(std::move(lw));
  RoutingKit::CustomizableContractionHierarchyQuery q(lvl->metric);
  std::mt19937 rng(5);
  for (int k = 0; k < 40; ++k) {
    unsigned s = unsigned(rng() % tg.n_nodes), t = unsigned(rng() % tg.n_nodes);
    auto bf = bellman_ford(tg, raw, s, 0);
    PathResult r = cch.query(q, *lvl, {{s, shift[s] - phi[s]}}, {{t, phi[t] - shift[t]}});
    REQUIRE(r.found == (bf[t] != std::numeric_limits<std::int64_t>::max()));
    if (!r.found) continue;
    std::int64_t true_cost = 0;
    for (unsigned a : r.arcs) true_cost += raw[a];
    CHECK(true_cost <= bf[t] + 2 * std::int64_t(r.arcs.size()) + 2);
  }
}

TEST_CASE("a negative cycle falls back to clamping and is reported") {
  fx::EnergySpec es_spec;
  es_spec.straight_turn_energy_mj = -2.0;  // every straight-on turn returns 2 MJ: straight loops are negative
  fx::World w(fx::GridSpec{.rows = 4, .cols = 4, .seed = 5}, es_spec);
  auto es = EnergySnapshot::load(w.energy_dir);
  TurnGraph tg = TurnGraph::build(*w.graph);
  auto m = ProfileMetric::build(*w.graph, tg, *es, es->profile("car_bev"));
  LevelWeights lw = make_level_weights(tg, *m, 0.0);
  CHECK(lw.negative_cycle);
  CHECK(lw.clamped > 0);
  std::size_t neg = 0;
  for (std::size_t a = 0; a < tg.n_arcs(); ++a)
    if (lw.arc_raw[a] + lw.shift[tg.arc_head[a]] - lw.shift[tg.arc_tail[a]] + lw.phi[tg.arc_tail[a]] -
            lw.phi[tg.arc_head[a]] < -2)
      ++neg;
  CHECK(neg <= lw.clamped);
  CHECK_THROWS_AS(make_level_weights(tg, *m, 1.5), std::invalid_argument);
}
