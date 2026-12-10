"""Compatibility alias. The transport lives in ecoroute_engine_client.transport.

Kept only because app/main.py imports `grpc_transport` from the old
routing-engine/integration path; delete once main.py uses RoutingClient.
"""
import sys
from pathlib import Path

try:
    from ecoroute_engine_client.transport import SERVICE, call, deserialize, serialize
except ImportError:  # package not installed: use the source tree next to this file
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "client"))
    from ecoroute_engine_client.transport import SERVICE, call, deserialize, serialize

__all__ = ["SERVICE", "call", "deserialize", "serialize"]
