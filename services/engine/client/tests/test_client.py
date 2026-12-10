"""RoutingClient against an in-process gRPC server speaking the gateway's
Struct transport, so the real wire path is exercised without the C++ engine."""
from __future__ import annotations

from concurrent import futures

import grpc
import pytest

from ecoroute_engine_client import RoutingClient, RoutingError, RoutingUnavailable, SERVICE
from ecoroute_engine_client.transport import deserialize, serialize


@pytest.fixture
def gateway():
    received = []

    def route(request, context):
        received.append(("Route", request))
        if request["vehicle_profile_id"] == "missing":
            return {"error": {"code": "UnsupportedProfile", "message": "unknown profile"}}
        return {"graph_version": "g1", "traffic_version": "t1",
                "routes": [{"road_segment_ids": ["1", "2"], "duration_seconds": 60.0}]}

    def health(request, context):
        received.append(("Health", request))
        return {"ready": True, "graph_version": "g1", "traffic_version": "t1", "worker_count": 2}

    def update(request, context):
        received.append(("UpdateTraffic", request))
        return {"traffic_version": "t2"}

    handlers = {name: grpc.unary_unary_rpc_method_handler(func, request_deserializer=deserialize,
                                                          response_serializer=serialize)
                for name, func in {"Route": route, "Health": health, "UpdateTraffic": update}.items()}
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=2))
    server.add_generic_rpc_handlers((grpc.method_handlers_generic_handler(SERVICE, handlers),))
    port = server.add_insecure_port("127.0.0.1:0")
    server.start()
    with RoutingClient(f"127.0.0.1:{port}", timeout=5) as client:
        yield client, received
    server.stop(None)


def test_health_round_trip(gateway):
    client, received = gateway
    assert client.health() == {"ready": True, "graph_version": "g1", "traffic_version": "t1",
                               "worker_count": 2.0}
    assert received == [("Health", {})]


def test_route_sends_the_gateway_payload(gateway):
    client, received = gateway
    result = client.route(origin=(18.513, 73.844), destination=(18.537, 73.868),
                          vehicle_profile_id="petrol_demo", preference=0.25,
                          departure_time_unix_seconds=1_700_000_000, max_routes=2)
    assert result["routes"][0]["road_segment_ids"] == ["1", "2"]
    assert received[-1] == ("Route", {
        "origin": [18.513, 73.844], "destination": [18.537, 73.868],
        "vehicle_profile_id": "petrol_demo", "preference": 0.25,
        "departure_time_unix_seconds": 1_700_000_000.0, "max_routes": 2.0})


def test_engine_error_becomes_routing_error(gateway):
    client, _ = gateway
    with pytest.raises(RoutingError) as caught:
        client.route(origin=(0, 0), destination=(1, 1), vehicle_profile_id="missing", preference=0.5)
    assert caught.value.code == "UnsupportedProfile"
    assert caught.value.message == "unknown profile"


def test_update_traffic_round_trip(gateway):
    client, received = gateway
    assert client.update_traffic("/data/traffic/t2") == {"traffic_version": "t2"}
    assert received[-1] == ("UpdateTraffic", {"directory": "/data/traffic/t2"})


@pytest.mark.parametrize("kwargs", [
    {"preference": 1.5},
    {"preference": -0.1},
    {"max_routes": 0},
    {"max_routes": 4},
    {"origin": (1.0,)},
])
def test_invalid_arguments_fail_before_the_network(kwargs):
    client = RoutingClient("127.0.0.1:1", timeout=1)
    args = {"origin": (0, 0), "destination": (1, 1), "vehicle_profile_id": "p", "preference": 0.5}
    with pytest.raises(ValueError):
        client.route(**{**args, **kwargs})
    client.close()


def test_unreachable_gateway_raises_routing_unavailable():
    with RoutingClient("127.0.0.1:1", timeout=0.5) as client:
        with pytest.raises(RoutingUnavailable) as caught:
            client.health()
    assert caught.value.status is not None


def test_legacy_grpc_transport_alias_still_exposes_call():
    """app/main.py imports `call` from gateway/grpc_transport.py (old path)."""
    import importlib.util
    from pathlib import Path
    path = Path(__file__).resolve().parents[2] / "gateway" / "grpc_transport.py"
    spec = importlib.util.spec_from_file_location("grpc_transport_alias", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    from ecoroute_engine_client import transport
    assert module.call is transport.call and module.SERVICE == SERVICE
