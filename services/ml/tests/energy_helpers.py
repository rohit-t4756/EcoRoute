import numpy as np
from ecoroute_energy.physics import Trace, Weather
from ecoroute_energy.profiles import load_profile


def const_trace(speed_ms: float, seconds: int = 120, grade: float = 0.0, ramp: bool = True) -> Trace:
    """SYNTHETIC test trace: optional ramp up, constant speed, optional ramp down."""
    body = np.full(seconds, speed_ms)
    v = np.concatenate([np.linspace(0, speed_ms, 10), body, np.linspace(speed_ms, 0, 10)]) if ramp else body
    return Trace(v, grade=grade)


def stop_go_trace(cycles: int = 10) -> Trace:
    """SYNTHETIC stop-and-go: 0 -> 12 m/s -> 0 with 10 s idle, repeated."""
    one = np.concatenate([np.linspace(0, 12, 12), np.full(10, 12.0), np.linspace(12, 0, 10), np.zeros(10)])
    return Trace(np.tile(one, cycles))
