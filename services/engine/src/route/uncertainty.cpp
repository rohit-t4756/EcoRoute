#include "route/uncertainty.h"

#include <algorithm>
#include <unordered_map>

namespace ecoroute {

Saving saving_vs(const RouteEval& a, const RouteEval& f, const std::vector<double>& node_sd, double sigma_sys,
                 double z) {
  std::unordered_map<unsigned, double> diff;
  for (const EdgeUse& u : a.uses) diff[u.edge] += u.frac;
  for (const EdgeUse& u : f.uses) diff[u.edge] -= u.frac;
  double var = 0;
  for (const auto& [e, d] : diff) var += (d * node_sd[e]) * (d * node_sd[e]);
  Saving s;
  s.delta = f.impact - a.impact;
  s.sd = std::sqrt(var + (std::fabs(s.delta) * sigma_sys) * (std::fabs(s.delta) * sigma_sys));
  s.lower = s.delta - z * s.sd;
  return s;
}

bool eco_label(const Saving& s, double reference_impact, const EcoRule& rule) {
  const double need = std::max(rule.min_saving_abs, rule.min_saving_frac * std::fabs(reference_impact));
  return s.delta > 0 && s.lower >= need;
}

}  // namespace ecoroute
