#include "metric/metric.h"

#include <algorithm>
#include <stdexcept>

namespace ecoroute {
namespace {
double median(std::vector<double> v) {
  if (v.empty()) return 0.0;
  auto mid = v.begin() + v.size() / 2;
  std::nth_element(v.begin(), mid, v.end());
  return *mid;
}
}  // namespace

std::shared_ptr<const ProfileMetric> ProfileMetric::build(const Graph& g, const TurnGraph& tg,
                                                          const EnergySnapshot& es, const ProfileInfo& p) {
  auto m = std::make_shared<ProfileMetric>();
  m->profile = p.id;
  m->channels = p.channels;
  bool co2 = !p.channels.empty();
  for (int r : p.channels) co2 = co2 && es.channels[r].co2_g_per_mj.has_value();
  m->impact_kind = co2 ? "co2_g" : "energy_mj";
  for (int r : p.channels) m->channel_factor.push_back(co2 ? *es.channels[r].co2_g_per_mj : 1.0);

  const std::size_t n = g.n_edges;
  m->node_time.resize(n);
  m->node_time_sd.resize(n);
  m->node_impact.assign(n, 0.0);
  m->node_impact_sd.assign(n, 0.0);
  for (std::size_t e = 0; e < n; ++e) {
    m->node_time[e] = es.time_mean[e];
    m->node_time_sd[e] = std::max(0.0, double(es.time_p90[e]) - es.time_p10[e]) / kP10P90Width;
  }
  for (std::size_t k = 0; k < p.channels.size(); ++k) {
    const float* mean = es.energy_mean.row(p.channels[k]);
    const float* p10 = es.energy_p10.row(p.channels[k]);
    const float* p90 = es.energy_p90.row(p.channels[k]);
    const double f = m->channel_factor[k];
    for (std::size_t e = 0; e < n; ++e) {
      m->node_impact[e] += f * mean[e];
      m->node_impact_sd[e] += f * std::max(0.0, double(p90[e]) - p10[e]) / kP10P90Width;
    }
  }
  m->arc_time_delta.resize(tg.n_arcs());
  m->arc_impact_delta.assign(tg.n_arcs(), 0.0);
  for (std::size_t a = 0; a < tg.n_arcs(); ++a) m->arc_time_delta[a] = es.turn_time_delta[tg.arc_turn[a]];
  for (std::size_t k = 0; k < p.channels.size(); ++k) {
    const float* d = es.turn_energy_delta.row(p.channels[k]);
    for (std::size_t a = 0; a < tg.n_arcs(); ++a) m->arc_impact_delta[a] += m->channel_factor[k] * d[tg.arc_turn[a]];
  }
  std::vector<double> t, c;
  for (std::size_t e = 0; e < n; ++e) {
    double km = g.edge_length_m[e] / 1000.0;
    if (km < 0.001) continue;
    t.push_back(m->node_time[e] / km);
    if (m->node_impact[e] > 0) c.push_back(m->node_impact[e] / km);
  }
  m->t_ref_per_km = median(t);
  m->impact_ref_per_km = median(c);
  if (!(m->t_ref_per_km > 0) || !(m->impact_ref_per_km > 0))
    throw std::runtime_error("profile " + p.id + ": no positive reference time or impact per km");
  return m;
}

std::size_t ProfileMetric::bytes() const {
  return 8 * (node_time.size() * 4 + arc_time_delta.size() * 2);
}

}  // namespace ecoroute
