"""Trace synthesiser: 1 Hz speed profile from per-segment traffic descriptors.

Used only by the "direct generator" serving path (docs/redesign/plan.md, Phase 3);
training and evaluation use real traces. Each segment has a length and a cruise
speed; stops (with idle time) may follow a segment. The vehicle accelerates at
the profile's accel_ms2, brakes at decel_ms2 ahead of lower limits and stops, and
never exceeds a segment's cruise speed or its curve limit sqrt(a_lat R).
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .profiles import Profile, environment

# Known approximation: the last second before each stop may brake harder than
# decel_ms2 so the vehicle ends on the stop line; the distance is matched exactly unless the
# vehicle is already closer than half its speed (error < v/2 per stop).


@dataclass
class Segment:
    length_m: float
    cruise_ms: float
    min_radius_m: float = math.inf
    stop_after: bool = False
    idle_s: float = 0.0


def curve_speed_cap(radius_m: float) -> float:
    if not math.isfinite(radius_m):
        return math.inf
    return math.sqrt(environment()["trace"]["lateral_accel_ms2"] * radius_m)


def synthesize(p: Profile, segments: list[Segment], max_steps: int = 1_000_000):
    """Return (speed_ms per second, segment index per sample)."""
    if not segments:
        raise ValueError("no segments")
    a, d = p.accel_ms2, p.decel_ms2
    starts = np.concatenate(([0.0], np.cumsum([s.length_m for s in segments])))
    caps = np.array([max(0.0, min(s.cruise_ms, curve_speed_cap(s.min_radius_m))) for s in segments])
    if (caps <= 0).any():
        raise ValueError("every segment needs a positive speed")
    stop_at = [starts[i + 1] for i, s in enumerate(segments) if s.stop_after] + [starts[-1]]
    stop_at = sorted(set(stop_at))
    idle = {starts[i + 1]: s.idle_s for i, s in enumerate(segments) if s.stop_after}

    def allowed(pos: float) -> float:
        i = min(int(np.searchsorted(starts, pos, side="right")) - 1, len(segments) - 1)
        lim = caps[i]
        for j in range(i + 1, len(segments)):  # brake ahead for lower limits
            gap = starts[j] - pos
            if gap > 0:
                lim = min(lim, math.sqrt(caps[j] ** 2 + 2 * d * gap))
        nxt = next((s for s in stop_at if s > pos + 1e-6), stop_at[-1])
        return min(lim, math.sqrt(2 * d * max(0.0, nxt - pos)))

    v, seg, pos = [0.0], [0], 0.0
    for stop in stop_at:
        steps = 0
        while True:
            steps += 1
            if steps > max_steps:
                raise RuntimeError("trace synthesis did not converge")
            cur = v[-1]
            remaining = stop - pos
            new = min(cur + a, allowed(pos + cur))
            new = min(cur + a, allowed(pos + (cur + new) / 2))
            new = max(new, cur - 2 * d, 0.0)
            travel = (cur + new) / 2
            if remaining <= travel + 0.5 or (new <= d and remaining <= cur / 2 + 1.0):
                # final approach in two steps cur -> x -> 0, covering cur/2 + x = remaining
                # exactly (x >= 0); if the vehicle is already too close, one step to 0
                x = min(max(0.0, remaining - cur / 2), cur + a)
                end_seg = min(int(np.searchsorted(starts, stop - 1e-6, side="right")) - 1, len(segments) - 1)
                if x > 0:
                    v.append(x)
                    seg.append(end_seg)
                v.append(0.0)
                seg.append(end_seg)
                pos = stop
                break
            pos += travel
            v.append(new)
            seg.append(min(int(np.searchsorted(starts, pos, side="right")) - 1, len(segments) - 1))
        k = int(round(idle.get(stop, 0.0)))
        v.extend([0.0] * k)
        seg.extend([seg[-1]] * k)
    return np.array(v), np.array(seg)
