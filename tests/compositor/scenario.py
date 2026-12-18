"""Run both guest SSH credentials against the private compositor."""
import json
import os
from contextlib import contextmanager
from functools import partial
from itertools import count
from pathlib import Path
import select
import shlex
import shutil
import socket
import subprocess
import sys
import time


root = Path(os.environ["XDG_RUNTIME_DIR"])
assert root == Path("/run/ai-mirror-fixture")
config_home = Path(os.environ["XDG_CONFIG_HOME"])
assert config_home == root / "config"
policy = config_home / "ai-mirror" / "unattended-enabled"
ssh_dir = Path("/run/ai-mirror-fixture-ssh")
signature = os.environ["HYPRLAND_INSTANCE_SIGNATURE"]
dialog = "omarchy-ai-mirror-confirm"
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


def audit_has(decision, via, **fields):
    for line in audit_path.read_text().splitlines():
        item = json.loads(line)
        if (item["event"] == decision and item.get("via") == via
                and all(item.get(key) == value for key, value in fields.items())):
            return True
    return False


def dialog_closed():
    layers = subprocess.check_output(["hyprctl", "layers", "-j"], text=True, timeout=2)
    return dialog not in layers


def approval_opens(events):
    # Read through an ordered socket2 marker to include events already queued by Hyprland.
    response = subprocess.check_output(
        ["hyprctl", "dispatch", 'hl.dsp.event("ai-mirror-fixture-checkpoint")'],
        text=True, timeout=5,
    )
    assert response.strip() == "ok", response
    opened = 0
    for line in events:
        if line.rstrip() == "custom>>ai-mirror-fixture-checkpoint":
            return opened
        if line.rstrip() == f"openlayer>>{dialog}":
            opened += 1
    raise AssertionError("Fixture socket2 listener disconnected")


def helper_states():
    result = subprocess.run(["ps", "-C", "ai-mirror-input", "-o", "stat="],
                            stdout=subprocess.PIPE, text=True, timeout=2)
    assert result.returncode in (0, 1), result
    return result.stdout.split()


def check_keymaps():
    wrapper = Path(shutil.which("ai-mirror")).read_text()
    # Test the same helper that the packaged MCP server uses.
    prefix = "export AI_MIRROR_HELPER="
    helper, = next(shlex.split(line.removeprefix(prefix)) for line in wrapper.splitlines()
                   if line.startswith(prefix))
    env = dict(os.environ, AI_MIRROR_EXTENT_W="800", AI_MIRROR_EXTENT_H="600")
    env.pop("AI_MIRROR_INPUT_FAIL_KEYMAP", None)
    line = "T é\n"
    checked = subprocess.run(
        ["valgrind", "--leak-check=full", "--errors-for-leak-kinds=definite",
         "--error-exitcode=9", helper],
        input=line * 50, encoding="utf-8", capture_output=True, env=env, timeout=60,
    )
    assert checked.returncode == 0, checked
    assert checked.stdout.splitlines() == ["READY"] + ["OK"] * 50, checked
    failed = subprocess.run(
        [helper], input=line * 2, encoding="utf-8", capture_output=True,
        env=dict(env, AI_MIRROR_INPUT_FAIL_KEYMAP="1"), timeout=10,
    )
    assert failed.returncode == 0, failed
    assert failed.stdout.splitlines() == ["READY", "ERR keymap", "OK"], failed
    print("Valgrind and one-shot keymap failure checks passed.", flush=True)


request_ids = count(1)


def send(mcp, method, params, request_id=None):
    data = {"jsonrpc": "2.0", "method": method, "params": params}
    if request_id is not None:
        data["id"] = request_id
    mcp.stdin.write(json.dumps(data) + "\n")
    mcp.stdin.flush()


def rpc(mcp, method, params):
    request_id = next(request_ids)
    send(mcp, method, params, request_id)
    ready, _, _ = select.select([mcp.stdout], [], [], 15)
    assert ready, f"MCP timed out: {method}"
    line = mcp.stdout.readline()
    assert line, f"SSH closed before replying to {method}"
    response = json.loads(line)
    assert response.get("id") == request_id and "result" in response, response
    return response["result"]


def call(mcp, tool, error=False, **arguments):
    result = rpc(mcp, "tools/call", {"name": tool, "arguments": arguments})
    content = json.loads(result["content"][0]["text"])
    assert result["isError"] == error, content
    return content


