# Traffic-state model card (5c5f437f584db445)

**Validation status:** real labels (VED, one recorded region); holdout-validated there; transfer to other regions unvalidated.

Vehicle-independent traffic descriptors per directed edge, conditioned on the turn taken out of the edge, the local hour of week and the weather. LightGBM: a mean model and p10/p50/p90 quantile models per descriptor.

## Data

- Real VED traversals (Phase 4) on graph `be713c6c62873299`, holdout manifest `d6367c4c36f88ee0`.
- Training rows 1,284,101 (305 vehicles); early stopping on 405,675 rows (spatial blocks: 20% of the training grid cells).
- Dataset sha256 `e66620991e1d44cd…`, LightGBM 4.7.0.

## Targets

| descriptor | meaning | mean objective |
|---|---|---|
| `pace_ratio` | travel time / free-flow time (free-flow = edge maxspeed) | regression |
| `stops` | stop events (< 0.5 m/s) starting on the edge | poisson |
| `idle_s` | seconds below 0.5 m/s on the edge | poisson |
| `pke_per_m` | positive kinetic energy per metre [m/s²] | regression |
| `speed_spread` | std of 1 Hz speed / free-flow speed | regression |

## Holdout results

Weighted by edge length (clipped 5–500 m). Lower is better for MAE and pinball; coverage of [p10, p90] should be near 0.80. MAE of a *mean* model is not its target loss (MAE is minimised by the median), so free-flow can score a lower MAE while being strongly biased.

**Travel time.** *Total bias*: Σ predicted mean time ÷ Σ measured time − 1 over all rows (what matters for expected route time). Chains: matched chains of at least 500 m; RMSE ÷ mean chain time; the median |relative error| rewards predicting the typical (often near-free-flow) trip rather than the expected time.

### vehicle (475,878 rows, 78 vehicles)

| descriptor | provider | MAE | bias | pinball p10 / p50 / p90 | coverage |
|---|---|---|---|---|---|
| `pace_ratio` | learned | 0.499 | 0.0343 | 0.053 / 0.192 / 0.215 | 0.81 |
| `pace_ratio` | class_average | 0.558 | 0.0211 | 0.0565 / 0.216 / 0.259 | 0.81 |
| `pace_ratio` | free_flow | 0.441 | -0.34 | 0.0844 / 0.22 / 0.357 | 0.00 |
| `stops` | learned | 0.0489 | 0.00117 | 0.00276 / 0.0138 / 0.0209 | 0.98 |
| `stops` | class_average | 0.0537 | -2.67e-05 | 0.00276 / 0.0138 / 0.0248 | 0.97 |
| `stops` | free_flow | 0.0276 | -0.0276 | 0.00276 / 0.0138 / 0.0249 | 0.97 |
| `idle_s` | learned | 0.999 | 0.0519 | 0.0545 / 0.272 / 0.449 | 0.98 |
| `idle_s` | class_average | 1.08 | 0.0274 | 0.0545 / 0.272 / 0.49 | 0.97 |
| `idle_s` | free_flow | 0.545 | -0.545 | 0.0545 / 0.272 / 0.49 | 0.97 |
| `pke_per_m` | learned | 0.315 | 0.012 | 0.0348 / 0.14 / 0.0973 | 0.86 |
| `pke_per_m` | class_average | 0.35 | 0.0102 | 0.0351 / 0.154 / 0.125 | 0.90 |
| `pke_per_m` | free_flow | 0.351 | -0.351 | 0.0351 / 0.175 / 0.315 | 0.28 |
| `speed_spread` | learned | 0.0399 | 0.00308 | 0.00491 / 0.0178 / 0.0119 | 0.78 |
| `speed_spread` | class_average | 0.0444 | 0.000137 | 0.00523 / 0.0199 / 0.0156 | 0.79 |
| `speed_spread` | free_flow | 0.0552 | -0.0552 | 0.00552 / 0.0276 / 0.0497 | 0.03 |

| travel time | total bias (all rows) | chains | chain total bias | chain RMSE / mean | median abs rel err | p90 abs rel err |
|---|---|---|---|---|---|---|
| learned | +0.026 | 10,578 | +0.025 | 0.328 | 0.168 | 0.441 |
| class_average | +0.029 | 10,578 | +0.033 | 0.383 | 0.214 | 0.488 |
| free_flow | -0.237 | 10,578 | -0.237 | 0.503 | 0.181 | 0.456 |

### month (212,399 rows, 199 vehicles)

