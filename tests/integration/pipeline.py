"""Helpers for the Phase 9 integration test (graph builder -> run-once -> engine --serve).

- `TurnAwareTraffic`, `PhysicsSurrogate`: TEST DOUBLES for the trained traffic model and energy
  surrogate, so the pipeline runs offline without trained models. Traffic is free flow plus a
  fixed penalty for turning or stopping at signals; energy is the package's own physics (the
  direct generator, `ecoroute_energy.energy.direct`) on that traffic. Neither is a model of
  reality: they exist so the engine sees energies with a real speed / grade / stop structure.
- `EngineProcess`: a JSON-lines client for `ecoroute_route --serve`.
- `Reference`: an independent Python router on the same snapshots: the turn-expanded graph
  (nodes = road edges, arcs = allowed turns), partial first / last edges by fraction, the snap
  twin and the "target behind the source on the same edge" rule, with float costs and a
  label-correcting search (energy can be negative). It also re-evaluates a returned route from
  its edge list. The engine must agree with it.
"""
from __future__ import annotations

import json
import os
import subprocess
from collections import deque
from pathlib import Path

import numpy as np
import pandas as pd

from ecoroute_energy.energy import direct
from ecoroute_energy.energy.vehicles import CARRIERS, profile_features
from ecoroute_energy.physics import Weather
from ecoroute_energy.profiles import load_profile
from ecoroute_energy.traffic.descriptors import TARGETS
from ecoroute_energy.traffic.features import FEATURES as TRAFFIC_FEATURES
from ecoroute_energy.traffic.model import TrafficProvider, _finish

REPO = Path(__file__).resolve().parents[2]
ENGINE_BIN = Path(os.environ.get("ECOROUTE_ROUTE_BIN", REPO / "services/engine/build/release/ecoroute_route"))
P10P90 = 2.563
R_DRY = 287.05


# --- test doubles ------------------------------------------------------------------------------

class TurnAwareTraffic(TrafficProvider):
    """TEST DOUBLE. Free-flow pace; leaving an edge through a non-straight turn adds pace +25 %,
    0.6 stops and 3 s idle; arriving at traffic signals adds 0.4 stops and 4 s idle (pace +15 %).
    Quantiles: pace p10 = 0.9 x, p90 = 1.3 x the mean."""
    name, validation_status = "integration_test_double", "synthetic test double (not a model of reality)"
    manifest = {"version": "traffic-integration-test"}

    def __init__(self, enums: dict):
        self.straight = float(enums["turn_class"].index("straight"))
        self.signals = float(enums["node_control"].index("traffic_signals"))

    def predict(self, x, edge_ids=None, t_utc=None):
        x = x.reset_index(drop=True)
        turned = (x["turn_out"].to_numpy() != self.straight).astype(float)
        signal = (x["control_to"].to_numpy() == self.signals).astype(float)
        pace = 1.0 + 0.25 * turned + 0.15 * signal
        stops = 0.6 * turned + 0.4 * signal
        idle = 3.0 * turned + 4.0 * signal
        out = pd.DataFrame(index=range(len(x)))
        for s, k in (("mean", 1.0), ("p10", 0.9), ("p50", 1.0), ("p90", 1.3)):
            out[f"pace_ratio_{s}"] = pace * k
            out[f"stops_{s}"] = stops * k
            out[f"idle_s_{s}"] = idle * k
            for t in TARGETS:
                if f"{t}_{s}" not in out:
                    out[f"{t}_{s}"] = 0.0
        return _finish(out, x)


