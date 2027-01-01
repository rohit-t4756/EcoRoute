#!/usr/bin/env python3
"""A stand-in for the C++ engine, so that the tests don't need a map or a compiled engine.

It reads one JSON command per line and prints one JSON answer per line, like
`ecoroute_route --serve`. The profile of a route command picks what happens: "crash" exits,
"hang" never answers, "unknown" is refused and anything else gets one straight route.
"""
import json
import random
import sys
import time


def answer_route(command: dict) -> dict:
    """Creates the answer to a route command, without the id."""
    profile = command["profile"]
    if profile == "crash":
        sys.exit(1)
    if profile == "hang":
        time.sleep(60)
    if profile == "unknown":
        return {"ok": False, "error": {"kind": "bad_request", "code": "unknown_profile", "message": "unknown profile"}}

    time.sleep(random.uniform(0, 0.005))    # so that overlapping requests finish out of order
    route = {"distance_m": 100, "geometry": [command["from"], command["to"]]}
    return {"ok": True, "result": {"routes": [route], "profile": {"id": profile}, "warnings": []}}


for line in sys.stdin:
    command = json.loads(line)
    if command["cmd"] == "route":
        answer = answer_route(command)
    elif command["cmd"] == "health":
        answer = {"ok": True, "result": {"args": sys.argv[1:]}}
    else:
        answer = {"ok": True, "result": {"version": "test"}}
    print(json.dumps({"id": command["id"], **answer}), flush=True)
