"""EcoRoute graph builder: OpenStreetMap extract + DEM -> immutable graph snapshot."""
from .build import build_graph, build_snapshot
from .snapshot import SCHEMA, read_snapshot, write_snapshot

__all__ = ["SCHEMA", "build_graph", "build_snapshot", "read_snapshot", "write_snapshot"]
__version__ = "0.1.0"
