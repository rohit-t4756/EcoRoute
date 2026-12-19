"""The data-fetch scripts reject non-data responses instead of saving them."""
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / "data" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_overpass_html_error_page_is_rejected():
    m = load("fetch_osm_bbox")
    html = b'<?xml version="1.0"?>\n<!DOCTYPE html><html><body><p>Error: runtime error</p></body></html>'
    with pytest.raises(ValueError, match="did not return OSM XML"):
        m.check_response(html)
    remark = b'<?xml version="1.0"?><osm version="0.6"><node id="1" lat="0" lon="0"/>' \
             b'<remark> runtime error: Query timed out </remark></osm>'
    with pytest.raises(ValueError, match="runtime error"):
        m.check_response(remark)
    m.check_response(b'<?xml version="1.0"?><osm version="0.6"><node id="1" lat="0" lon="0"/></osm>')


def test_drivable_filter_matches_graph_builder_classes():
    m = load("fetch_osm_bbox")
    import re
    from ecoroute_graph.tags import HIGHWAY_CLASSES
    for c in HIGHWAY_CLASSES:
        assert re.fullmatch(m.DRIVABLE, c)
    assert not re.fullmatch(m.DRIVABLE, "footway")


def test_merge_deduplicates_tiles(tmp_path):
    m = load("fetch_osm_bbox")
    import osmium
    a = tmp_path / "a.osm"; b = tmp_path / "b.osm"
    a.write_text('<?xml version="1.0"?><osm version="0.6"><node id="1" version="1" lat="1" lon="1"/>'
                 '<node id="2" version="1" lat="1" lon="1.001"/><way id="10" version="1"><nd ref="1"/><nd ref="2"/>'
                 '<tag k="highway" v="residential"/></way></osm>')
    b.write_text('<?xml version="1.0"?><osm version="0.6"><node id="2" version="1" lat="1" lon="1.001"/>'
                 '<node id="3" version="1" lat="1" lon="1.002"><tag k="highway" v="stop"/></node>'
                 '<way id="10" version="1"><nd ref="1"/><nd ref="2"/><tag k="highway" v="residential"/></way>'
                 '<way id="11" version="1"><nd ref="2"/><nd ref="3"/><tag k="highway" v="residential"/></way></osm>')
    out = tmp_path / "m.osm.pbf"
    m.merge([a, b], out)
    kinds = [(o.type_str(), o.id) for o in osmium.FileProcessor(str(out))]
    assert kinds == [("n", 1), ("n", 2), ("n", 3), ("w", 10), ("w", 11)]
