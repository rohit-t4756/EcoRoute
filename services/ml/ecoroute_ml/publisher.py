"""The Redis traffic snapshot contract: the ML module's output interface.

Spec: services/engine/docs/api.md, "Redis traffic snapshot contract".
Consumer: services/engine/gateway/redis_traffic_adapter.py.
"""
from __future__ import annotations

import json
from dataclasses import dataclass

# One immutable hash per snapshot, then a pointer written last, then a Pub/Sub event.
POINTER_KEY = "traffic:latest"
BATCH_KEY_PREFIX = "traffic:batch:"
PUBLISHED_CHANNEL = "traffic.published"
HSET_BATCH_SIZE = 2000


@dataclass(frozen=True)
class PublishResult:
    version: str
    edges: int


def publish_snapshot(client, values, metadata, ttl, batch_size=HSET_BATCH_SIZE) -> int:
    """Publish one traffic snapshot; returns the number of Pub/Sub receivers.

    1. HSET traffic:batch:<version> in batches and EXPIRE it, pipelined without
       MULTI, so Redis is never blocked by one large transaction. Readers do not
       look at the hash until the pointer names it.
    2. SET traffic:latest last, only after the whole hash is written.
    3. PUBLISH traffic.published with the same metadata JSON.
    A failure before step 2 leaves the previous pointer in place; the partial
    hash is unreferenced and expires.
    """
    if not values:
        raise ValueError("Refusing to publish an empty traffic snapshot")
    key = BATCH_KEY_PREFIX + metadata["traffic_version"]
    items = list(values.items())
    with client.pipeline(transaction=False) as pipe:
        for start in range(0, len(items), batch_size):
            pipe.hset(key, mapping=dict(items[start:start + batch_size]))
        pipe.expire(key, ttl)
        pipe.execute()
    payload = json.dumps(metadata, separators=(",", ":"))
    client.set(POINTER_KEY, payload, ex=ttl)
    return client.publish(PUBLISHED_CHANNEL, payload)
