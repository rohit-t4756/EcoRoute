# Research: predicting vehicle fuel, energy and CO2 per road segment

Compiled 2026-12-13 from a source-checked literature review. Evidence labels:
- **[Primary]**: the abstract, slides or official document was read.
- **[Secondary]**: the citation exists, but the details come from search snippets or citing papers.
- **[Not found]**: could not be verified.

## 1. Can it be predicted?

Yes, as an **expected value for a vehicle class on a segment under a traffic state** (a 5–15 minute window). It can't be predicted as the exact fuel use of one driver's trip. Three physical drivers dominate:

- **Power demand.** Vehicle Specific Power (VSP) combines rolling resistance, drag, acceleration and grade. Commonly cited light-duty form: VSP ≈ v·(1.1a + 9.81·grade + 0.132) + 0.000302·v³ (kW/t). Check the coefficients against Jiménez-Palacios (1999).
- **The speed profile on the segment.** Stops and acceleration events matter most; congestion acts mainly through them.
- **Powertrain efficiency.** Engine type, fuel, mass, model year.

| Input | Effect | Evidence |
|---|---|---|
| Grade / elevation | Large per segment, smaller per trip | Boriboonsomsin & Barth 2009: a hilly route used ~15–20% more fuel than a flat one [Secondary]. As reported by Ferreira et al. 2020: ignoring grade underestimates energy by 10–20% (Sentoff 2015) and by up to 3.2% at trip level (Frey) [Secondary] |
| Curvature | Only tight radii matter | Frontiers in Energy Research 2023: the radius still affecting cars in free flow is ≤ ~400 m. Two 2026 MDPI *Atmosphere* real-world studies (PEMS and OBD): horizontal alignment is minor next to vertical alignment and transient driving [Secondary] |
| Traffic / congestion | Large, through stop-and-go and idling | Built into COPERT (average speed) and MOVES (operating modes) |
| Vehicle specs, model year | Baseline efficiency | MOVES rates keyed by fuel, regulatory class and model-year group [Primary] |
| Temperature | Cold start, HVAC | COPERT cold-start corrections [Secondary]. Farrington & Rugh 2000: A/C cut mid-size fuel economy by >20%, for systems of that era [Secondary] |
| Wind, rain | Second order | — |

**Sources of uncertainty:**
- **Driver behaviour.** Eco-driving savings range from 3.5% to 40% across studies (Huang et al. 2018) [Secondary]. When ranking routes, a fixed driver multiplier mostly cancels.
- **Lab vs road.** ICCT found the EU gap grew from ~9% (2001) to 42% (2016) [Primary].
- **Fleet mismatch** when models are transferred between regions (Davis et al. 2005) [Primary].
- **Map and DEM noise.**
- **Non-additive effects:** cold start, junction stops, hybrid battery state.

**Accuracy reference.** RouteE slides report a 11.34% distance-weighted relative error per trip against vehicle-reported fuel (US data) [Primary]. Errors per segment are larger, and no verified figure exists for them.

## 2. Existing work

### Physics and regulatory models
| Model | Who, when | What | Link |
|---|---|---|---|
| VSP | Jiménez-Palacios, MIT PhD thesis, Feb 1999 | Power demand per unit mass | https://dspace.mit.edu/handle/1721.1/44505 |
| MOVES | US EPA (MOVES3 2020 → MOVES6 2026) | Each second binned into operating modes by speed and VSP (light-duty) or STP (heavy-duty) | https://www.epa.gov/sites/default/files/2020-11/documents/420r20019.pdf |
| COPERT | EMISIA / EEA | **Average-speed** model, g/km as a function of mean speed (not VSP) | https://copert.emisia.com/wp-content/uploads/2024/07/1.A.3.b.i-iv-Road-transport-2024.pdf |
| PHEM / HBEFA | TU Graz, since ~1999 | 1 Hz longitudinal dynamics plus engine maps (not VSP bins) | https://www.itna.tugraz.at/assets/files/areas/em/Phem_en.pdf |
| CMEM | UC Riverside (An et al. 1997; Barth et al.) | Modal power-demand model, >300 vehicles tested | https://onlinepubs.trb.org/onlinepubs/nchrp/nchrp_w122.pdf |
| IVE | Davis et al., TRR 1939, 2005 | Emissions model for developing-country fleets | https://journals.sagepub.com/doi/10.1177/0361198105193900118 |

