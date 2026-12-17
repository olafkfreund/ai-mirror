"""Run both guest SSH credentials against the private compositor."""
import json
import os
from contextlib import contextmanager
from functools import partial
from itertools import count
from pathlib import Path
import re
import select
import shutil
import socket
import subprocess
import sys
import tempfile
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


def show_form(decorated=False):
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gdk, Gtk

    window = Gtk.Window(title="Fixture form")
    window.set_decorated(decorated)
    if decorated:
        # Hyprland sends the maximized hint even to floating windows. Keep GTK's CSD shadow.
        def keep_shadow(_widget, event):
            return bool(event.changed_mask & Gdk.WindowState.MAXIMIZED)
        window.connect("window-state-event", keep_shadow)
        window.set_titlebar(Gtk.HeaderBar(title="Fixture form"))
        window.set_default_size(340, 160)
        window.set_resizable(False)  # Hyprland floats fixed-size windows.
    fixed = Gtk.Fixed()
    entry = Gtk.Entry(visibility=False, text="fixture-only")
    entry.set_size_request(220, 48)
    css = Gtk.CssProvider()
    css.load_from_data(b"decoration { box-shadow: 0 4px 12px 4px rgba(0,0,0,0.5); } "
                       b"window { background: white; } entry { background: magenta; "
                       b"border: none; border-radius: 0; box-shadow: none; }")
    Gtk.StyleContext.add_provider_for_screen(window.get_screen(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    fixed.put(entry, 40, 40)
    window.add(fixed)
    window.show_all()
    Gtk.main()


def check_form_pixels(call, args, options, box):
    from gi.repository import GdkPixbuf

    def pixels(image):
        data = image.get_pixels()
        stride, channels = image.get_rowstride(), image.get_n_channels()

        def rgb(x, y):
            start = stride * y + channels * x
            return data[start:start + 3]

        return rgb

    # Locate the actual painted entry independently of AT-SPI and the masking code.
    raw = root / "form-raw.png"
    subprocess.run(["grim", *options, str(raw)], check=True, timeout=5)
    baseline = GdkPixbuf.Pixbuf.new_from_file(str(raw))
    before = pixels(baseline)
    magenta = [(x, y) for y in range(baseline.get_height()) for x in range(baseline.get_width())
               if before(x, y) == b"\xff\x00\xff"]
    assert magenta, f"missing GTK entry in raw capture {args}"
    xs, ys = zip(*magenta)
    left, right, top, bottom = min(xs), max(xs), min(ys), max(ys)
    assert (right - left + 1, bottom - top + 1) == (220, 48), (left, top, right, bottom)
    assert 0 < left and right + 1 < baseline.get_width() and 0 < top and bottom + 1 < baseline.get_height()

    shot = call("screenshot", **args, image=False)
    image = GdkPixbuf.Pixbuf.new_from_file(shot["path"])
    assert (image.get_width(), image.get_height()) == (baseline.get_width(), baseline.get_height())
    after = pixels(image)
    lit = sum(after(x, y) != bytes(3) for y in range(top, bottom + 1) for x in range(left, right + 1))
    detail = (f"{args}: entry at {(left, top)}, AT-SPI {box}, image {image.get_width()}x{image.get_height()}, "
              f"password_fields={shot['password_fields']}")
    assert not lit, f"{detail}: {lit} non-black entry pixels"
    for x, y in [(left - 1, top + 24), (right + 1, top + 24), (left + 110, top - 1), (left + 110, bottom + 1)]:
        assert min(after(x, y)) > 180, f"{detail}: expected light pixel at {(x, y)}"
    assert shot["password_fields"] == "hidden", shot
    print(f"{detail}: entry black, four edges light")


def check_form(call, decorated=False):
    import gi
    gi.require_version("GdkPixbuf", "2.0")
    from ai_mirror import a11y

    wire = tempfile.TemporaryFile(mode="w+")
    form = subprocess.Popen(["fixture-form", "show-decorated-form" if decorated else "show-form"],
                            env={**os.environ, "WAYLAND_DEBUG": "client"}, stderr=wire)
    try:
        window = wait_for(lambda: next((w for w in call("windows")["windows"]
                                        if w["title"] == "Fixture form"), None), "mapped GTK form")
        rows = wait_for(lambda: call("a11y_find", role="password text")["nodes"], "GTK entry")
        row, = rows
        acc, atspi = a11y.resolve(row["id"])
        ext = acc.get_component_iface().get_extents(atspi.CoordType.WINDOW)
        box = (ext.x, ext.y, ext.width, ext.height) if ext else None
        if decorated:
            assert window["floating"] and window["fullscreen"] == 0, window
        else:
            assert box == (40, 40, 220, 48), box
        wx, wy = window["at"]
        width, height = window["size"] if decorated else (280, 100)
        check_form_pixels(call, {"region": [wx, wy, width, height]},
                          ["-g", f"{wx},{wy} {width}x{height}"], box)
        if decorated:
            check_form_pixels(call, {"window": window["address"]}, ["-T", window["stableId"]], box)
            # A positive final xdg geometry origin proves GTK kept the shadow after mapping.
            wire.seek(0)
            geometries = re.findall(r"set_window_geometry\((\d+), (\d+), (\d+), (\d+)\)", wire.read())
            assert geometries and all(int(n) > 0 for n in geometries[-1][:2]), geometries
            print("GTK shadow retained, xdg window geometry", geometries[-1])
    finally:
        form.terminate()
        form.wait(timeout=5)
        wire.close()


if sys.argv[1:] in (["show-form"], ["show-decorated-form"]):
    show_form(sys.argv[1] == "show-decorated-form")
    sys.exit(0)
if sys.argv[1:] == ["check-form"]:
    from ai_mirror import a11y
    a11y.ensure_enabled()
    try:
        with connect("ordinary") as tool:
            check_form(tool)
            check_form(tool, decorated=True)
    finally:
        a11y.release_bus()
    sys.exit(0)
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
(root / "scenario-passed").touch()