class PhysicsSurrogate:
    """TEST DOUBLE with the surrogate interface run-once uses (`manifest`, `predict(family, x, stats)`):
    expected energy from the direct physics generator on `traffic`'s predictions, per row. The row's
    profile is recognised from its profile-feature columns. Weather: temperature, air density (as
    dry-air pressure) and head wind from the row. Quantiles: p10 = mean - 8 %, p90 = mean + 12 %."""

    def __init__(self, profile_ids, traffic: TrafficProvider, enums: dict):
        self.profiles = {pid: load_profile(pid) for pid in profile_ids}
        self.features = {pid: profile_features(p) for pid, p in self.profiles.items()}
        self.traffic = traffic
        self.surface = list(enums["edge_surface"])
        self.manifest = {"version": "physics-direct-integration-test",
                         "validation_status": "test double: physics on synthetic traffic", "carriers": CARRIERS}
        self._cache: dict = {}

    def _profile_of(self, x: pd.DataFrame):
        row = x.iloc[0]
        for pid, f in self.features.items():
            if all(np.isclose(float(row[k]), float(v)) for k, v in f.items()):
                return self.profiles[pid]
        raise KeyError("rows do not carry the features of a known profile")

    def predict(self, family, x, stats=("mean", "p10", "p50", "p90")):
        x = x.reset_index(drop=True)
        p = self._profile_of(x)
        tr = self.traffic.predict(x[list(TRAFFIC_FEATURES)])
        cols = {c: x[c].to_numpy(float) for c in ("length_m", "maxspeed_kmh", "min_radius_m", "mean_grade",
                                                     "surface", "temp_c", "rho_kg_m3", "headwind_ms")}
        t, s, idle = (tr[c].to_numpy(float) for c in ("time_s_mean", "stops_mean", "idle_s_mean"))
        res = {c: np.empty(len(x)) for c in ("fuel_mj", "battery_mj")}
        for i in range(len(x)):
            temp = cols["temp_c"][i] if np.isfinite(cols["temp_c"][i]) else 15.0
            key = (p.id, round(cols["length_m"][i], 3), round(t[i], 4), round(s[i], 4), round(idle[i], 4),
                   cols["maxspeed_kmh"][i], round(cols["min_radius_m"][i], 2), round(cols["mean_grade"][i], 5),
                   int(cols["surface"][i]), round(temp, 2), round(cols["rho_kg_m3"][i], 5),
                   round(cols["headwind_ms"][i], 3))
            if key not in self._cache:
                head = cols["headwind_ms"][i]
                w = Weather(temp_c=temp, pressure_pa=cols["rho_kg_m3"][i] * R_DRY * (temp + 273.15),
                            wind_ms=abs(head), wind_from_deg=0.0 if head >= 0 else 180.0)
                r = direct.edge_energy(p, w, length_m=cols["length_m"][i], time_s=t[i], stops=s[i], idle_s=idle[i],
                                       v_limit_ms=cols["maxspeed_kmh"][i] / 3.6, min_radius_m=cols["min_radius_m"][i],
                                       grade=cols["mean_grade"][i], altitude_m=0.0, bearing_deg=0.0,
                                       surface=self.surface[int(cols["surface"][i])])
                self._cache[key] = (r["fuel_mj"], r["battery_mj"])
            res["fuel_mj"][i], res["battery_mj"][i] = self._cache[key]
        out = pd.DataFrame(index=range(len(x)))
        for c in self.manifest["carriers"][family]:
            v = res[c]
            q = {"mean": v, "p10": v - 0.08 * np.abs(v), "p50": v, "p90": v + 0.12 * np.abs(v)}
            for st in stats:
                out[f"{c}_{st}"] = q[st]
        return out


