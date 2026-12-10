"""CLI serve-mode contract for the additive prepare/activate commands.

Usage (via ctest): test_cli_traffic_swap.py <ecoroute_cli> <routing-engine dir>
"""
import json
import pathlib
import subprocess
import sys

exe, root = map(pathlib.Path, sys.argv[1:])
process = subprocess.Popen(
    [str(exe), "--config", str(root / "config/engine.example.conf"), "--serve"],
    stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)


def send(line):
    process.stdin.write(line + "\n")
    process.stdin.flush()
    return json.loads(process.stdout.readline())


try:
    updated = (root / "fixtures/toy_traffic_updated").as_posix()
    status = send("health")
    assert status["traffic_version"] == "toy-traffic-v1", status
    assert status.get("staged_traffic_version") == "", status

    error = send('prepare "%s"' % (root / "fixtures/missing").as_posix())
    assert "error" in error, error

    status = send('prepare "%s"' % updated)
    assert "error" not in status, status
    assert status["traffic_version"] == "toy-traffic-v1", status
    assert status["staged_traffic_version"] == "toy-traffic-v2", status

    route = send('nodes 1 4 "petrol_demo" 0.5 1800000000 3 0.25 600')
    assert route["traffic_version"] == "toy-traffic-v1", route

    error = send("activate toy-traffic-v9")
    assert error["error"]["code"] == "VersionMismatch", error

    status = send('activate "toy-traffic-v2"')
    assert status["traffic_version"] == "toy-traffic-v2", status
    assert status["staged_traffic_version"] == "", status

    route = send('nodes 1 4 "petrol_demo" 0.5 1800000000 3 0.25 600')
    assert route["traffic_version"] == "toy-traffic-v2", route

    # Existing commands are unchanged.
    assert "error" not in send('update "%s"' % updated)
    assert send("health")["ready"] is True
finally:
    process.stdin.write("quit\n")
    process.stdin.close()
    process.wait(timeout=30)
print("ok")
