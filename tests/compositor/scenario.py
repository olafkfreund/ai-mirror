"""Run the guest's MCP client. Only QEMU's keyboard answers consent or revokes."""
import json
import os
from itertools import count
from pathlib import Path
import select
import subprocess
import time


root = Path(os.environ["XDG_RUNTIME_DIR"])
assert root == Path("/run/ai-mirror-fixture")
state_path = root / "ai-mirror" / "state.json"
audit_path = state_path.with_name("audit.jsonl")


def wait_for(check, description):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        result = check()
        if result:
            return result
        time.sleep(0.025)
    raise AssertionError(f"Timed out waiting for {description}")


def owner(name):
    state = json.loads(state_path.read_text())
    return state if state["owner"] == name else None


def audit_has(decision, request):
    for line in audit_path.read_text().splitlines():
        item = json.loads(line)
        if (item["event"] == decision and item.get("via") == "dialog-key"
                and item.get("request") == request):
            return True
    return False


def dialog_closed():
    layers = subprocess.check_output(["hyprctl", "layers", "-j"], text=True, timeout=2)
    return "omarchy-ai-mirror-confirm" not in layers


def helper_states():
    result = subprocess.run(["ps", "-C", "ai-mirror-input", "-o", "stat="],
                            stdout=subprocess.PIPE, text=True, timeout=2)
    assert result.returncode in (0, 1), result
    return result.stdout.split()


mcp = subprocess.Popen(["ai-mirror", "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                       text=True, bufsize=1)
assert mcp.stdin is not None and mcp.stdout is not None
request_ids = count(1)


def send(method, params, request_id=None):
    data = {"jsonrpc": "2.0", "method": method, "params": params}
    if request_id is not None:
        data["id"] = request_id
    mcp.stdin.write(json.dumps(data) + "\n")
    mcp.stdin.flush()


def rpc(method, params):
    request_id = next(request_ids)
    send(method, params, request_id)
    ready, _, _ = select.select([mcp.stdout], [], [], 15)
    assert ready, f"MCP timed out: {method}"
    response = json.loads(mcp.stdout.readline())
    assert response.get("id") == request_id and "result" in response, response
    return response["result"]


def call(tool, error=False, **arguments):
    result = rpc("tools/call", {"name": tool, "arguments": arguments})
    content = json.loads(result["content"][0]["text"])
    assert result["isError"] == error, content
    return content


try:
    info = rpc("initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                              "clientInfo": {"name": "compositor-fixture", "version": "1"}})
    assert info["serverInfo"]["name"] == "ai-mirror", info
    send("notifications/initialized", {})
    denied = call("control", mode="agent")
    assert denied["owner"] == "pending", denied
    (root / "deny-request").touch()
    wait_for(lambda: owner("off"), "dialog denial")
    wait_for(dialog_closed, "dismissed dialog")
    allowed = call("control", mode="agent")
    assert allowed["owner"] == "pending", allowed
    (root / "allow-request").touch()
    grant = wait_for(lambda: owner("agent"), "dialog grant")
    assert grant["enabled_by"] == "human-confirmed", grant
    # The owner change is written before its audit event.
    for decision, request in (("denied", denied), ("confirmed", allowed)):
        wait_for(lambda: audit_has(decision, request["request"]["id"]), f"audited {decision} key")
    wait_for(dialog_closed, "dismissed allow dialog")
    target = next(row for row in call("windows")["windows"] if row["title"] == "ai-mirror fixture")
    window = target["address"]
    generation = grant["generation"]
    call("window", action="focus", generation=generation, address=window)
    result = call("input", generation=generation, window=window,
                  actions=[{"type": "type", "text": "fixture-text"}])
    assert result["acked"] == 1, result
    (root / "ready-for-batch").touch()
    wait_for((root / "start-batch").is_file, "rendered control indicator")
    x, y = (start + size // 2 for start, size in zip(target["at"], target["size"]))
    # This reaches the real batch line limit and keeps the target's focus checks
    # in the loop long enough for the driver to hit the physical stop chord.
    actions = [{"type": "key_down", "keys": ["F8"]}]
    for count in (32, 25):
        actions.append({"type": "drag", "x": x, "y": y,
                        "path": [[x + index % 4, y] for index in range(count)]})
    partial = call("input", error=True, generation=generation, window=window, actions=actions)
    assert partial["code"] in ("stale_generation", "cancelled"), partial
    assert 0 < partial["delivered"] < partial["of"] == 64, partial
    assert owner("off"), partial
    refused = call("input", error=True, generation=generation, window=window,
                   actions=[{"type": "key", "keys": ["F9"]}])
    assert refused["code"] in ("not_owner", "stale_generation") and "delivered" not in refused, refused
    wait_for(lambda: all(state.startswith("Z") for state in helper_states()),
             "packaged input helper to exit after revocation")
finally:
    mcp.stdin.close()
    try:
        mcp.wait(timeout=3)
    except subprocess.TimeoutExpired:
        mcp.kill()
        mcp.wait()

assert mcp.returncode == 0 and not helper_states(), "MCP did not reap its input helper"
(root / "scenario-passed").touch()
