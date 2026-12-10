"""Traffic snapshot publication (task 3; SRS FR-TRAF-1/2, Change Plan S4.3, S7.3).

Contract (PROJECT_NOTES.md, services/engine/docs/api.md): one hash
traffic:batch:<version> (edge_id -> multiplier) written in HSET batches
outside MULTI, EXPIRE, then the traffic:latest pointer LAST, then a Pub/Sub
event on traffic.published. No legacy edge_weight:* keys.
"""
from __future__ import annotations

import importlib
import json
import math

import pytest
import redis

PUNE_EDGE_COUNT = 75_996  # edges in the Pune export (Architect's Thoughts D3)


def service():
    return importlib.import_module("ecoroute_ml.worker")


def snapshot(n, version="ml-1-abc"):
    values = {str(i): str(round(1.0 + (i % 40) / 10, 5)) for i in range(1, n + 1)}
    metadata = {"graph_version": "g1", "traffic_version": version,
                "valid_from_unix_seconds": 1000, "valid_until_unix_seconds": 1840}
    return values, metadata


def test_snapshot_contents_and_ttls(redis_log):
    client, _ = redis_log
    values, metadata = snapshot(4500)
    service().publish_snapshot(client, values, metadata, ttl=900)
    key = "traffic:batch:ml-1-abc"
    assert client.hgetall(key) == values
    assert 0 < client.ttl(key) <= 900
    assert json.loads(client.get("traffic:latest")) == metadata
    assert 0 < client.ttl("traffic:latest") <= 900
    assert not list(client.scan_iter("edge_weight:*"))


def test_write_order_and_no_transaction(redis_log):
    client, log = redis_log
    values, metadata = snapshot(4500)
    service().publish_snapshot(client, values, metadata, ttl=900, batch_size=2000)
    commands = [entry for entry in log if entry[0].upper() in
                {"HSET", "EXPIRE", "SET", "PUBLISH", "MULTI", "EXEC"}]
    names = [c[0].upper() for c in commands]
    assert "MULTI" not in names and "EXEC" not in names
    assert names == ["HSET"] * 3 + ["EXPIRE", "SET", "PUBLISH"]
    assert commands[3][1] == "traffic:batch:ml-1-abc"
    assert commands[4][1] == "traffic:latest"
    assert commands[5][1] == "traffic.published"


def test_pubsub_event_carries_the_pointer_metadata(redis_log):
    client, _ = redis_log
    subscriber = client.pubsub()
    subscriber.subscribe("traffic.published")
    subscriber.get_message(timeout=1)  # subscribe confirmation
    values, metadata = snapshot(10)
    receivers = service().publish_snapshot(client, values, metadata, ttl=900)
    message = subscriber.get_message(timeout=1)
    assert message and message["type"] == "message"
    assert json.loads(message["data"]) == metadata
    assert receivers == 1


def test_failed_hash_write_leaves_previous_pointer(redis_log):
    client, log = redis_log
    old = {"graph_version": "g1", "traffic_version": "old"}
    client.set("traffic:latest", json.dumps(old))

    class BrokenPipeline:
        def __init__(self, inner):
            self.inner = inner

        def __getattr__(self, name):
            return getattr(self.inner, name)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.inner.reset()
            return False

        def execute(self, *args, **kwargs):
            raise redis.ConnectionError("connection lost during HSET")

    real_pipeline = client.pipeline
    client.pipeline = lambda *a, **k: BrokenPipeline(real_pipeline(*a, **k))
    values, metadata = snapshot(10)
    with pytest.raises(redis.ConnectionError):
        service().publish_snapshot(client, values, metadata, ttl=900)
    assert json.loads(client.get("traffic:latest")) == old
    assert not any(entry[0].upper() == "PUBLISH" for entry in log)


def test_commands_per_cycle_at_pune_scale(redis_log):
    client, log = redis_log
    values, metadata = snapshot(PUNE_EDGE_COUNT)
    service().publish_snapshot(client, values, metadata, ttl=900, batch_size=2000)
    writes = [e for e in log if e[0].upper() in {"HSET", "EXPIRE", "SET", "PUBLISH", "MULTI", "EXEC"}]
    # ceil(75,996 / 2,000) = 38 HSET + EXPIRE + SET pointer + PUBLISH
    assert len(writes) == math.ceil(PUNE_EDGE_COUNT / 2000) + 3 == 41
    assert client.hlen("traffic:batch:ml-1-abc") == PUNE_EDGE_COUNT


def test_bridge_cycle_publishes_without_legacy_keys(redis_log, tmp_path):
    client, _ = redis_log
    graph = tmp_path / "active_graph.json"
    graph.write_text(json.dumps({"graph_version": "g-test", "source": "postgis"}))

    class Predictor:
        def predict_batch(self, features):
            return [1.25] * len(features)

    bridge = service().MLTrafficBridge(redis_client=client, predictor=Predictor(), db_engine=None,
                                       active_graph_path=graph,
                                       http_get=lambda url, timeout: (_ for _ in ()).throw(OSError("offline")),
                                       sleep=lambda s: None)
    attributes = {1: ("arterial_roads", 50.0), 2: ("alleyways", None), 3: (None, None)}
    result = bridge.update_edge_weights([1, 2, 3], edge_attributes=attributes)
    assert result.edges == 3
    latest = json.loads(client.get("traffic:latest"))
    assert latest["graph_version"] == "g-test" and latest["traffic_version"] == result.version
    assert client.hgetall("traffic:batch:" + result.version) == {"1": "1.25", "2": "1.25", "3": "1.25"}
    assert not list(client.scan_iter("edge_weight:*"))


def test_integration_adapter_reads_a_published_snapshot(redis_log, tmp_path):
    """Contract check against the consumer (imported read-only from services/engine/gateway/)."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "services" / "engine" / "gateway"))
    from redis_traffic_adapter import RedisTrafficAdapter

    client, _ = redis_log
    graph_dir = tmp_path / "graph"
    graph_dir.mkdir()
    (graph_dir / "metadata.txt").write_text("schema_version=1\ngraph_version=g1\n")
    (graph_dir / "edges.csv").write_text(
        "edge_id,from_node_id,to_node_id,length_meters,speed_limit_kph,road_class\n"
        + "".join(f"{i},{i},{i + 1},10,30,x\n" for i in range(1, 4501)))
    values, metadata = snapshot(4500)
    service().publish_snapshot(client, values, metadata, ttl=900)
    directory, version = RedisTrafficAdapter(client, graph_dir, tmp_path / "out").prepare_latest()
    assert version == "ml-1-abc"
    factors = (Path(directory) / "factors.csv").read_text().splitlines()
    assert len(factors) == 1 + 4500