### Eco-routing studies
| Study | Finding | Link |
|---|---|---|
| Ericsson, Larsson & Brundell-Freij, TR-C 14(6) 2006 | 46% of trips in Lund didn't take the most fuel-efficient route; ~8.2% saving (secondary) | https://doi.org/10.1016/j.trc.2006.10.001 |
| Ahn & Rakha, TR-D 13(3) 2008 | The faster highway route isn't always the lowest-energy one | https://doi.org/10.1016/j.trd.2008.01.005 |
| Boriboonsomsin et al., IEEE T-ITS 13(4) 2012 | Eco-routing that fuses historical and real-time traffic with an emissions model per link | https://researchgate.net/publication/260305181 |
| Boriboonsomsin & Barth, TRR 2139 2009 | Road grade effect on fuel | https://doi.org/10.3141/2139-03 |
| Ferreira, Rodrigues & Pinho, *Energies* 13(1) 2020 | Physics-based road energy-efficiency rating from vertical and horizontal geometry; 0.8% from a microscale VSP analysis (truck, A25) | https://www.mdpi.com/1996-1073/13/1/119 |

### ML and hybrid approaches
| Study | Method | Accuracy, and measured against what | Link |
|---|---|---|---|
| **RouteE** (NREL, Holden et al., SAE 2020-01-0939) | Real GPS drives (TSDC) → FASTSim → Random Forest. Link features: speed, distance, elevation, gradient, lanes, road class | 11.34% per trip vs reported fuel; net error over the test set ~0% (reference unclear). Powers Google Maps eco-routing (press) | https://doi.org/10.4271/2020-01-0939, slides https://docs.nlr.gov/docs/fy21osti/76921.pdf |
| **DEP** (Dib, Balac, Sciarretta; ETH Zurich + IFPEN; arXiv 2611.33179, preprint) | GRU trained on >1M synthetic trips (real GNSS speed profiles → MOBSim) | 0.35% CO2 and 1.87% NOx **vs SPG-M, a simulation model**; metric and scale not stated; accuracy "bounded by" MOBSim | https://arxiv.org/abs/2611.33179 |
| Alfaseeh, Djavadian, Farooq, TR-D ~2020 | LSTM per link; data synthesized by microsimulation + MOVES | vs simulation | — |
| Le Cornec et al., Sci. Total Env. 737, 2020 | ML on real-world measurements from 70 diesel vehicles (NOx) | <20% error (secondary) | https://doi.org/10.1016/j.scitotenv.2020.139625 |
| Sci. Rep. 15:3655 (2025); ETASR 16(1) 2026 | Tabular ML on the Canadian fuel-consumption **ratings** dataset | R² ≈ 0.98 (related studies) | https://doi.org/10.48084/etasr.15599 |

### Datasets
| Dataset | Content | Link |
|---|---|---|
| **VED** (Oh, LeBlanc, Peng, IEEE T-ITS 23(4) 2022) | 383 real cars (264 gasoline, 92 HEV, 27 PHEV/EV), 1 Hz GPS plus OBD fuel/energy, Nov 2017–Nov 2018; Apache-2.0 | https://github.com/gsoh/VED |
| **eVED** (Zhang et al., arXiv 2203.08630) | VED map-matched, with speed limits, elevation, signals, crossings, intersections | https://arxiv.org/abs/2203.08630 |

## 3. Scrutiny notes on claims that were checked

- "MOVES, PHEM and COPERT use VSP": **only MOVES** does. PHEM uses its own power and engine-map simulation; COPERT is an average-speed model.
- "DEP is within 0.35–2% of full microscopic simulations": it's compared with **SPG-M (a simulation)**, not with reality. It's an arXiv preprint, not MDPI.
- "MDPI *Atmosphere* GRU link-level study" and "*Frontiers in Environmental Science*": **[Not found]**. The closest match is *Frontiers in Energy Research* 2023.
- "R² 0.85–0.99 from vehicle specs and PEMS route data": those studies use **lab ratings**, and their inputs **include fuel-consumption ratings**. Since CO2 is roughly a constant multiple of fuel per fuel type, a near-perfect R² is close to trivial.
- "Typically within 5–15%": no source given. It's plausible at *trip* level (RouteE 11.34%) and unsupported at *segment* level.

## 4. Conclusions used in the redesign

1. Use a physics backbone with parameters per vehicle class.
2. Build synthetic inputs from **real** speed traces, never idealized cycles.
3. Train ML on real data as a **residual** (real − physics), which keeps the causal structure in the physics.
4. Hold out real measurements entirely. Report "vs generator" and "vs reality" separately.
5. Without real data, call the ML a **surrogate**, and use it only if speed requires it.
6. Fuel → CO2 is chemistry: CO2 = fuel mass × carbon fraction × 44.01/12.011 (EPA: 8,887 g/US gal gasoline, 10,180 g/US gal diesel). Predict fuel or energy, not CO2.
7. Engine temperature beyond warm-up, "engine stress" and transmission wear **can't** be inferred from road, car and weather inputs. The only proxy is stop count, display-only.
