#include "objective/objective.h"

#include <algorithm>
#include <deque>
#include <cmath>
#include <limits>
#include <stdexcept>

#include <routingkit/constants.h>

namespace ecoroute {

double objective_node(const ProfileMetric& m, std::size_t e, double p) {
  return p * m.node_time[e] / m.t_ref_per_km + (1 - p) * m.node_impact[e] / m.impact_ref_per_km;
}

double objective_arc_delta(const ProfileMetric& m, std::size_t a, double p) {
  return p * m.arc_time_delta[a] / m.t_ref_per_km + (1 - p) * m.arc_impact_delta[a] / m.impact_ref_per_km;
}

LevelWeights make_level_weights(const TurnGraph& tg, const ProfileMetric& m, double p, const ObjectiveConfig& cfg) {
  if (!(p >= 0.0 && p <= 1.0)) throw std::invalid_argument("p must be in [0, 1]");
  const std::size_t na = tg.n_arcs(), nn = tg.n_nodes;
  // A turn delta belongs to the in-edge (the tail): braking for the turn, often negative. Pricing an
  // arc as o(head) + delta lets a short head edge go negative, which no elevation potential can fix.
  // Exact reformulation: m(e) = the cheapest delta out of e moves into e's own cost, arcs keep
  // delta - m(tail) >= 0. Along a path this telescopes to the true total + m(last) - m(first); the
  // engine's source/target offsets add m(first) and subtract m(last).
  std::vector<double> shift(nn, 0.0);
  for (std::size_t e = 0; e < nn; ++e) {
    if (tg.first_out[e] == tg.first_out[e + 1]) continue;
    double lo = std::numeric_limits<double>::infinity();
    for (unsigned a = tg.first_out[e]; a < tg.first_out[e + 1]; ++a) lo = std::min(lo, objective_arc_delta(m, a, p));
    shift[e] = lo;
  }
  std::vector<double> raw(na), true_raw(na);
  for (std::size_t a = 0; a < na; ++a) {
    const unsigned h = tg.arc_head[a];
    true_raw[a] = objective_node(m, h, p) + objective_arc_delta(m, a, p);
    raw[a] = true_raw[a] + shift[h] - shift[tg.arc_tail[a]];
  }

  auto negatives = [&](double k) {
    std::size_t c = 0;
    for (std::size_t a = 0; a < na; ++a)
      if (raw[a] - k * tg.node_dz[tg.arc_head[a]] < 0) ++c;
    return c;
  };
  bool any_negative = false;
  double lo = 0.0, hi = std::numeric_limits<double>::infinity();
  for (std::size_t a = 0; a < na; ++a) {
    double dz = tg.node_dz[tg.arc_head[a]];
    if (raw[a] < 0) any_negative = true;
    if (dz < -cfg.min_dz_m) lo = std::max(lo, -raw[a] / -dz);
    if (dz > cfg.min_dz_m) hi = std::min(hi, raw[a] / dz);
  }
  double kappa = 0.0;
  if (any_negative) {
    if (lo <= hi) {
      kappa = lo;
    } else {
      double best = 0.0;
      std::size_t best_n = negatives(0.0);
      for (double k : {lo, std::max(0.0, hi)}) {
        std::size_t c = negatives(k);
        if (c < best_n) best = k, best_n = c;
      }
      kappa = best;
    }
  }

  LevelWeights w;
  w.p = p;
  w.kappa = kappa;
  // What the elevation term leaves negative (regen from deceleration, surrogate noise) gets an exact
  // per-node potential d (Johnson): SPFA from a virtual source with d = 0 everywhere, so only tails
  // of negative arcs can start. d(head) <= d(tail) + red(a) makes red + d(tail) - d(head) >= 0. A
  // negative cycle makes this impossible: then d = 0 and the remaining negative arcs are clamped.
  std::vector<double> red(na), d(nn, 0.0);
  for (std::size_t a = 0; a < na; ++a) red[a] = raw[a] - kappa * tg.node_dz[tg.arc_head[a]];
  {
    // negative-cycle detection: every nn relaxations, look for a cycle in the parent graph (a
    // parent cycle exists iff a negative cycle was found); O(n) each, so detection is fast
    constexpr unsigned kNone = ~0u;
    std::vector<unsigned> parent(nn, kNone), walk(nn, kNone);
    auto parent_cycle = [&]() {
      std::fill(walk.begin(), walk.end(), kNone);
      for (unsigned s = 0; s < nn; ++s) {
        unsigned x = s;
        while (x != kNone && walk[x] == kNone) {
          walk[x] = s;
          x = parent[x];
        }
        if (x != kNone && walk[x] == s) return true;
      }
      return false;
    };
    std::size_t relaxations = 0;
    std::vector<char> queued(nn, 0), touched(nn, 0);
    std::deque<unsigned> q;
    for (std::size_t a = 0; a < na; ++a)
      if (red[a] < 0 && !queued[tg.arc_tail[a]]) {
        queued[tg.arc_tail[a]] = 1;
        q.push_back(tg.arc_tail[a]);
      }
    while (!q.empty() && !w.negative_cycle) {
      const unsigned u = q.front();
      q.pop_front();
      queued[u] = 0;
      for (unsigned a = tg.first_out[u]; a < tg.first_out[u + 1]; ++a) {
        const unsigned h = tg.arc_head[a];
        const double nd = d[u] + red[a];
        if (nd < d[h] - 1e-12) {
          d[h] = nd;
          touched[h] = 1;
          parent[h] = u;
          if (++relaxations % nn == 0 && parent_cycle()) {
            w.negative_cycle = true;
            break;
          }
          if (!queued[h]) {
            queued[h] = 1;
            q.push_back(h);
          }
        }
      }
    }
    if (!w.negative_cycle && parent_cycle()) w.negative_cycle = true;
    if (w.negative_cycle) d.assign(nn, 0.0);
    else w.johnson_nodes = std::size_t(std::count(touched.begin(), touched.end(), 1));
  }
  std::vector<double> rw(na);
  double total = 0.0;
  for (std::size_t a = 0; a < na; ++a) {
    rw[a] = red[a] + d[tg.arc_tail[a]] - d[tg.arc_head[a]];
    total += std::max(0.0, rw[a]);
  }
  const double limit = double(RoutingKit::inf_weight) / 4;
  w.scale = cfg.scale;
  while (w.scale * total >= limit && w.scale > 1e-9) w.scale /= 2;
  if (w.scale * total >= limit) throw std::overflow_error("objective weights cannot be scaled into 32 bits");

  w.arc.resize(na);
  w.arc_raw.resize(na);
  for (std::size_t a = 0; a < na; ++a) {
    long long v = std::llround(w.scale * rw[a]);
    if (v < 0) {
      ++w.clamped;
      v = 0;
    }
    w.arc[a] = unsigned(v);
    w.arc_raw[a] = std::llround(w.scale * true_raw[a]);
  }
  w.node.resize(nn);
  w.phi.resize(nn);
  w.shift.resize(nn);
  // along arc in -> out, z(head of in) = z(tail of out), so phi(in) - phi(out) = -kappa * dz(out) + d(in) - d(out)
  for (std::size_t e = 0; e < nn; ++e) {
    w.node[e] = std::llround(w.scale * objective_node(m, e, p));
    w.phi[e] = std::llround(w.scale * (kappa * tg.node_z_head[e] + d[e]));
    w.shift[e] = std::llround(w.scale * shift[e]);
  }
  return w;
}

}  // namespace ecoroute
