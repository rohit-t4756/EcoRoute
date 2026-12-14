"""OSM tag interpretation. Country-neutral by design (docs/redesign/decisions.md, D7):
implicit country codes such as ``maxspeed=DE:urban`` are not resolved; such
edges fall back to the global per-class default table."""
from __future__ import annotations

import json
import re
from pathlib import Path

# Drivable OSM highway classes; the index is the stored uint8 code.
HIGHWAY_CLASSES = (
    "motorway", "motorway_link", "trunk", "trunk_link",
    "primary", "primary_link", "secondary", "secondary_link",
    "tertiary", "tertiary_link", "unclassified", "residential",
    "living_street", "service", "road",
)
HIGHWAY_CODE = {name: i for i, name in enumerate(HIGHWAY_CLASSES)}

# ASSUMPTION, not sourced: global placeholder free-flow limits (km/h) used only
# when an edge has no parseable maxspeed. Overridable with --maxspeed-defaults.
DEFAULT_MAXSPEED_KMH = {
    "motorway": 110, "motorway_link": 60, "trunk": 90, "trunk_link": 50,
    "primary": 70, "primary_link": 50, "secondary": 60, "secondary_link": 40,
    "tertiary": 50, "tertiary_link": 40, "unclassified": 40, "residential": 30,
    "living_street": 10, "service": 20, "road": 40,
}

MAXSPEED_SOURCES = ("tagged", "default", "tagged_none")  # tagged_none: "none" -> class default

SURFACE_CLASSES = ("unknown", "paved_smooth", "paved_rough", "compacted", "gravel", "dirt", "snow_ice")
_SURFACE = {
    **dict.fromkeys(("asphalt", "concrete", "concrete:plates", "concrete:lanes", "chipseal", "paved"), 1),
    **dict.fromkeys(("paving_stones", "sett", "cobblestone", "unhewn_cobblestone", "bricks", "metal", "wood"), 2),
    **dict.fromkeys(("compacted", "fine_gravel"), 3),
    **dict.fromkeys(("gravel", "pebblestone", "unpaved", "rock"), 4),
    **dict.fromkeys(("dirt", "earth", "ground", "mud", "sand", "grass", "grass_paver"), 5),
    **dict.fromkeys(("snow", "ice"), 6),
}

NODE_CONTROLS = ("none", "traffic_signals", "stop", "give_way", "crossing", "mini_roundabout")

_NO_ACCESS = {"no", "private"}
_MPH = 1.609344


def road_class(tags) -> str | None:
    """The highway class if the way is a drivable road open to motor vehicles."""
    hw = tags.get("highway")
    if hw not in HIGHWAY_CODE or tags.get("area") == "yes":
        return None
    for key in ("access", "vehicle", "motor_vehicle", "motorcar"):
        if tags.get(key) in _NO_ACCESS:
            return None
    if tags.get("oneway") in ("reversible", "alternating"):
        return None  # direction changes over time; not routable from static data
    return hw


def oneway(tags, hw: str) -> int:
    """+1 forward only, -1 backward only, 0 both directions."""
    value = tags.get("oneway")
    if value in ("yes", "true", "1"):
        return 1
    if value in ("-1", "reverse"):
        return -1
    if value == "no":
        return 0
    if hw == "motorway" or tags.get("junction") in ("roundabout", "circular"):
        return 1
    return 0


def parse_maxspeed(value: str | None) -> tuple[float | None, int]:
    """(km/h or None, source code). Unparseable or country-coded values give (None, default)."""
    if value is None:
        return None, 1
    value = value.split(";")[0].strip().lower()
    if value == "none":
        return None, 2
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(mph|km/h|kmh|kph)?", value)
    if not m:
        return None, 1
    speed = float(m.group(1)) * (_MPH if m.group(2) == "mph" else 1.0)
    return (speed, 0) if 0 < speed <= 300 else (None, 1)


def surface_code(value: str | None) -> int:
    return _SURFACE.get((value or "").split(";")[0].strip().lower(), 0)


def parse_lanes(value: str | None) -> float | None:
    try:
        lanes = float((value or "").split(";")[0])
    except ValueError:
        return None
    return lanes if 0 < lanes <= 20 else None


def node_control(tags) -> int:
    hw = tags.get("highway")
    if hw == "traffic_signals" or tags.get("crossing") == "traffic_signals":
        return NODE_CONTROLS.index("traffic_signals")
    if hw in ("stop", "give_way", "crossing", "mini_roundabout"):
        return NODE_CONTROLS.index(hw)
    return 0


def load_maxspeed_defaults(path: str | Path | None) -> dict[str, float]:
    table = dict(DEFAULT_MAXSPEED_KMH)
    if path:
        override = json.loads(Path(path).read_text())
        unknown = set(override) - set(table)
        if unknown:
            raise ValueError(f"unknown highway classes in maxspeed defaults: {sorted(unknown)}")
        table.update({k: float(v) for k, v in override.items()})
    return table
