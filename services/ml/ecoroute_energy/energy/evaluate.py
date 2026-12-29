"""Phase 6 evaluation harness and decision gate.

Two reports, never mixed:
  vs generator  serving paths against the physics generator's labels on HOLDOUT chains of the
                generator set (sampled profiles and weather): how well the surrogate / the direct
                generator reproduce physics on real traces.
  vs reality    every method against MEASURED energy on the holdout splits of the reality table
                (warm traversals, fuel measured by OBD fuel rate or MAF), per comparison group.
                Serving-time methods see only what a router has (graph, time, weather, profile,
                traffic-model predictions); "oracle trace" methods run physics on the vehicle's own
                recorded speed trace and are diagnostics of the vehicle model, not serving paths.

Energy is compared as total onboard energy (fuel LHV + net battery terminal energy, MJ).
Metrics: chain-level (chains >= MIN_CHAIN_M of warm measured traversals) total bias and nMAE
(sum |pred - real| / sum real), traversal-level nMAE, per-vehicle bias and sigma_sys (RMS of
per-vehicle bias over vehicles), pairwise ranking accuracy and regret, interval coverage.
Confidence intervals: vehicle-cluster bootstrap.

Gate (recorded in the model card and validation file):
  serving path  the surrogate only if the direct generator misses the compute budget AND the
                surrogate is not significantly worse vs reality (vehicle split, chain nMAE,
                bootstrap CI of surrogate - direct with lower bound <= 0); else the direct generator.
  residual      per group, only if the bootstrap CI of the chain-nMAE improvement on the vehicle
                split excludes 0 (lower bound > 0) with >= MIN_HOLDOUT_VEHICLES held-out vehicles.
"""
from __future__ import annotations

import json
import math
import time
from pathlib import Path

import numpy as np
import pandas as pd

from ..constants import R_DRY_AIR
from ..physics import Weather
from ..profiles import Profile, load_profile, profile_ids
from ..traffic.features import FEATURES as TRAFFIC_FEATURES
from . import features as F
from .calibrate import by_group
from .direct import edge_energy
from .models import Residual, Surrogate, residual_rows
from .vehicles import CARRIERS, PROFILE_FEATURES, family_of, profile_features, ved_profile

SCHEMA = "ecoroute.energy-evaluation/1"
MIN_CHAIN_M = 500.0
MIN_HOLDOUT_VEHICLES = 3
N_BOOT = 1000
PAIR_LENGTH_TOL = 0.2
MAX_PAIRS = 20000
GROUP_FAMILY = {"ice": "ice", "hev": "hev", "phev_cs": "hev", "phev_cd": "phev_cd", "bev": "bev"}
GROUP_POWERTRAIN = {"ice": "petrol", "hev": "hev", "phev_cs": "phev_cs", "phev_cd": "phev_cd", "bev": "bev"}
VALIDATED_CLASSES = ("car_small", "car_medium", "car_large", "suv", "light_truck")
# PROVISIONAL compute budget (the schedule is infrastructure, to be set with the user): one cycle
# over a reference graph for every profile within the cycle time on the given cores.
BUDGET = {"reference_edges": 1_000_000, "cycle_s": 900.0, "cores": 8, "status": "provisional"}
SPLITS = ("vehicle", "month", "space")


# ------------------------------------------------------------------------------------------ helpers

def weather_from_features(x: pd.DataFrame, bearing_deg: np.ndarray) -> list[Weather]:
    """Weather objects reproducing a feature row's physics inputs (air density -> dry-air pressure;
    headwind -> a wind direction relative to the edge bearing)."""
    t = x["temp_c"].to_numpy(float)
    rho = x["rho_kg_m3"].to_numpy(float)
    wind = x["wind_ms"].to_numpy(float)
    head = x["headwind_ms"].to_numpy(float)
    p = rho * R_DRY_AIR * (t + 273.15)
    rel = np.degrees(np.arccos(np.clip(np.divide(head, wind, out=np.zeros_like(head), where=wind > 0), -1, 1)))
    frm = (np.asarray(bearing_deg, float) + rel) % 360
    pr, sn, so = (x[c].to_numpy(float) for c in ("precip_mm_h", "snowfall_cm_h", "solar_w_m2"))
    return [Weather(temp_c=t[i], pressure_pa=p[i], rel_humidity=0.0, wind_ms=wind[i], wind_from_deg=frm[i],
                    precip_mm_h=pr[i], snowfall_cm_h=sn[i], solar_w_m2=so[i]) for i in range(len(x))]


