"""Typed entry point to the routing engine over its gRPC gateway.

The backend should depend on this module only, not on the gateway, the C++
CLI protocol or the wire transport. Responses are the engine's JSON as dicts
(documented in services/engine/docs/api.md); errors become exceptions.
"""
from __future__ import annotations

import time
from typing import Any, Sequence

import grpc

from .transport import call

DEFAULT_TARGET = "localhost:50051"
MAX_MESSAGE_BYTES = 16 * 1024 * 1024


class RoutingUnavailable(RuntimeError):
    """The gateway could not be reached or failed at the transport level."""

    def __init__(self, message: str, status: grpc.StatusCode | None = None):
        super().__init__(message)
        self.status = status


class RoutingError(RuntimeError):
    """The engine answered with a structured error, e.g. NoRoute or SnapFailed.

    code is one of the engine error codes listed in services/engine/docs/api.md.
    """

    def __init__(self, code: str, message: str, detail: Any = None):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.detail = detail


def _point(name: str, value: Sequence[float]) -> list[float]:
    if len(value) != 2:
        raise ValueError(f"{name} must be (latitude, longitude)")
    return [float(value[0]), float(value[1])]


class RoutingClient:
    """Client for the routing gateway. Thread-safe; share one per process.

    >>> with RoutingClient("routing:50051") as engine:
    ...     engine.health()["ready"]
    ...     engine.route(origin=(18.513, 73.844), destination=(18.537, 73.868),
    ...                  vehicle_profile_id="petrol_demo", preference=0.5)
    """

    def __init__(self, target: str = DEFAULT_TARGET, *, timeout: float = 30.0,
                 channel: grpc.Channel | None = None):
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        self.timeout = timeout
        self._owns_channel = channel is None
        self._channel = channel or grpc.insecure_channel(
            target, options=[("grpc.max_receive_message_length", MAX_MESSAGE_BYTES),
                             ("grpc.max_send_message_length", MAX_MESSAGE_BYTES)])

    def _call(self, method: str, payload: dict, timeout: float | None) -> dict:
        try:
            return call(self._channel, method, payload, timeout=timeout or self.timeout)
        except grpc.RpcError as error:
            status = error.code() if hasattr(error, "code") else None
            raise RoutingUnavailable(f"routing gateway {method} failed: {status}", status) from error

    def health(self, *, timeout: float | None = None) -> dict:
        """Readiness, graph_version, traffic_version and worker_count."""
        return self._call("Health", {}, timeout)

    def route(self, *, origin: Sequence[float], destination: Sequence[float],
              vehicle_profile_id: str, preference: float,
              departure_time_unix_seconds: int | None = None, max_routes: int = 3,
              timeout: float | None = None) -> dict:
        """Up to max_routes routes between two (lat, lon) points.

        preference: 0 = fastest, 1 = lowest emissions. Raises RoutingError for
        engine errors and RoutingUnavailable for transport failures.
        """
        if not 0 <= preference <= 1:
            raise ValueError("preference must be in [0, 1]")
        if not 1 <= max_routes <= 3:
            raise ValueError("max_routes must be 1, 2 or 3")
        payload = {
            "origin": _point("origin", origin),
            "destination": _point("destination", destination),
            "vehicle_profile_id": vehicle_profile_id,
            "preference": float(preference),
            "departure_time_unix_seconds": int(time.time() if departure_time_unix_seconds is None
                                               else departure_time_unix_seconds),
            "max_routes": int(max_routes),
        }
        result = self._call("Route", payload, timeout)
        error = result.get("error")
        if error is not None:
            if isinstance(error, dict):
                raise RoutingError(error.get("code", "InternalError"), error.get("message", ""), error)
            raise RoutingError("InternalError", str(error), error)
        return result

    def update_traffic(self, directory: str, *, timeout: float | None = None) -> dict:
        """Load a prepared traffic snapshot directory on every worker (operator use)."""
        return self._call("UpdateTraffic", {"directory": directory}, timeout)

    def close(self) -> None:
        if self._owns_channel:
            self._channel.close()

    def __enter__(self) -> "RoutingClient":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
