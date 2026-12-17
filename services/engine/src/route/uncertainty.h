// Uncertainty of route totals and of savings between routes.
//   per edge     sd_e = (p90 - p10) / 2.563, scaled by the driven fraction; edges independent
//   route total  sd^2 = sum_e (f_e sd_e)^2 + (|total| sigma_sys)^2
//   savings      Delta = impact(F) - impact(A); sd^2 = sum_e ((f_A(e) - f_F(e)) sd_e)^2 + (|Delta| sigma_sys)^2,
//                so edges both routes drive cancel (the symmetric difference A delta F remains),
//                and the systematic model error, common to both, only scales the difference
//   eco label    Delta > 0 and Delta - z sd >= max(min_abs, min_frac * impact(F))
#pragma once
#include <cmath>
#include <vector>

#include "route/evaluate.h"

namespace ecoroute {

constexpr double kZ90 = 1.2815515655446004;  // one-sided 90 % (the p10 / p90 points)

struct Interval {
  double mean = 0, sd = 0, lo = 0, hi = 0;
};

inline Interval interval(double mean, double edge_var, double sigma_sys, double z = kZ90) {
  Interval i;
  i.mean = mean;
  i.sd = std::sqrt(edge_var + (std::fabs(mean) * sigma_sys) * (std::fabs(mean) * sigma_sys));
  i.lo = mean - z * i.sd;
  i.hi = mean + z * i.sd;
  return i;
}

struct Saving {
  double delta = 0, sd = 0, lower = 0;
};

// savings of route a against reference route f (positive = a has the lower impact)
Saving saving_vs(const RouteEval& a, const RouteEval& f, const std::vector<double>& node_sd, double sigma_sys,
                 double z = kZ90);

struct EcoRule {
  double z = kZ90, min_saving_frac = 0.03, min_saving_abs = 0.0;
};
bool eco_label(const Saving& s, double reference_impact, const EcoRule& rule);

}  // namespace ecoroute