def stub_weather(values: dict):
    from ecoroute_energy.daemon import weather as W

    def provider(points, t_utc):
        return W.WeatherResult(pd.DataFrame({c: np.full(len(points), values.get(c, np.nan)) for c in W.COLUMNS}),
                               "integration-test stub", int(t_utc // 3600 * 3600))
    return provider


# --- engine client -----------------------------------------------------------------------------

class EngineProcess:
    def __init__(self, config: dict, workdir: Path, binary: Path = ENGINE_BIN):
        cfg = workdir / "engine.json"
        cfg.write_text(json.dumps(config))
        self.log = workdir / "engine.log"
        self._err = open(self.log, "w")
        self.proc = subprocess.Popen([str(binary), "--serve", "--config", str(cfg)], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=self._err, text=True, bufsize=1)
        self._id = 0

    def __call__(self, cmd: str, **fields) -> dict:
        self._id += 1
        self.proc.stdin.write(json.dumps({"cmd": cmd, "id": self._id, **fields}) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            raise RuntimeError(f"engine exited ({self.proc.poll()}); log:\n{self.log.read_text()}")
        out = json.loads(line)
        assert out.get("id") == self._id, out
        return out

    def ok(self, cmd: str, **fields):
        out = self(cmd, **fields)
        assert out["ok"], out
        return out["result"]

    def close(self):
        try:
            if self.proc.poll() is None:
                self("quit")
                self.proc.wait(timeout=10)
        finally:
            if self.proc.poll() is None:
                self.proc.kill()
            self._err.close()


# --- independent reference ---------------------------------------------------------------------

class Reference:
    """The engine's problem, solved again in float on the snapshot arrays, for one profile."""

    def __init__(self, graph: tuple, energy: tuple, profile: str):
        meta, A = graph
        man, E = energy
        self.A, self.man = A, man
        prof = man["profiles"][profile]
        self.sigma_sys = prof["sigma_sys"]
        self.sigma_time = man["time"]["sigma_sys_spatial"]
        rows = prof["channels"]
        chans = [man["channels"][r] for r in rows]
        co2 = all(c["co2_g_per_mj"] is not None for c in chans)
        self.impact_kind = "co2_g" if co2 else "energy_mj"
        f = np.array([c["co2_g_per_mj"] if co2 else 1.0 for c in chans], float)[:, None]
        self.time = E["edge_time_s_mean"].astype(float)
        self.time_sd = np.maximum(E["edge_time_s_p90"] - E["edge_time_s_p10"], 0).astype(float) / P10P90
        self.impact = (f * E["edge_energy_mj_mean"][rows]).sum(0)
        self.impact_sd = (f * np.maximum(E["edge_energy_mj_p90"][rows] - E["edge_energy_mj_p10"][rows], 0)).sum(0) / P10P90
        self.length = A["edge_length_m"].astype(float)
        self.reverse = A["edge_reverse"].astype(np.int64)
        allowed = A["turn_allowed"].astype(bool)
        t_in, t_out = A["turn_in_edge"].astype(np.int64), A["turn_out_edge"].astype(np.int64)
        self.arcs: dict[int, list[tuple[int, int]]] = {}
        self.arc_of: dict[tuple[int, int], int] = {}
        for k in np.flatnonzero(allowed):
            a, b = int(t_in[k]), int(t_out[k])
            assert (a, b) not in self.arc_of, "two allowed turns join the same edge pair"
            self.arc_of[(a, b)] = int(k)
            self.arcs.setdefault(a, []).append((b, int(k)))
        self.disallowed = {(int(t_in[k]), int(t_out[k])) for k in np.flatnonzero(~allowed)}
        self.turn_time = E["turn_time_delta_s"].astype(float)
        self.turn_impact = (f * E["turn_energy_delta_mj"][rows]).sum(0)

    # candidates: the snapped edge and its reverse twin
    def candidates(self, snap: dict) -> list[tuple[int, float]]:
        e, fr = int(snap["edge"]), float(snap["frac"])
        out = [(e, fr)]
        if self.reverse[e] >= 0:
            out.append((int(self.reverse[e]), 1.0 - fr))
        return out

    def best(self, p: float, t_ref: float, c_ref: float, frm: dict, to: dict) -> float:
        """Minimum of p t/T_ref + (1-p) impact/C_ref over every legal path between the snaps."""
        node = p * self.time / t_ref + (1 - p) * self.impact / c_ref
        arc = p * self.turn_time / t_ref + (1 - p) * self.turn_impact / c_ref
        return self._search(node, arc, frm, to)

    def _search(self, node, arc, frm, to) -> float:
        tc, fc = self.candidates(to), self.candidates(frm)
        label = np.full(len(node), np.inf)
        queue, inq = deque(), np.zeros(len(node), bool)

        def push(e, v):
            if v < label[e] - 1e-12:
                label[e] = v
                if not inq[e]:
                    inq[e] = True
                    queue.append(e)

        for s, f in fc:
            base = (1 - f) * node[s]
            if any(t == s and g < f for t, g in tc):  # target behind: start from the successors
                for h, k in self.arcs.get(s, []):
                    push(h, base + arc[k] + node[h])
            else:
                push(s, base)
        n_pop = 0
        while queue:
            e = queue.popleft()
            inq[e] = False
            n_pop += 1
            assert n_pop < 50 * len(node) * len(node), "negative cycle in the reference"
            for h, k in self.arcs.get(e, []):
                push(h, label[e] + arc[k] + node[h])
        return min(label[t] - (1 - g) * node[t] for t, g in tc)

    def evaluate(self, edges: list[int], frm: dict, to: dict) -> dict:
        """Totals of a returned route from its edge list; checks every turn on it is allowed."""
        fc, tc = dict(self.candidates(frm)), dict(self.candidates(to))
        assert edges[0] in fc and edges[-1] in tc, "route does not start / end on a snapped edge"
        if len(edges) == 1:
            uses = [(edges[0], tc[edges[0]] - fc[edges[0]])]
            assert uses[0][1] >= -1e-6, "single-edge route drives backwards"
        else:
            uses = [(edges[0], 1 - fc[edges[0]])] + [(e, 1.0) for e in edges[1:-1]] + [(edges[-1], tc[edges[-1]])]
        r = {"time": 0.0, "impact": 0.0, "time_var": 0.0, "impact_var": 0.0, "distance": 0.0, "uses": uses}
        for e, f in uses:
            r["time"] += f * self.time[e]
            r["impact"] += f * self.impact[e]
            r["time_var"] += (f * self.time_sd[e]) ** 2
            r["impact_var"] += (f * self.impact_sd[e]) ** 2
            r["distance"] += f * self.length[e]
        for a, b in zip(edges, edges[1:]):
            assert (a, b) not in self.disallowed, f"route takes a restricted turn {a}->{b}"
            k = self.arc_of[(a, b)]  # KeyError: no such turn
            r["time"] += self.turn_time[k]
            r["impact"] += self.turn_impact[k]
        return r

    def saving(self, a: dict, fastest: dict, z: float) -> tuple[float, float, float]:
        diff: dict[int, float] = {}
        for e, f in a["uses"]:
            diff[e] = diff.get(e, 0.0) + f
        for e, f in fastest["uses"]:
            diff[e] = diff.get(e, 0.0) - f
        var = sum((d * self.impact_sd[e]) ** 2 for e, d in diff.items())
        delta = fastest["impact"] - a["impact"]
        sd = float(np.sqrt(var + (abs(delta) * self.sigma_sys) ** 2))
        return delta, sd, delta - z * sd


# --- checks of one route response against the reference (shared by the offline and network tests)

REL, ABS = 1e-5, 2e-3  # the response rounds to 3 decimals


def close(a, b, rel=REL, abs_=ABS):
    return abs(a - b) <= abs_ + rel * max(abs(a), abs(b))


def _refs(res):
    return res["objective"]["t_ref_s_per_km"], res["objective"]["impact_ref_per_km"]


def _tagged(res, evs, tag):
    return next(ev for r, ev in zip(res["routes"], evs) if tag in r["tags"])


def check_reevaluation(ref: Reference, res: dict, ctx=None) -> list[dict]:
    """Every route re-evaluates to the engine's totals and takes only allowed turns; returns the evaluations."""
    assert res["routes"], ctx
    evs = []
    for r in res["routes"]:
        ev = ref.evaluate(r["edges"], res["from"], res["to"])
        assert close(r["time_s"]["mean"], ev["time"]), ctx
        assert close(r["impact"]["mean"], ev["impact"]), ctx
        assert close(r["distance_m"], ev["distance"], abs_=0.05), ctx
        assert r["geometry"] and len(r["geometry"]) >= 2, ctx
        evs.append(ev)
    return evs


def check_spectrum(ref: Reference, res: dict, evs: list[dict], p_selected: float, ctx=None) -> None:
    """Ordered lowest impact -> fastest, Pareto among themselves, and each route optimal (= brute
    force) for every p that produced it, which makes it Pareto-optimal over all paths."""
    routes = res["routes"]
    tr, cr = _refs(res)
    assert "lowest_impact" in routes[0]["tags"] and "fastest" in routes[-1]["tags"], ctx
    sel = [r for r in routes if "selected" in r["tags"]]
    assert len(sel) == 1 and p_selected in sel[0]["p"], ctx
    for a, b in zip(evs, evs[1:]):
        assert a["impact"] <= b["impact"] + 1e-6 and a["time"] >= b["time"] - 1e-6, ctx
    for i, a in enumerate(evs):
        for j, b in enumerate(evs):
            if i != j:
                dominated = b["time"] <= a["time"] and b["impact"] <= a["impact"] and \
                    (b["time"] < a["time"] - 1e-6 or b["impact"] < a["impact"] - 1e-6)
                assert not dominated, (ctx, i, j)
    for r, ev in zip(routes, evs):
        for q in r["p"]:
            obj = q * ev["time"] / tr + (1 - q) * ev["impact"] / cr
            best = ref.best(q, tr, cr, res["from"], res["to"])
            assert best - 1e-6 <= obj <= best + 1e-3 + 1e-4 * abs(best), (ctx, q, obj, best)


def check_extremes(ref: Reference, res: dict, evs: list[dict], ctx=None) -> None:
    """The fastest route has the brute-force minimum time, the lowest-impact one the minimum impact."""
    tr, cr = _refs(res)
    t_min = ref.best(1.0, tr, cr, res["from"], res["to"]) * tr
    c_min = ref.best(0.0, tr, cr, res["from"], res["to"]) * cr
    assert close(_tagged(res, evs, "fastest")["time"], t_min, rel=1e-4, abs_=0.01), (ctx, t_min)
    assert close(_tagged(res, evs, "lowest_impact")["impact"], c_min, rel=1e-4, abs_=0.01), (ctx, c_min)


def check_constraint(ref: Reference, res: dict, x: float, ctx=None) -> None:
    evs = check_reevaluation(ref, res, ctx)
    c = res["constraint"]
    fastest, chosen = _tagged(res, evs, "fastest"), evs[c["route_index"]]
    assert "constraint" in res["routes"][c["route_index"]]["tags"], ctx
    assert close(c["time_limit_s"], fastest["time"] * (1 + x)), ctx
    assert chosen["time"] <= c["time_limit_s"] + ABS, ctx
    for ev in evs:  # nothing returned is feasible and better
        if ev["time"] <= c["time_limit_s"] - ABS:
            assert chosen["impact"] <= ev["impact"] + 1e-6, ctx
    if x == 0.0:
        assert close(chosen["time"], fastest["time"]), ctx
    if x >= 10.0:  # every route is feasible: the lowest-impact one, = brute force
        tr, cr = _refs(res)
        assert close(chosen["impact"], ref.best(0.0, tr, cr, res["from"], res["to"]) * cr, rel=1e-4, abs_=0.01), ctx


def check_eco(ref: Reference, res: dict, evs: list[dict], eco_cfg: dict, ctx=None) -> int:
    """Savings, eco labels and ranges against the uncertainty rule; returns the number of labels."""
    z = eco_cfg["z"]
    fastest = _tagged(res, evs, "fastest")
    labelled = 0
    for r, ev in zip(res["routes"], evs):
        delta, sd, lower = ref.saving(ev, fastest, z)
        eco = r["eco"]
        assert close(eco["saving"], delta) and close(eco["saving_sd"], sd) and close(eco["saving_lower"], lower), ctx
        need = max(eco_cfg["min_saving_abs"], eco_cfg["min_saving_frac"] * abs(fastest["impact"]))
        expect = "fastest" not in r["tags"] and delta > 0 and lower >= need
        if abs(lower - need) >= 1e-3:  # not a rounding tie
            assert eco["label"] == expect, (ctx, eco, need)
        if eco["label"]:
            labelled += 1
            assert eco["saving_lower"] >= need - ABS and eco["saving"] > 0, ctx
        # ranges: mean +- z sqrt(sum (f sd)^2 + (|mean| sigma_sys)^2); time clamped at 0 below
        for key, var, sig in (("impact", ev["impact_var"], ref.sigma_sys), ("time_s", ev["time_var"], ref.sigma_time)):
            iv = r[key]
            sd_r = (var + (abs(iv["mean"]) * sig) ** 2) ** 0.5
            lo = iv["mean"] - z * sd_r
            assert close(iv["sd"], sd_r) and close(iv["hi"], iv["mean"] + z * sd_r), (ctx, key)
            assert close(iv["lo"], max(0.0, lo) if key == "time_s" else lo), (ctx, key)
    return labelled