def profile_from_features(pid: str, row) -> Profile:
    """The jittered generator profile of a generator-set row, from its stored profile features."""
    base = load_profile(pid)
    over = {k: float(row[k]) for k in ("mass_kg", "cda_m2", "crr0", "rated_kw", "base_aux_w") if k in base.params}
    for k in ("eta_indicated", "motor_eff", "regen_eff"):
        if k in base.params:
            over[k] = float(row[k])
    if "idle_fuel_kw_per_l" in base.params:
        over["idle_fuel_kw_per_l"] = float(row["idle_fuel_kw"]) / base.displacement_l
    return load_profile(pid, over)


def nmae(pred, real) -> float:
    real = np.asarray(real, float)
    return float(np.sum(np.abs(np.asarray(pred, float) - real)) / np.sum(np.abs(real)))


def chain_table(d: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    g = d.groupby("chain").agg(veh_id=("veh_id", "first"), split=("split", "first"), m=("match_length_m", "sum"),
                               real=("real", "sum"), **{c: (c, "sum") for c in cols})
    return g[g["m"] >= MIN_CHAIN_M].reset_index()


def _ranking(ch: pd.DataFrame, col: str, rng: np.random.Generator) -> dict:
    """Pairs of chains of one vehicle with lengths within PAIR_LENGTH_TOL: is the lower-energy-per-km
    chain predicted as lower, and the regret of choosing by the prediction."""
    acc, reg = [], []
    for _, g in ch.groupby("veh_id"):
        if len(g) < 2:
            continue
        g = g.sort_values("m")
        m, r, p = g["m"].to_numpy(), g["real"].to_numpy() / g["m"].to_numpy(), g[col].to_numpy() / g["m"].to_numpy()
        for i in range(len(g)):
            j = np.arange(i + 1, len(g))
            j = j[m[j] <= m[i] * (1 + PAIR_LENGTH_TOL)]
            for k in j:
                if r[i] == r[k]:
                    continue
                right = (p[i] < p[k]) == (r[i] < r[k])
                acc.append(right)
                best = min(r[i], r[k])
                chosen = r[i] if p[i] < p[k] else r[k]
                reg.append((chosen - best) / best if best > 0 else np.nan)  # regret only for positive energy
    if not acc:
        return {"pairs": 0}
    acc, reg = np.array(acc), np.array(reg)
    if len(acc) > MAX_PAIRS:
        idx = rng.choice(len(acc), MAX_PAIRS, replace=False)
        acc, reg = acc[idx], reg[idx]
    return {"pairs": int(len(acc)), "accuracy": float(acc.mean()),
            "regret_mean": float(np.nanmean(reg)) if np.isfinite(reg).any() else None}


def metrics(d: pd.DataFrame, ch: pd.DataFrame, col: str, rng) -> dict:
    """d: traversal rows with real + col; ch: chain_table."""
    pv = ch.groupby("veh_id")[["real", col]].sum()
    vb = pv[col] / pv["real"] - 1
    long = d["match_length_m"] >= 50
    return {
        "traversals": int(len(d)), "chains": int(len(ch)), "vehicles": int(d["veh_id"].nunique()),
        "km": float(d["match_length_m"].sum() / 1e3),
        "total_bias": float(ch[col].sum() / ch["real"].sum() - 1) if len(ch) else None,
        "chain_nmae": nmae(ch[col], ch["real"]) if len(ch) else None,
        "traversal_nmae_ge50m": nmae(d.loc[long, col], d.loc[long, "real"]) if long.any() else None,
        "vehicle_bias_rms": float(np.sqrt(np.mean(vb ** 2))) if len(vb) else None,
        "vehicle_bias_std": float(vb.std(ddof=1)) if len(vb) > 1 else None,
        "ranking": _ranking(ch, col, rng),
    }


def cluster_boot(ch: pd.DataFrame, a: str, b: str, rng, n: int = N_BOOT) -> dict:
    """Bootstrap over vehicles of chain nMAE(a) - nMAE(b) (> 0: b is better)."""
    by = {v: g for v, g in ch.groupby("veh_id")}
    vehs = np.array(list(by))
    s = {v: (np.abs(g[a] - g["real"]).sum(), np.abs(g[b] - g["real"]).sum(), g["real"].sum()) for v, g in by.items()}
    arr = np.array([s[v] for v in vehs])
    point = (arr[:, 0].sum() - arr[:, 1].sum()) / arr[:, 2].sum()
    if len(vehs) < 2:
        return {"vehicles": int(len(vehs)), "point": float(point), "ci95": None}
    idx = rng.integers(0, len(vehs), (n, len(vehs)))
    t = arr[idx].sum(axis=1)
    diff = (t[:, 0] - t[:, 1]) / t[:, 2]
    return {"vehicles": int(len(vehs)), "point": float(point), "ci95": np.quantile(diff, [0.025, 0.975]).tolist()}


def _throughput(fn, n: int) -> float:
    t = time.perf_counter()
    fn(n)
    return n / (time.perf_counter() - t)


# ------------------------------------------------------------------------------------------- reports

def vs_generator(gen: pd.DataFrame, sur: Surrogate, traffic, geom, rng, direct_rows: int) -> dict:
    out = {}
    for fam, carriers in sur.manifest["carriers"].items():
        g = gen[(gen["family"] == fam) & gen["split"].isin(SPLITS)].reset_index(drop=True)
        if g.empty:
            continue
        pred = sur.predict(fam, g)
        res = {}
        for carrier in carriers:
            d = g.assign(real=g[f"gen_{carrier}"], sur=pred[f"{carrier}_mean"],
                         p10=pred[f"{carrier}_p10"], p90=pred[f"{carrier}_p90"])
            d = d[np.isfinite(d["real"])]          # chains too short to simulate have no label
            if np.abs(d["real"]).sum() <= 0:
                continue
            cov = (d["real"] >= d["p10"]) & (d["real"] <= d["p90"])
            res[carrier] = {}
            for split in SPLITS:
                m = (d["split"] == split).to_numpy()
                ch = chain_table(d[m], ["sur"])
                res[carrier][split] = {"surrogate": metrics(d[m], ch, "sur", rng) | {
                    "coverage_p10_p90": float(np.average(cov[m], weights=d.loc[m, "weight"]))}}
        # direct generator on a sample of holdout chains (synthesized trace vs real trace)
        chains = g["chain"].unique()
        rng.shuffle(chains)
        take, n = [], 0
        sizes = g.groupby("chain").size()
        for c in chains:
            if n >= direct_rows:
                break
            take.append(c)
            n += int(sizes[c])
        s = g[g["chain"].isin(take)].reset_index(drop=True)
        tp = traffic.predict(s[list(TRAFFIC_FEATURES)])
        e = s["edge"].to_numpy()
        ws = weather_from_features(s, geom.bearing_deg[e])
        direct = {c: np.empty(len(s)) for c in ("fuel_mj", "battery_mj")}
        for i in range(len(s)):
            r = edge_energy(profile_from_features(s["profile_id"].iloc[i], s.iloc[i]), ws[i],
                            length_m=s["length_m"].iloc[i], time_s=tp["time_s_mean"].iloc[i],
                            stops=tp["stops_mean"].iloc[i], idle_s=tp["idle_s_mean"].iloc[i],
                            v_limit_ms=s["maxspeed_kmh"].iloc[i] / 3.6, min_radius_m=s["min_radius_m"].iloc[i],
                            grade=geom.grade[e[i]], altitude_m=geom.altitude_m[e[i]],
                            bearing_deg=geom.bearing_deg[e[i]], surface=geom.surface[e[i]])
            for c in direct:
                direct[c][i] = r[c]
        sp = sur.predict(fam, s)
        for carrier in carriers:
            if carrier not in res:
                continue
            d = s.assign(real=s[f"gen_{carrier}"], direct=direct[carrier], sur=sp[f"{carrier}_mean"])
            d = d[np.isfinite(d["real"])]
            ch = chain_table(d, ["direct", "sur"])
            res[carrier]["sample_all_splits"] = {"direct_generator": metrics(d, ch, "direct", rng),
                                                 "surrogate": metrics(d, ch, "sur", rng)}
        out[fam] = res
    return out


def _avg_speed_table(train: pd.DataFrame) -> pd.DataFrame:
    edges = np.r_[np.arange(0, 140, 10), np.inf]
    v = train["match_length_m"] / train["duration_s"] * 3.6
    b = pd.cut(v, edges, right=False, labels=False)
    t = train.assign(b=b).groupby(["group", "b"]).agg(e=("real", "sum"), m=("match_length_m", "sum"))
    t["per_m"] = t["e"] / t["m"]
    return t["per_m"].rename("per_m").reset_index(), edges


def vs_reality(real: pd.DataFrame, calib: dict, warm_s: float, static, sur: Surrogate, res: Residual,
               traffic, geom, rng) -> tuple[dict, pd.DataFrame]:
    d_all = residual_rows(real, calib, warm_s)
    d_all["real"] = d_all["meas_total_mj"]
    cs = d_all["group"].isin(["hev", "phev_cs"]).to_numpy()
    batt = np.where(cs, 0.0, d_all["phys_battery_mj"].fillna(0).to_numpy())
    d_all["physics_template_oracle"] = d_all["phys_fuel_mj"].fillna(0).to_numpy() + batt
    d_all["physics_calibrated_oracle"] = d_all["phys_total_mj"]
    train = d_all[d_all["split"] == "train"]
    d = d_all[d_all["split"].isin(SPLITS)].reset_index(drop=True)
    # baselines from training rows
    per_m = (train.groupby("group")["real"].sum() / train.groupby("group")["match_length_m"].sum())
    d["distance_only"] = d["group"].map(per_m).to_numpy() * d["match_length_m"].to_numpy()
    tp = traffic.predict(d[list(TRAFFIC_FEATURES)])
    tab, edges = _avg_speed_table(train)
    v_pred = d["length_m"].to_numpy() / tp["time_s_mean"].to_numpy() * 3.6
    b = pd.cut(v_pred, edges, right=False, labels=False)
    lut = tab.set_index(["group", "b"])["per_m"]
    keys = list(zip(d["group"], b))
    d["average_speed"] = np.array([lut.get(k, per_m[k[0]]) for k in keys]) * d["match_length_m"].to_numpy()
    # profiles of the held-out vehicles (calibrated), surrogate and direct generator
    prof = {}
    for (veh, grp) in d[["veh_id", "group"]].drop_duplicates().itertuples(index=False):
        mode = grp.split("_")[1] if grp.startswith("phev") else None
        prof[(veh, grp)] = ved_profile(static.loc[veh], mode)
    keys = list(zip(d["veh_id"], d["group"]))
    pf = pd.DataFrame([profile_features(prof[k]) for k in keys])[list(PROFILE_FEATURES)]
    xs = pd.concat([d[list(F.FEATURES)].reset_index(drop=True), pf], axis=1)
    d["surrogate"] = 0.0
    d["surrogate_p10"], d["surrogate_p90"] = 0.0, 0.0
    for grp, fam in GROUP_FAMILY.items():
        m = (d["group"] == grp).to_numpy()
        if not m.any():
            continue
        p = sur.predict(fam, xs[m])
        for c in CARRIERS[fam]:
            if grp in ("hev", "phev_cs") and c == "battery_mj":
                continue
            d.loc[m, "surrogate"] += p[f"{c}_mean"].to_numpy()
            d.loc[m, "surrogate_p10"] += p[f"{c}_p10"].to_numpy()
            d.loc[m, "surrogate_p90"] += p[f"{c}_p90"].to_numpy()
    e = d["edge"].to_numpy()
    ws = weather_from_features(d, geom.bearing_deg[e])
    direct = np.empty(len(d))
    for i in range(len(d)):
        r = edge_energy(prof[keys[i]], ws[i], length_m=d["length_m"].iloc[i], time_s=tp["time_s_mean"].iloc[i],
                        stops=tp["stops_mean"].iloc[i], idle_s=tp["idle_s_mean"].iloc[i],
                        v_limit_ms=d["maxspeed_kmh"].iloc[i] / 3.6, min_radius_m=d["min_radius_m"].iloc[i],
                        grade=geom.grade[e[i]], altitude_m=geom.altitude_m[e[i]], bearing_deg=geom.bearing_deg[e[i]],
                        surface=geom.surface[e[i]])
        direct[i] = r["fuel_mj"] + (0.0 if d["group"].iloc[i] in ("hev", "phev_cs") else r["battery_mj"])
    d["direct_generator"] = direct
    mult = np.ones(len(d))
    for grp in res.groups():
        m = (d["group"] == grp).to_numpy()
        if m.any():
            mult[m] = res.multiplier(grp, d.loc[m, list(F.RESIDUAL_FEATURES)])
    d["residual_multiplier"] = mult
    for base in ("physics_calibrated_oracle", "direct_generator", "surrogate"):
        d[f"{base}+residual"] = d[base] * mult
    methods = ["distance_only", "average_speed", "physics_template_oracle", "physics_calibrated_oracle",
               "physics_calibrated_oracle+residual", "direct_generator", "direct_generator+residual",
               "surrogate", "surrogate+residual"]
    out = {}
    for grp in sorted(d["group"].unique()):
        out[grp] = {}
        for split in SPLITS:
            s = d[(d["group"] == grp) & (d["split"] == split)]
            if s.empty:
                continue
            ch = chain_table(s, methods)
            r = {m: metrics(s, ch, m, rng) for m in methods}
            cov = (s["real"] >= s["surrogate_p10"]) & (s["real"] <= s["surrogate_p90"])
            r["surrogate"]["coverage_p10_p90"] = float(np.average(cov, weights=s["weight"]))
            covr = (s["real"] >= s["surrogate_p10"] * mult[s.index]) & (s["real"] <= s["surrogate_p90"] * mult[s.index])
            r["surrogate+residual"]["coverage_p10_p90"] = float(np.average(covr, weights=s["weight"]))
            if split == "vehicle":
                r["_bootstrap"] = {
                    "surrogate_minus_direct": cluster_boot(ch, "surrogate", "direct_generator", rng),
                    "residual_gain_direct": cluster_boot(ch, "direct_generator", "direct_generator+residual", rng),
                    "residual_gain_surrogate": cluster_boot(ch, "surrogate", "surrogate+residual", rng),
                    "residual_gain_oracle": cluster_boot(ch, "physics_calibrated_oracle",
                                                         "physics_calibrated_oracle+residual", rng),
                }
            out[grp][split] = r
    return out, d


def cold_start(real: pd.DataFrame, calib: dict, warm_s: float) -> dict:
    """Measured trip-start excess energy (MJ per trip) over warm calibrated physics, by ambient
    temperature (training split: a data finding for the trip-level cold-start term)."""
    d = residual_rows(real, calib, -1.0)
    d = d[(d["split"] == "train") & d["group"].isin(["ice", "hev"])]
    warm = d[d["elapsed_s"] >= warm_s]
    ratio = warm.groupby("group")["meas_total_mj"].sum() / warm.groupby("group")["phys_total_mj"].sum()
    cold = d[d["elapsed_s"] < warm_s].assign(excess=lambda x: x["meas_total_mj"] - x["phys_total_mj"] * x["group"].map(ratio))
    trips = cold.groupby(["group", "veh_id", "trip"]).agg(excess=("excess", "sum"), temp=("temp_c", "mean"))
    trips["t_bin"] = pd.cut(trips["temp"], [-40, -10, 0, 10, 20, 45])
    out = {}
    for (g, b), s in trips.groupby(["group", "t_bin"], observed=True):
        out.setdefault(g, {})[str(b)] = {"trips": int(len(s)), "excess_mj_mean": float(s["excess"].mean()),
                                         "excess_mj_median": float(s["excess"].median()),
                                         "excess_mj_se": float(s["excess"].std() / np.sqrt(len(s))) if len(s) > 1 else None,
                                         "temp_c_mean": float(s["temp"].mean())}
    return {"window_s": warm_s, "warm_ratio": ratio.to_dict(), "by_temperature": out}


# --------------------------------------------------------------------------------------------- gate

def gate(reality: dict, throughput: dict) -> dict:
    need = BUDGET["reference_edges"] * len(profile_ids()) / (BUDGET["cycle_s"] * BUDGET["cores"])
    direct_ok = throughput["direct_generator_edges_per_s_core"] >= need
    fam_groups = {}
    for g, f in GROUP_FAMILY.items():
        fam_groups.setdefault(f, []).append(g)
    serving, residual = {}, {}
    for fam, groups in fam_groups.items():
        evidence = []
        for g in groups:
            b = reality.get(g, {}).get("vehicle", {}).get("_bootstrap", {}).get("surrogate_minus_direct")
            if b and b["ci95"] is not None and b["vehicles"] >= MIN_HOLDOUT_VEHICLES:
                evidence.append({"group": g, "not_worse": b["ci95"][0] <= 0, **b})
        not_worse = all(e["not_worse"] for e in evidence) if evidence else None
        if direct_ok:
            path, why = "direct_generator", "direct generator meets the compute budget"
        elif not_worse is False:
            path, why = "direct_generator", "surrogate significantly worse vs reality (despite budget miss)"
        else:
            path = "surrogate"
            why = ("direct generator misses the compute budget; surrogate not significantly worse vs reality"
                   if evidence else "direct generator misses the compute budget; no real data to compare (surrogate of physics only)")
        serving[fam] = {"path": path, "reason": why, "evidence": evidence}
    for g in GROUP_FAMILY:
        fam = GROUP_FAMILY[g]
        key = "residual_gain_surrogate" if serving[fam]["path"] == "surrogate" else "residual_gain_direct"
        b = reality.get(g, {}).get("vehicle", {}).get("_bootstrap", {}).get(key)
        if not b or b["ci95"] is None or b["vehicles"] < MIN_HOLDOUT_VEHICLES:
            residual[g] = {"adopt": False, "reason": f"fewer than {MIN_HOLDOUT_VEHICLES} held-out vehicles", "bootstrap": b}
        else:
            adopt = b["ci95"][0] > 0
            residual[g] = {"adopt": bool(adopt), "bootstrap": b,
                           "reason": "bootstrap CI of the improvement excludes 0" if adopt else "improvement CI includes 0 (or worse)"}
    return {"budget": BUDGET | {"required_edges_per_s_core": need, "profiles": len(profile_ids())},
            "throughput": throughput, "direct_meets_budget": bool(direct_ok), "serving_path": serving,
            "residual": residual}


def validation_table(reality: dict, g: dict) -> dict:
    """Per profile id: validation status, sigma_sys (vehicle split, chosen path), serving path, residual."""
    status = {}
    sig = {}
    for grp, fam in GROUP_FAMILY.items():
        path = g["serving_path"][fam]["path"] + ("+residual" if g["residual"][grp]["adopt"] else "")
        r = reality.get(grp, {}).get("vehicle", {}).get(path)
        if r and r["vehicles"] >= MIN_HOLDOUT_VEHICLES:
            sig[grp] = {"sigma_sys": r["vehicle_bias_rms"], "method": path, "vehicles": r["vehicles"],
                        "chain_nmae": r["chain_nmae"], "total_bias": r["total_bias"]}
    assumed = 2.0 * max(v["sigma_sys"] for v in sig.values()) if sig else 0.3
    pt_group = {v: k for k, v in GROUP_POWERTRAIN.items()}
    for pid in profile_ids():
        p = load_profile(pid)
        fam = family_of(p)
        grp = pt_group.get(p.powertrain)
        entry = {"family": fam, "serving_path": g["serving_path"][fam]["path"],
                 "residual_group": grp if grp and g["residual"].get(grp, {}).get("adopt") and p.vehicle_class in VALIDATED_CLASSES else None}
        if grp in sig and p.vehicle_class in VALIDATED_CLASSES:
            entry |= {"validation_status": f"validated vs real measurements (VED, one region, light duty; {sig[grp]['vehicles']} held-out vehicles)",
                      "sigma_sys": sig[grp]["sigma_sys"], "sigma_sys_source": f"vehicle holdout, {sig[grp]['method']}"}
        else:
            entry |= {"validation_status": "physics-only, unvalidated", "sigma_sys": assumed,
                      "sigma_sys_source": "ASSUMPTION: 2 x the largest validated sigma_sys"}
        status[pid] = entry
    return status


# ---------------------------------------------------------------------------------------------- run

def evaluate(reality_path, generator_path, calibration_path, surrogate_dir, residual_dir, traffic_dir,
             graph_dir, static_dir, out_dir, *, direct_rows: int = 20000, seed: int = 5, log=print) -> dict:
    from ecoroute_graph import read_snapshot
    from ..traces.ved import load_static
    from ..traffic.model import LearnedTraffic
    from .chains import EdgeGeometry
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(seed)
    meta, arrays = read_snapshot(graph_dir)
    geom = EdgeGeometry.from_snapshot(meta, arrays)
    calibration = json.loads(Path(calibration_path).read_text())
    calib, warm_s = by_group(calibration), calibration["warm_after_s"]
    sur = Surrogate.load(surrogate_dir, meta)
    res = Residual.load(residual_dir, meta)
    traffic = LearnedTraffic.load(traffic_dir, meta)
    static = load_static(static_dir)
    log("vs generator ...")
    gen = pd.read_parquet(generator_path)
    vg = vs_generator(gen, sur, traffic, geom, rng, direct_rows)
    del gen
    log("vs reality ...")
    real = pd.read_parquet(reality_path)
    vr, rows = vs_reality(real, calib, warm_s, static, sur, res, traffic, geom, rng)
    cs = cold_start(real, calib, warm_s)
    log("throughput ...")
    sample = rows.sample(min(2000, len(rows)), random_state=seed).reset_index(drop=True)
    p = load_profile("car_medium_petrol")
    ws = weather_from_features(sample, geom.bearing_deg[sample["edge"].to_numpy()])
    tp = traffic.predict(sample[list(TRAFFIC_FEATURES)])

    def run_direct(n):
        for i in range(n):
            j = i % len(sample)
            edge_energy(p, ws[j], length_m=sample["length_m"].iloc[j], time_s=tp["time_s_mean"].iloc[j],
                        stops=tp["stops_mean"].iloc[j], idle_s=tp["idle_s_mean"].iloc[j],
                        v_limit_ms=sample["maxspeed_kmh"].iloc[j] / 3.6, min_radius_m=sample["min_radius_m"].iloc[j],
                        grade=0.0, altitude_m=0.0, bearing_deg=0.0, surface="unknown")

    big = pd.concat([sample[list(F.FEATURES)]] * 50, ignore_index=True)
    big = pd.concat([big, pd.DataFrame([profile_features(p)] * len(big))], axis=1)

    def run_sur(n):
        for s in ("mean", "p10", "p50", "p90"):
            sur.boosters[f"ice/fuel_mj_{s}"].predict(big[list(F.SURROGATE_FEATURES)].iloc[:n], num_threads=1)

    tput = {"direct_generator_edges_per_s_core": _throughput(run_direct, 1000),
            "surrogate_edges_per_s_core": _throughput(run_sur, len(big)),
            "note": "single core; surrogate = 4 models (mean + 3 quantiles) of one carrier; direct = one physics "
                    "run per edge (car_medium_petrol)"}
    g = gate(vr, tput)
    val = validation_table(vr, g)
    report = {"schema": SCHEMA, "calibration_id": calibration["id"], "surrogate_version": sur.manifest["version"],
              "residual_version": res.manifest["version"], "traffic_version": traffic.manifest["version"],
              "warm_after_s": warm_s, "min_chain_m": MIN_CHAIN_M, "vs_generator": vg, "vs_reality": vr,
              "cold_start": cs, "gate": g, "validation": val}
    (out / "report.json").write_text(json.dumps(report, indent=2, default=float) + "\n")
    (out / "validation.json").write_text(json.dumps({"schema": "ecoroute.energy-validation/1",
                                                      "calibration_id": calibration["id"],
                                                      "surrogate_version": sur.manifest["version"],
                                                      "residual_version": res.manifest["version"],
                                                      "profiles": val}, indent=2, default=float) + "\n")
    (out / "MODEL_CARD.md").write_text(model_card(report, calibration, sur.manifest, res.manifest))
    return report


# ------------------------------------------------------------------------------------------ model card

def _pct(x) -> str:
    return "n/a" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{100 * x:+.1f} %"


def _p(x) -> str:
    return "n/a" if x is None else f"{100 * x:.1f} %"


def model_card(r: dict, calibration: dict, sman: dict, rman: dict) -> str:
    L = ["# Energy models (Phase 6): physics backbone, calibration, residual, surrogate", "",
         f"Calibration `{calibration['id']}`, surrogate `{sman['version']}`, residual `{rman['version']}`, "
         f"traffic `{r['traffic_version']}`. Generated by `python -m ecoroute_energy.energy evaluate`.", "",
         "## Calibration (Willans line, VED training split)", "",
         "| Powertrain | eta_indicated (90 % CI) | idle kW/L (90 % CI) | template | vehicles | chains | per-vehicle bias std |",
         "|---|---|---|---|---|---|---|"]
    for pt, e in calibration["powertrains"].items():
        f = e[0]["fit"]
        L.append(f"| {pt} | {f['eta_indicated']:.3f} ({f['ci90']['eta_indicated'][0]:.3f}–{f['ci90']['eta_indicated'][1]:.3f}) | "
                 f"{f['idle_fuel_kw_per_l']:.2f} ({f['ci90']['idle_fuel_kw_per_l'][0]:.2f}–{f['ci90']['idle_fuel_kw_per_l'][1]:.2f}) | "
                 f"{f['template']['eta_indicated']} / {f['template']['idle_fuel_kw_per_l']} | {f['vehicles']} | {f['chains']} | "
                 f"{_p(f['per_vehicle_bias_std'])} |")
    L += ["", f"Warm traversals: elapsed time since trip start >= {r['warm_after_s']:.0f} s (from the data: thresholds "
          f"{calibration['warm_thresholds_s']}).", "",
          "## vs reality (measured energy, holdout splits, warm traversals)", "",
          "Total bias = sum(pred)/sum(real) - 1 over chains >= 500 m; nMAE = sum|pred - real| / sum real per chain; "
          "sigma_sys = RMS of per-vehicle bias. *oracle* methods use the recorded speed trace (diagnostic only).", ""]
    for grp, splits in r["vs_reality"].items():
        L += [f"### {grp}", "", "| Method | split | vehicles | km | total bias | chain nMAE | sigma_sys | rank acc. | regret |",
              "|---|---|---|---|---|---|---|---|---|"]
        for split, ms in splits.items():
            for m, v in ms.items():
                if m.startswith("_"):
                    continue
                rk = v["ranking"]
                L.append(f"| {m} | {split} | {v['vehicles']} | {v['km']:.0f} | {_pct(v['total_bias'])} | {_p(v['chain_nmae'])} | "
                         f"{_p(v['vehicle_bias_rms'])} | {_p(rk.get('accuracy'))} | {_p(rk.get('regret_mean'))} |")
        L.append("")
    L += ["## vs generator (physics on real traces, holdout chains, sampled profiles and weather)", "",
          "| Family | carrier | split | method | total bias | chain nMAE | traversal nMAE (>= 50 m) | p10–p90 coverage |",
          "|---|---|---|---|---|---|---|---|"]
    for fam, cs in r["vs_generator"].items():
        for carrier, splits in cs.items():
            for split, ms in splits.items():
                for m, v in ms.items():
                    L.append(f"| {fam} | {carrier} | {split} | {m} | {_pct(v['total_bias'])} | {_p(v['chain_nmae'])} | "
                             f"{_p(v['traversal_nmae_ge50m'])} | {_p(v.get('coverage_p10_p90'))} |")
    g = r["gate"]
    L += ["", "## Decision gate", "",
          f"Compute budget ({g['budget']['status']}): {g['budget']['reference_edges']:,} edges x {g['budget']['profiles']} profiles "
          f"in {g['budget']['cycle_s']:.0f} s on {g['budget']['cores']} cores = {g['budget']['required_edges_per_s_core']:,.0f} "
          f"edge-profiles/s/core. Measured: direct generator {g['throughput']['direct_generator_edges_per_s_core']:,.0f}, "
          f"surrogate {g['throughput']['surrogate_edges_per_s_core']:,.0f}.", "",
          "| Family | serving path | reason |", "|---|---|---|"]
    for fam, s in g["serving_path"].items():
        L.append(f"| {fam} | {s['path']} | {s['reason']} |")
    L += ["", "| Group | residual adopted | improvement in chain nMAE (95 % CI, vehicle split) | reason |", "|---|---|---|---|"]
    for grp, s in g["residual"].items():
        b = s.get("bootstrap") or {}
        ci = b.get("ci95")
        L.append(f"| {grp} | {'yes' if s['adopt'] else 'no'} | "
                 f"{_pct(b.get('point'))} ({'n/a' if ci is None else f'{100 * ci[0]:+.1f}…{100 * ci[1]:+.1f} %'}) | {s['reason']} |")
    cs = r["cold_start"]
    L += ["", f"## Trip-start excess (first {cs['window_s']:.0f} s, training split)", "",
          "| Group | ambient | trips | mean excess MJ | median excess MJ |", "|---|---|---|---|---|"]
    for grp, bins in cs["by_temperature"].items():
        for b, v in bins.items():
            L.append(f"| {grp} | {b} | {v['trips']} | {v['excess_mj_mean']:.2f} | {v['excess_mj_median']:.2f} |")
    L += ["", "## Not produced", "",
          "Engine stress, transmission wear and engine temperature: no evidence they are predictable from these data.", ""]
    return "\n".join(L)