| descriptor | provider | MAE | bias | pinball p10 / p50 / p90 | coverage |
|---|---|---|---|---|---|
| `pace_ratio` | learned | 0.472 | 0.0334 | 0.051 / 0.182 / 0.202 | 0.79 |
| `pace_ratio` | class_average | 0.545 | 0.0532 | 0.0545 / 0.205 / 0.244 | 0.80 |
| `pace_ratio` | free_flow | 0.415 | -0.304 | 0.0857 / 0.207 / 0.329 | 0.00 |
| `stops` | learned | 0.0439 | 0.00107 | 0.00248 / 0.0124 / 0.0188 | 0.98 |
| `stops` | class_average | 0.0512 | 0.00313 | 0.00248 / 0.0124 / 0.0222 | 0.98 |
| `stops` | free_flow | 0.0248 | -0.0248 | 0.00248 / 0.0124 / 0.0223 | 0.98 |
| `idle_s` | learned | 0.922 | 0.0343 | 0.051 / 0.255 / 0.418 | 0.98 |
| `idle_s` | class_average | 1.05 | 0.0627 | 0.051 / 0.255 / 0.458 | 0.98 |
| `idle_s` | free_flow | 0.51 | -0.51 | 0.051 / 0.255 / 0.459 | 0.98 |
| `pke_per_m` | learned | 0.32 | 0.00352 | 0.0357 / 0.144 / 0.0998 | 0.85 |
| `pke_per_m` | class_average | 0.355 | 0.00279 | 0.036 / 0.159 / 0.127 | 0.90 |
| `pke_per_m` | free_flow | 0.36 | -0.36 | 0.036 / 0.18 / 0.324 | 0.28 |
| `speed_spread` | learned | 0.039 | 0.00189 | 0.00498 / 0.0176 / 0.0117 | 0.79 |
| `speed_spread` | class_average | 0.0453 | 0.000617 | 0.00534 / 0.0202 / 0.0157 | 0.79 |
| `speed_spread` | free_flow | 0.0568 | -0.0568 | 0.00568 / 0.0284 / 0.0511 | 0.03 |

| travel time | total bias (all rows) | chains | chain total bias | chain RMSE / mean | median abs rel err | p90 abs rel err |
|---|---|---|---|---|---|---|
| learned | +0.022 | 4,594 | +0.019 | 0.288 | 0.161 | 0.421 |
| class_average | +0.053 | 4,594 | +0.054 | 0.344 | 0.215 | 0.503 |
| free_flow | -0.217 | 4,594 | -0.218 | 0.459 | 0.168 | 0.435 |

### space (401,642 rows, 296 vehicles)

| descriptor | provider | MAE | bias | pinball p10 / p50 / p90 | coverage |
|---|---|---|---|---|---|
| `pace_ratio` | learned | 0.503 | 0.129 | 0.0486 / 0.174 / 0.186 | 0.76 |
| `pace_ratio` | class_average | 0.526 | 0.122 | 0.0497 / 0.184 / 0.21 | 0.79 |
| `pace_ratio` | free_flow | 0.37 | -0.241 | 0.0885 / 0.185 / 0.282 | 0.00 |
| `stops` | learned | 0.0421 | 0.00433 | 0.00207 / 0.0103 / 0.0185 | 0.98 |
| `stops` | class_average | 0.0483 | 0.0082 | 0.00207 / 0.0103 / 0.0186 | 0.98 |
| `stops` | free_flow | 0.0207 | -0.0207 | 0.00207 / 0.0103 / 0.0186 | 0.98 |
| `idle_s` | learned | 0.851 | 0.171 | 0.0377 / 0.189 / 0.354 | 0.98 |
| `idle_s` | class_average | 0.953 | 0.226 | 0.0377 / 0.189 / 0.34 | 0.98 |
| `idle_s` | free_flow | 0.377 | -0.377 | 0.0377 / 0.189 / 0.34 | 0.98 |
| `pke_per_m` | learned | 0.322 | 0.0286 | 0.0329 / 0.141 / 0.104 | 0.85 |
| `pke_per_m` | class_average | 0.341 | 0.0373 | 0.0331 / 0.146 / 0.121 | 0.92 |
| `pke_per_m` | free_flow | 0.331 | -0.331 | 0.0331 / 0.166 / 0.298 | 0.28 |
| `speed_spread` | learned | 0.0452 | 0.00894 | 0.00535 / 0.0195 / 0.0131 | 0.75 |
| `speed_spread` | class_average | 0.0499 | 0.00385 | 0.00569 / 0.0221 / 0.017 | 0.76 |
| `speed_spread` | free_flow | 0.0574 | -0.0574 | 0.00574 / 0.0287 / 0.0516 | 0.04 |

| travel time | total bias (all rows) | chains | chain total bias | chain RMSE / mean | median abs rel err | p90 abs rel err |
|---|---|---|---|---|---|---|
| learned | +0.095 | 14,876 | +0.098 | 0.364 | 0.229 | 0.543 |
| class_average | +0.087 | 14,876 | +0.105 | 0.401 | 0.285 | 0.577 |
| free_flow | -0.196 | 14,876 | -0.185 | 0.463 | 0.140 | 0.420 |

### all_holdout (1,089,919 rows, 376 vehicles)

