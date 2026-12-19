"""Read an OSM extract (.osm, .osm.pbf, ...) into plain Python records."""
from __future__ import annotations

from dataclasses import dataclass, field

import osmium

from . import tags as T


@dataclass
class Way:
    id: int
    hw: str
    oneway: int                      # +1 forward, -1 backward, 0 both
    node_ids: list[int]
    coords: list[tuple[float, float]]  # (lon, lat) per node
    maxspeed: tuple[float | None, int]
    maxspeed_fwd: tuple[float | None, int] | None
    maxspeed_bwd: tuple[float | None, int] | None
    lanes: float | None
    lanes_fwd: float | None
    lanes_bwd: float | None
    surface: int


@dataclass
class Restriction:
    relation_id: int
    kind: str          # e.g. no_left_turn, only_straight_on
    from_way: int
    via_node: int
    to_way: int


@dataclass
class OsmData:
    ways: list[Way] = field(default_factory=list)
    node_control: dict[int, int] = field(default_factory=dict)
    restrictions: list[Restriction] = field(default_factory=list)
    restrictions_skipped: dict[str, int] = field(default_factory=dict)
    timestamp: str | None = None


def _skip(data: OsmData, reason: str) -> None:
    data.restrictions_skipped[reason] = data.restrictions_skipped.get(reason, 0) + 1


def _restriction(rel, data: OsmData) -> None:
    tg = {t.k: t.v for t in rel.tags}
    if tg.get("type") != "restriction":
        return
    kind = tg.get("restriction") or tg.get("restriction:motorcar")
    if not kind:
        _skip(data, "vehicle_specific_or_conditional")
        return
    if not (kind.startswith("no_") or kind.startswith("only_")):
        _skip(data, "unknown_kind")
        return
    members = [(m.type, m.ref, m.role) for m in rel.members]
    frm = [ref for typ, ref, role in members if role == "from" and typ == "w"]
    via = [(typ, ref) for typ, ref, role in members if role == "via"]
    to = [ref for typ, ref, role in members if role == "to" and typ == "w"]
    if len(via) == 1 and via[0][0] == "w":
        _skip(data, "via_way_unsupported")
        return
    if len(frm) != 1 or len(to) != 1 or len(via) != 1 or via[0][0] != "n":
        _skip(data, "malformed")
        return
    data.restrictions.append(Restriction(rel.id, kind, frm[0], via[0][1], to[0]))


def read_osm(path: str) -> OsmData:
    data = OsmData()
    fp = osmium.FileProcessor(str(path)).with_locations()
    header = fp.header
    data.timestamp = header.get("osmosis_replication_timestamp") or header.get("timestamp") or None
    for obj in fp:
        if obj.is_node():
            if len(obj.tags):
                code = T.node_control({t.k: t.v for t in obj.tags})
                if code:
                    data.node_control[obj.id] = code
        elif obj.is_way():
            tg = {t.k: t.v for t in obj.tags}
            hw = T.road_class(tg)
            if hw is None:
                continue
            refs = [(n.ref, n.lon, n.lat) for n in obj.nodes if n.location.valid()]
            if len(refs) < 2 or len(refs) != len(obj.nodes):
                continue  # incomplete way at the extract border
            fwd = tg.get("maxspeed:forward")
            bwd = tg.get("maxspeed:backward")
            data.ways.append(Way(
                id=obj.id, hw=hw, oneway=T.oneway(tg, hw),
                node_ids=[r[0] for r in refs], coords=[(r[1], r[2]) for r in refs],
                maxspeed=T.parse_maxspeed(tg.get("maxspeed")),
                maxspeed_fwd=T.parse_maxspeed(fwd) if fwd else None,
                maxspeed_bwd=T.parse_maxspeed(bwd) if bwd else None,
                lanes=T.parse_lanes(tg.get("lanes")),
                lanes_fwd=T.parse_lanes(tg.get("lanes:forward")),
                lanes_bwd=T.parse_lanes(tg.get("lanes:backward")),
                surface=T.surface_code(tg.get("surface")),
            ))
        elif obj.is_relation():
            _restriction(obj, data)
    return data