@contextmanager
def connect(credential, *remote_command):
    mcp = subprocess.Popen(
        ["ssh", "-F", "/dev/null", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
         "-o", "IdentityAgent=none", "-o", "IdentitiesOnly=yes", "-o", "StrictHostKeyChecking=yes",
         "-o", "GlobalKnownHostsFile=/dev/null", "-o", f"UserKnownHostsFile={ssh_dir / 'known_hosts'}",
         "-i", str(ssh_dir / credential), "fixture@127.0.0.1", *remote_command],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1,
    )
    try:
        info = rpc(mcp, "initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                                      "clientInfo": {"name": "compositor-fixture", "version": "1"}})
        assert info["serverInfo"]["name"] == "ai-mirror", info
        expected = {"ordinary": "ask the person at the keyboard", "unattended": "armed this live session"}
        assert expected[credential] in info["instructions"], info
        send(mcp, "notifications/initialized", {})
        yield partial(call, mcp)
    finally:
        mcp.stdin.close()
        try:
            mcp.wait(timeout=5)
        except subprocess.TimeoutExpired:
            mcp.kill()
            mcp.wait()
        mcp.stdout.close()
    assert mcp.returncode == 0, f"{credential} SSH exited with {mcp.returncode}"


def check_doctor(expected):
    report = json.loads(subprocess.check_output(["ai-mirror", "doctor"], text=True, timeout=20))
    helper = report.get("confirmation_helper", {})
    assert helper.get("status") == expected, (expected, report)
    diagnostic = Path(shutil.which("ai-mirror")).resolve(strict=True)
    dialog_path = (Path("/etc/ai-mirror-fixture/qml/stale/confirmation-helper").resolve(strict=True)
                   if expected == "mismatch" else diagnostic)
    assert helper["diagnostic_path"] == str(diagnostic) and helper["dialog_path"] == str(dialog_path), helper
    print("doctor", helper, flush=True)


def exercise_stale(call):
    check_doctor("mismatch")
    pending = call("control", mode="agent")
    assert pending["owner"] == "pending", pending
    request = owner("pending")["request"]
    assert request["id"] == pending["request"]["id"], pending
    (root / "stale-request").touch()
    generation = pending["generation"] + 1
    # The fixture helper writes the legacy state without starting a watchdog.
    grant = wait_for(lambda: owner("agent"), "legacy grant publication")
    assert grant["generation"] == generation and grant["instance"] == signature, grant
    assert "idle_deadline" not in grant, grant
    refused = call("clipboard", error=True, action="write", text="fixture-stale", generation=generation)
    assert refused["code"] == "not_owner", refused
    off = wait_for(lambda: owner("off"), "legacy grant revocation")
    assert off["generation"] == generation + 1 and off["why"] == "this grant must be renewed; ask again", off
    wait_for(lambda: audit_has("legacy", None, holder=request["server"]["pid"]), "holder's legacy audit event")
    print(f"Audited legacy revocation at generation {off['generation']}; clipboard write refused: {refused}",
          flush=True)


def exercise_ordinary(call, events):
    denied = call("control", mode="agent")
    assert denied["owner"] == "pending", denied
    assert wait_for(lambda: not dialog_closed() and approval_opens(events),
                    "mapped deny dialog and its socket2 open event") == 1
    (root / "deny-request").touch()
    wait_for(lambda: owner("off"), "dialog denial")
    wait_for(dialog_closed, "dismissed dialog")
    allowed = call("control", mode="agent")
    assert allowed["owner"] == "pending", allowed
    assert wait_for(lambda: not dialog_closed() and approval_opens(events),
                    "mapped allow dialog and its socket2 open event") == 1
    (root / "allow-request").touch()
    grant = wait_for(lambda: owner("agent"), "dialog grant")
    assert grant["enabled_by"] == "human-confirmed", grant
    # The owner change is written before its audit event.
    for decision, request in (("denied", denied), ("confirmed", allowed)):
        wait_for(lambda: audit_has(decision, "dialog-key", request=request["request"]["id"]),
                 f"audited {decision} key")
    wait_for(dialog_closed, "dismissed allow dialog")
    paused = call("control", mode="handoff", reason="Review the fixture", limit=30)
    assert paused["owner"] == "handoff", paused
    def card_visible():
        return "omarchy-ai-mirror-handoff" in subprocess.check_output(["hyprctl", "layers", "-j"], text=True)
    wait_for(card_visible, "handoff card")
    handoff_id = owner("handoff")["handoff"]["id"]
    resumed = json.loads(subprocess.check_output(["ai-mirror", "control", "resume", "--id", handoff_id], text=True))
    wait_for(lambda: not card_visible(), "dismissed handoff card")
    window = next(row["address"] for row in call("windows")["windows"] if row["title"] == "ai-mirror fixture")
    generation = resumed["generation"]
    call("window", action="focus", address=window, generation=generation)
    call("input", generation=generation, window=window, actions=[
        {"type": "type", "text": "resumed"}, {"type": "key", "keys": ["CTRL", "A"]},
        {"type": "key", "keys": ["CTRL", "C"]}])
    wait_for(lambda: call("clipboard", action="read")["text"] == "resumed",
             "resumed text copied from fixture")
    call("input", generation=generation, window=window, actions=[{"type": "key", "keys": ["BACKSPACE"]}])
    assert call("control", mode="off")["owner"] == "off"


def policy_refused(call, events):
    off = owner("off")
    assert off and "armed_instance" not in off, off
    refused = call("control", error=True, mode="agent")
    assert refused["code"] == "remote_policy", refused
    assert owner("off") == off, "a refused policy request changed control state"
    assert dialog_closed() and approval_opens(events) == 0, "a refused policy request opened a dialog"


def arm():
    result = subprocess.check_output(["ai-mirror", "control", "arm"], text=True, timeout=10)
    armed = json.loads(result)
    assert armed["owner"] == "off" and armed["armed_instance"] == signature, armed


def request_unattended(call, events):
    response = call("control", mode="agent")
    assert response["owner"] == "agent", response
    grant = owner("agent")
    assert grant and grant["generation"] == response["generation"], (grant, response)
    assert grant["enabled_by"] == "remote-policy", grant
    assert grant["instance"] == grant["armed_instance"] == signature, grant
    assert audit_has("confirmed", "remote-policy", pid=grant["held_by"]["pid"]), grant
    assert dialog_closed() and approval_opens(events) == 0, "unattended grant opened a dialog"
    return grant


def exercise_unattended(call, events):
    grant = request_unattended(call, events)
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
    for path_length in (32, 25):
        actions.append({"type": "drag", "x": x, "y": y,
                        "path": [[x + index % 4, y] for index in range(path_length)]})
    interrupted = call("input", error=True, generation=generation, window=window, actions=actions)
    assert interrupted["code"] in ("stale_generation", "cancelled"), interrupted
    assert 0 < interrupted["delivered"] < interrupted["of"] == 64, interrupted
    assert owner("off"), interrupted
    refused = call("input", error=True, generation=generation, window=window,
                   actions=[{"type": "key", "keys": ["F9"]}])
    assert refused["code"] in ("not_owner", "stale_generation") and "delivered" not in refused, refused
    wait_for(lambda: all(state.startswith("Z") for state in helper_states()),
             "packaged input helper to exit after revocation")
    assert dialog_closed() and approval_opens(events) == 0, "unattended input opened a dialog"


if sys.argv[1:] == ["stale"]:
    with connect("ordinary") as tool:
        exercise_stale(tool)
    (root / "stale-passed").touch()
    sys.exit(0)
if sys.argv[1:] == ["matching"]:
    check_doctor("matching")
    sys.exit(0)

with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
    listener.settimeout(5)
    listener.connect(str(root / "hypr" / signature / ".socket2.sock"))
    with listener.makefile("r") as events:
        assert approval_opens(events) == 0, "approval dialog opened before any request"
        (root / "socket2-ready").touch()
        with connect("unattended", "ai-mirror", "mcp", "--unexpected") as tool:
            policy_refused(tool, events)
        arm()
        with connect("ordinary", "/run/current-system/sw/bin/ai-mirror", "_mcp-unattended", str(policy)) as tool:
            exercise_ordinary(tool, events)
        with connect("unattended", "ai-mirror", "mcp", "--unexpected") as tool:
            exercise_unattended(tool, events)
        assert not helper_states(), "MCP did not reap its input helper"
        with connect("unattended") as tool:
            policy_refused(tool, events)
        wait_for((root / "stop-observed").is_file, "owner stop to clear the frame and release F8")
        arm()
        with connect("unattended", "ai-mirror-mcp-unattended", "/nonexistent-marker") as tool:
            request_unattended(tool, events)
        off = wait_for(lambda: owner("off"), "release on SSH disconnect")
        assert off["armed_instance"] == signature, off
check_keymaps()
(root / "scenario-passed").touch()