| descriptor | provider | MAE | bias | pinball p10 / p50 / p90 | coverage |
|---|---|---|---|---|---|
| `pace_ratio` | learned | 0.495 | 0.0675 | 0.051 / 0.184 / 0.202 | 0.79 |
| `pace_ratio` | class_average | 0.544 | 0.0631 | 0.0537 / 0.203 / 0.239 | 0.80 |
| `pace_ratio` | free_flow | 0.411 | -0.298 | 0.0861 / 0.205 / 0.325 | 0.00 |
| `stops` | learned | 0.0455 | 0.00227 | 0.00246 / 0.0123 / 0.0196 | 0.98 |
| `stops` | class_average | 0.0513 | 0.00352 | 0.00246 / 0.0123 / 0.0221 | 0.98 |
| `stops` | free_flow | 0.0246 | -0.0246 | 0.00246 / 0.0123 / 0.0221 | 0.98 |
| `idle_s` | learned | 0.931 | 0.0907 | 0.0478 / 0.239 / 0.409 | 0.98 |
| `idle_s` | class_average | 1.03 | 0.105 | 0.0478 / 0.239 / 0.431 | 0.98 |
| `idle_s` | free_flow | 0.478 | -0.478 | 0.0478 / 0.239 / 0.431 | 0.98 |
| `pke_per_m` | learned | 0.319 | 0.0162 | 0.0343 / 0.141 / 0.1 | 0.86 |
| `pke_per_m` | class_average | 0.348 | 0.0183 | 0.0345 / 0.152 / 0.124 | 0.91 |
| `pke_per_m` | free_flow | 0.345 | -0.345 | 0.0345 / 0.173 / 0.311 | 0.28 |
| `speed_spread` | learned | 0.0416 | 0.00489 | 0.00508 / 0.0183 / 0.0123 | 0.77 |
| `speed_spread` | class_average | 0.0465 | 0.00153 | 0.00541 / 0.0207 / 0.0161 | 0.78 |
| `speed_spread` | free_flow | 0.0563 | -0.0563 | 0.00563 / 0.0281 / 0.0507 | 0.03 |

| travel time | total bias (all rows) | chains | chain total bias | chain RMSE / mean | median abs rel err | p90 abs rel err |
|---|---|---|---|---|---|---|
| learned | +0.049 | 30,048 | +0.048 | 0.344 | 0.194 | 0.496 |
| class_average | +0.054 | 30,048 | +0.061 | 0.398 | 0.246 | 0.538 |
| free_flow | -0.219 | 30,048 | -0.216 | 0.511 | 0.158 | 0.435 |

## Feature importance (pace_ratio mean, share of gain)

`control_to` 25%, `length_m` 13%, `lanes` 12%, `grade_var` 8%, `maxspeed_kmh` 7%, `mean_grade` 4%, `highway` 4%, `turn_out` 3%, `deg_out_to` 3%, `deg_out_from` 3%

## Limitations

- Labels come from one recorded region (VED's), so transfer to other road networks, driving cultures and traffic levels is **unvalidated**. A live-feed `TrafficProvider` can replace it.
- Free-flow speed is the OSM maxspeed or the graph builder's global default table (an unsourced assumption), so `pace_ratio` inherits any maxspeed error.
- The conditioning turn is the turn out of the edge; the turn into it is not a feature.
- Hour-of-week patterns ignore public holidays and events. Rows at the end of a matched chain have an unknown turn; serving should always give the turn.
- Quantile crossing is removed by sorting; quantiles are per traversal, not per route.
## Findings (written by hand on 2026-12-16, from this evaluation and the v1 run)

- **Expected travel time:** the model is close to unbiased on new vehicles (+2.6 %) and on new months (+2.2 %). It has the lowest chain RMSE on every holdout. Free-flow time (OSM maxspeed) underestimates travel time by 20–24 %.
- **Unseen roads (spatial holdout):** the model overestimates time by +9.5 %, about the same as the per-class average (+8.7 %), though with a lower RMSE (0.36 vs 0.40).
  - Most of the excess comes from 4 of the 26 held-out 1 km cells (+18 to +37 % there), notably 64 km/h secondary and primary arterials that run ~30 % faster than training roads with the same OSM attributes. That is road-specific behaviour (signal timing and coordination, access density) that no OSM tag records.
  - Treat **±10 % on expected time as the systematic uncertainty of transfer to unseen roads,** before any transfer to other regions, which is unvalidated. Phase 7/8 uncertainty should carry it.
- **Free-flow's lower median |relative error| on the spatial holdout isn't a win.** It comes from predicting the typical near-free-flow trip; its total bias is −20 %. For route weights the mean is the right estimand.
- **v1 → v2:**
  - v1 used vehicle-grouped early stopping, 63 leaves, 200 rows per leaf and lr 0.05, ran up to 3,000 rounds and took ~95 min to train. It memorised edges and gave +11.9 % on the spatial holdout.
  - v2 uses spatial-block early stopping and stronger regularisation. It stops after 1–500 rounds and trains in minutes.
  - Neighbourhood-density features (junction and signal density within 250 m–1 km) were tried and made transfer worse, so they aren't used.
- **Stops and idle quantiles:** most edges have none, so p10 and p50 are 0 and the inclusive [p10, p90] coverage (0.98) is inflated. Use the mean (Poisson) models for these.

