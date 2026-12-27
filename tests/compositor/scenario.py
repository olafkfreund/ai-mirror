"""Run both guest SSH credentials against the private compositor."""
import json
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from functools import partial
from itertools import count
from pathlib import Path
import re
import select
import shlex
import shutil
import socket
from statistics import median
import subprocess
import sys
import tempfile
import threading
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


def wait_for(check, description, timeout=10):
    deadline = time.monotonic() + timeout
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
    assert error is None or result["isError"] == error, content  # None: the caller judges the reply
    return content


@contextmanager
def connect(credential, *remote_command, atspi=None):
    if credential is None:
        command = ["ai-mirror", "mcp"]
    else:
        command = [
            "ssh", "-F", "/dev/null", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
            "-o", "IdentityAgent=none", "-o", "IdentitiesOnly=yes", "-o", "StrictHostKeyChecking=yes",
            "-o", "GlobalKnownHostsFile=/dev/null", "-o", f"UserKnownHostsFile={ssh_dir / 'known_hosts'}",
            "-i", str(ssh_dir / credential), "fixture@127.0.0.1", *remote_command,
        ]
    env = dict(os.environ, AI_MIRROR_ATSPI=atspi) if atspi is not None else None
    mcp = subprocess.Popen(command, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                           text=True, bufsize=1)
    try:
        info = rpc(mcp, "initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                                      "clientInfo": {"name": "compositor-fixture", "version": "1"}})
        assert info["serverInfo"]["name"] == "ai-mirror", info
        expected = {"ordinary": "ask the person at the keyboard", "unattended": "armed this live session"}
        assert expected[credential or "ordinary"] in info["instructions"], info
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


def one_grant_task(call, grant, events, dialog_opens):
    from ai_mirror import a11y, host

    generation = grant["generation"]
    target = next(row for row in call("windows")["windows"] if row["title"] == "ai-mirror fixture")
    window = target["address"]

    def input_at(address, *actions, error=False):
        return call("input", generation=generation, window=address, actions=list(actions), error=error)

    def key(*keys):
        return {"type": "key", "keys": keys}

    def typed_text(text):
        return {"type": "type", "text": text}

    def target_row():
        return next(row for row in call("windows")["windows"] if row["address"] == window)

    def copy_is(text):
        input_at(window, key("CTRL", "A"), key("CTRL", "C"))
        wait_for(lambda: call("clipboard", action="read")["text"] == text, f"fixture text {text!r}")

    call("window", action="focus", address=window, generation=generation)
    x, y = target["at"]
    input_at(window, {"type": "click", "x": x + 40, "y": y + 40})

    def popup_painted():
        pixel = subprocess.check_output(
            ["grim", "-t", "ppm", "-g", f"{x + 40},{y + 68} 1x1", "-"], timeout=3)
        return pixel[-3:] == b"\xff\xff\xff"

    wait_for(popup_painted, "painted popup item")
    input_at(window, {"type": "click", "x": x + 40, "y": y + 68})
    wait_for(lambda: target_row()["title"] == "popup-chosen", "popup selection")

    with tempfile.TemporaryFile(mode="w+") as output:
        chooser = subprocess.Popen(
            ["zenity", "--file-selection", "--title=Fixture file chooser"],
            stdin=subprocess.DEVNULL, stdout=output,
        )
        try:
            chooser_window = wait_for(
                lambda: next((row["address"] for row in call("windows")["windows"]
                              if row["title"] == "Fixture file chooser"), None),
                "mapped file chooser",
            )
            wait_for(lambda: active_window() == chooser_window, "focused file chooser")
            error = input_at(window, typed_text("wrong target"), error=True)
            assert error["code"] == "wrong_target", error
            assert error["focused"]["address"] == chooser_window and error["focused"]["same_pid"] is False, error
            assert error["focused"]["opened_since_grant"] is True, error
            input_at(chooser_window, key("CTRL", "L"))
            wait_for(lambda: (a11y.focused(chooser_window) or {}).get("role") in ("entry", "text"),
                     "chooser location entry")
            input_at(chooser_window, typed_text("/etc/hostname"))
            input_at(chooser_window, key("ENTER"))
            assert chooser.wait(timeout=10) == 0, "chooser did not accept the path"
            output.seek(0)
            assert output.read().strip() == "/etc/hostname"
        finally:
            if chooser.poll() is None:
                chooser.terminate()
                chooser.wait(timeout=5)

    call("window", action="focus", address=window, generation=generation)
    trigger = root / "toast"
    trigger.touch()
    try:
        mapped = call("wait", layer="fixture-toast", timeout=5)
        assert mapped["result"] == "confirmed", mapped
        snapshot = host.layer_keyboard()
        if snapshot is None:
            error = input_at(window, typed_text("blocked"), error=True)
            assert error["code"] == "wrong_target", error
            assert any(row["namespace"] == "fixture-toast" for row in error["blocking"]), error
        else:
            assert any(row["namespace"] == "fixture-toast" and row["interactivity"] == 0
                       for row in snapshot), snapshot
            input_at(window, typed_text("toast passed"))
            copy_is("toast passed")
            input_at(window, key("BACKSPACE"))
    finally:
        trigger.unlink()
    absent = call("wait", layer="fixture-toast", absent=True, timeout=5)
    assert absent["result"] == "confirmed", absent
    if snapshot is None:
        input_at(window, typed_text("toast closed"))
        copy_is("toast closed")
        input_at(window, key("BACKSPACE"))

    call("window", action="workspace", address=window, workspace="9", generation=generation)
    second = next(row["id"] for row in host.monitors() if row["name"] == "FIXTURE2")
    moved = target_row()
    assert moved["monitor"] == second and moved["workspace"] == "9", moved
    call("window", action="focus", address=window, generation=generation)
    input_at(window, typed_text("moved"))
    copy_is("moved")
    input_at(window, key("BACKSPACE"))
    # Restore the layout expected by the handoff and held-key scenarios.
    call("window", action="workspace", address=window, workspace=target["workspace"], generation=generation)
    call("window", action="focus", address=window, generation=generation)
    current = owner("agent")
    assert current and current["generation"] == generation and current["grant_id"] == grant["grant_id"], current
    dialog_opens += approval_opens(events)
    assert dialog_opens == 1 and dialog_closed(), dialog_opens
    print(f"one-grant task verified (confirmation dialog opens: {dialog_opens})", flush=True)


PREVIEW_TEXT = "Preview fixture marker"
PREVIEW_COLOR = bytes.fromhex("29ec72")


def show_preview():
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk

    window = Gtk.Window(title="Fixture preview")
    window.set_default_size(320, 180)
    entry = Gtk.Entry()
    entry.get_accessible().set_name("Preview fixture entry")
    css = Gtk.CssProvider()
    css.load_from_data(b"window.changed { background: #29ec72; }")
    window.get_style_context().add_provider(css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    box.pack_start(entry, False, False, 12)
    window.add(box)

    def changed(widget):
        text = widget.get_text()
        if text == PREVIEW_TEXT:
            window.get_style_context().add_class("changed")
        (root / "preview-text").write_text(text)

    entry.connect("changed", changed)
    window.show_all()
    Gtk.main()


def check_preview(call, generation, focused):
    import gi
    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf
    from ai_mirror import control, host

    def set_visibility(mode):
        subprocess.run(["ai-mirror", "preview", mode], check=True, timeout=5, stdout=subprocess.DEVNULL)

    set_visibility("hide")
    form = subprocess.Popen(["fixture-form", "show-preview"])
    try:
        def window_row():
            return next((row for row in call("windows")["windows"] if row["title"] == "Fixture preview"), None)

        window = wait_for(window_row, "mapped preview GTK window")
        node, = wait_for(lambda: call("a11y_find", name="Preview fixture entry")["nodes"], "GTK preview entry")
        call("window", action="workspace", address=window["address"], workspace="8", generation=generation)
        call("window", action="focus", address=focused, generation=generation)
        wait_for(lambda: active_window() == focused, "focused typing fixture")
        assert window_row()["workspace"] == "8" and "8" not in host.visible_workspaces()
        monitor = host.monitor()
        output = monitor["name"]
        assert output in ("FIXTURE", "FIXTURE2"), monitor
        output_region = [monitor[k] for k in ("x", "y", "w", "h")]
        preview_box = (monitor["x"], monitor["y"] + monitor["h"] - 336, 336, 336)
        assert monitor["w"] >= 336 and monitor["h"] >= 336, monitor

        def footprint(path, region):
            image = GdkPixbuf.Pixbuf.new_from_file(str(path))
            data, stride, channels = image.get_pixels(), image.get_rowstride(), image.get_n_channels()
            x, y, w, h = region
            bx, by, bw, bh = preview_box
            width, height = image.get_width(), image.get_height()
            left, top = round((bx - x) * width / w), round((by - y) * height / h)
            right, bottom = round((bx + bw - x) * width / w), round((by + bh - y) * height / h)
            return [data[i:i + 3] for row in range(top, bottom)
                    for i in range(row * stride + left * channels, row * stride + right * channels, channels)]

        def owner_pixels():
            raw = root / "preview-owner.png"
            subprocess.run(["grim", "-o", output, str(raw)], check=True, timeout=5)
            return footprint(raw, output_region)

        def agent_pixels():
            shot = call("screenshot", output=output, image=False)
            assert shot["output"] == output and shot["region"] == output_region, shot
            return footprint(shot["path"], shot["region"])

        def preview_ready():
            preview = control.read_state().get("preview", {})
            return (preview.get("address") == window["address"] and preview.get("mask") == "none"
                    and requested_at <= preview["vetted_at"]
                    and time.time() - preview["vetted_at"] < 5)

        baseline = owner_pixels()
        set_visibility("show")
        requested_at = time.time()
        acted = call("a11y_act", node=node["id"], action="set_text", text=PREVIEW_TEXT,
                     generation=generation, error=None)
        # A readback may fail on a hidden workspace; delivery is proven by the fixture itself.
        assert acted.get("ok") or (acted.get("code") == "not_confirmed" and acted.get("delivered", True)), acted
        print("preview set_text readback on a hidden workspace:", acted.get("code") or "verified", flush=True)
        text_file = root / "preview-text"
        assert wait_for(lambda: text_file.exists() and text_file.read_text() == PREVIEW_TEXT, "fixture text delivered")
        assert active_window() == focused and "8" not in host.visible_workspaces()
        wait_for(preview_ready, "fresh vetting for the hidden GTK window")

        def rendered():
            pixels = owner_pixels()
            if pixels.count(PREVIEW_COLOR) > 100:
                return "live fixture"
            # Both the fixture theme and Standalone.qml have a solid placeholder background.
            for color in (b"\xee\xee\xee", b"\x17\x19\x1d"):
                if sum(p == color and p != b for p, b in zip(pixels, baseline)) > 100:
                    return "not rendered while hidden placeholder"
            return None

        outcome = wait_for(rendered, "live or fallback preview in the owner capture")
        if outcome != "live fixture":
            # The placeholder is also painted while the first live frame is pending.
            time.sleep(0.5)
            outcome = rendered()
        assert outcome and preview_ready(), "preview disappeared before the owner observation"
        masked = agent_pixels()
        assert masked and all(pixel == bytes(3) for pixel in masked), "agent preview footprint was not black"
        assert preview_ready() and rendered(), "preview disappeared before typing"

        call("input", generation=generation, window=focused, actions=[
            {"type": "type", "text": "preview passed"},
            {"type": "key", "keys": ["CTRL", "A"]},
            {"type": "key", "keys": ["CTRL", "C"]},
        ])
        wait_for(lambda: call("clipboard", action="read")["text"] == "preview passed", "typing with the preview shown")
        call("input", generation=generation, window=focused, actions=[{"type": "key", "keys": ["BACKSPACE"]}])

        requested_at = time.time()
        again = call("a11y_act", node=node["id"], action="set_text", text=PREVIEW_TEXT,
                     generation=generation, error=None)
        assert again.get("ok") or again.get("code") == "not_confirmed", again
        wait_for(preview_ready, "renewed hidden preview")
        wait_for(rendered, "preview before hiding")
        set_visibility("hide")
        # The overlay repaints after the file changes, so the footprint stays masked while control is held.
        still = agent_pixels()
        assert still and all(pixel == bytes(3) for pixel in still), "hidden preview footprint was not masked"
        wait_for(lambda: rendered() is None, "preview gone from the owner capture")
        assert control.read_state().get("preview", {}).get("address") == window["address"]
        assert call("control", mode="off")["owner"] == "off"
        off = control.read_state()
        assert off["owner"] == "off" and "preview" not in off, off
        print(f"live preview verified on {output}: {outcome}", flush=True)
    finally:
        subprocess.run(["ai-mirror", "preview", "show"], check=True, timeout=5, stdout=subprocess.DEVNULL)
        form.terminate()
        form.wait(timeout=5)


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
    dialog_opens = wait_for(lambda: not dialog_closed() and approval_opens(events),
                            "mapped allow dialog and its socket2 open event")
    assert dialog_opens == 1
    (root / "allow-request").touch()
    grant = wait_for(lambda: owner("agent"), "dialog grant")
    assert grant["enabled_by"] == "human-confirmed", grant
    # The owner change is written before its audit event.
    for decision, request in (("denied", denied), ("confirmed", allowed)):
        wait_for(lambda: audit_has(decision, "dialog-key", request=request["request"]["id"]),
                 f"audited {decision} key")
    wait_for(dialog_closed, "dismissed allow dialog")
    one_grant_task(call, grant, events, dialog_opens)
    paused = call("control", mode="handoff", reason="Review the fixture", limit=30)
    assert paused["owner"] == "handoff", paused
    def card_visible():
        return "omarchy-ai-mirror-handoff" in subprocess.check_output(["hyprctl", "layers", "-j"], text=True)
    wait_for(card_visible, "handoff card")
    handoff_id = owner("handoff")["handoff"]["id"]
    resumed = json.loads(subprocess.check_output(["ai-mirror", "control", "resume", "--id", handoff_id], text=True))
    wait_for(lambda: not card_visible(), "dismissed handoff card")
    window = next(row["address"] for row in call("windows")["windows"] if row["title"] == "popup-chosen")
    generation = resumed["generation"]
    call("window", action="focus", address=window, generation=generation)
    call("input", generation=generation, window=window, actions=[
        {"type": "type", "text": "resumed"}, {"type": "key", "keys": ["CTRL", "A"]},
        {"type": "key", "keys": ["CTRL", "C"]}])
    wait_for(lambda: call("clipboard", action="read")["text"] == "resumed",
             "resumed text copied from fixture")
    call("input", generation=generation, window=window, actions=[{"type": "key", "keys": ["BACKSPACE"]}])
    check_preview(call, generation, window)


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
    target = next(row for row in call("windows")["windows"] if row["title"] == "popup-chosen")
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
    # A small region is zoomed (#146), so map raw-capture pixels through the reported scale.
    scale = image.get_width() / baseline.get_width()
    assert scale >= 1 and image.get_height() == round(baseline.get_height() * scale), (shot, scale)
    after = pixels(image)

    def at(x, y):  # the centre of raw pixel (x, y) in the screenshot
        return after(int((x + 0.5) * scale), int((y + 0.5) * scale))
    lit = sum(at(x, y) != bytes(3) for y in range(top, bottom + 1) for x in range(left, right + 1))
    detail = (f"{args}: entry at {(left, top)}, AT-SPI {box}, image {image.get_width()}x{image.get_height()}, "
              f"scale {scale}, password_fields={shot['password_fields']}")
    assert not lit, f"{detail}: {lit} non-black entry pixels"
    for x, y in [(left - 1, top + 24), (right + 1, top + 24), (left + 110, top - 1), (left + 110, bottom + 1)]:
        assert min(at(x, y)) > 180, f"{detail}: expected light pixel at {(x, y)}"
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


# -- #144 step 9: the focus round trip of a risky batch, against the real dialog and a real GTK text field.

ask_path = state_path.with_name("ask.json")
TEXT = "one\ntwo"


def typed(name):
    return (root / f"ask-{name}.txt").read_text()


def show_text(name):
    """A window with one multi-line text field. Every change of its text is written to a file."""
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk

    window = Gtk.Window(title=f"Fixture {name}")
    window.set_default_size(300, 200)
    view = Gtk.TextView()
    buffer = view.get_buffer()
    target = root / f"ask-{name}.txt"

    def changed(_buffer):
        target.write_text(buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True))

    buffer.connect("changed", changed)
    window.add(view)
    window.show_all()
    view.grab_focus()
    changed(buffer)
    Gtk.main()


def pending_ask():
    try:
        return json.loads(ask_path.read_text())
    except (OSError, ValueError):
        return None


def active_window():
    return json.loads(subprocess.check_output(["hyprctl", "activewindow", "-j"], text=True, timeout=2)).get("address")


def ask_case(call, marker, error, before, during=None, **arguments):
    """Send one batch that must ask. The driver answers in the dialog once `marker` exists."""
    box = {}

    def run():
        try:
            box["reply"] = call("input", error=error, **arguments)
        except BaseException as exc:  # noqa: BLE001 - handed to the main thread
            box["failed"] = exc

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    wait_for(lambda: pending_ask() or box, "the question, or the batch's own reply")
    request = pending_ask()
    assert request and not box and (typed("notes"), typed("other")) == before, (
        f"a pending ask exists before the text arrives: ask={request}, reply={box}, "
        f"notes={typed('notes')!r}, other={typed('other')!r}")
    wait_for(lambda: not dialog_closed(), "the mapped ask dialog")
    if during:
        during()
    (root / marker).touch()
    thread.join(25)
    assert not thread.is_alive(), f"the batch did not return after {marker}"
    if "failed" in box:
        raise box["failed"]
    wait_for(dialog_closed, "dismissed ask dialog")
    return request, box["reply"]


def check_ask(call):
    from ai_mirror import a11y, host

    pending = call("control", mode="agent")
    assert pending["owner"] == "pending", pending
    wait_for(lambda: not dialog_closed(), "mapped grant dialog")
    (root / "ask-grant-request").touch()
    generation = wait_for(lambda: owner("agent"), "dialog grant")["generation"]
    wait_for(dialog_closed, "dismissed grant dialog")
    apps = [subprocess.Popen(["fixture-form", "show-text", name]) for name in ("other", "notes")]
    try:
        def address(name):
            return next((w["address"] for w in call("windows")["windows"] if w["title"] == f"Fixture {name}"), None)

        notes = wait_for(lambda: address("notes"), "mapped notes window")
        other = wait_for(lambda: address("other"), "mapped other window")
        wait_for(lambda: (root / "ask-notes.txt").is_file() and (root / "ask-other.txt").is_file(), "text files")
        call("window", action="focus", generation=generation, address=notes)
        batch = dict(generation=generation, window=notes, actions=[{"type": "type", "text": TEXT}])

        # (a) yes: the question comes first, and the text then arrives in the window it was meant for.
        request, reply = ask_case(call, "ask-yes-request", False, ("", ""), **batch)
        assert reply["acked"] == 3, reply  # the text, Enter, the text
        wait_for(lambda: typed("notes") == TEXT, f"the text in the notes window, got {typed('notes')!r}")
        assert typed("other") == "", typed("other")
        wait_for(lambda: audit_has("ask-confirmed", "dialog-key", rule="input"), "audited yes")
        print(f"(a) yes: asked as {request['role']!r} before any text, then {TEXT!r} arrived in the notes window",
              flush=True)

        # How long the gate's focus read takes on a real GTK application (step 7 left this unmeasured).
        wait_for(lambda: active_window() == notes, "focus back on the notes window")
        times = []
        for _ in range(20):
            start = time.perf_counter()
            focus = a11y.focused(notes)
            times.append((time.perf_counter() - start) * 1000)
        assert focus and focus["multi_line"], focus
        times.sort()
        print(f"a11y.focused on the GTK text window: median {times[10]:.1f} ms, min {times[0]:.1f} ms, "
              f"max {times[-1]:.1f} ms over 20 reads; role {focus['role']!r}, identity {focus['identity']}",
              flush=True)

        # (b) no: nothing arrives, and the grant is kept.
        request, reply = ask_case(call, "ask-no-request", True, (TEXT, ""), **batch)
        assert reply["code"] == "declined", reply
        time.sleep(0.7)
        assert (typed("notes"), typed("other")) == (TEXT, ""), (typed("notes"), typed("other"))
        assert owner("agent")["generation"] == generation, owner("agent")
        wait_for(lambda: audit_has("ask-denied", "dialog-key", rule="input"), "audited no")
        print(f"(b) no: {reply['code']}, nothing arrived, grant kept", flush=True)

        # (c) yes, but another window is brought to the front during the question. Hyprland 0.56 ignores
        # a focus dispatch while the dialog holds the keyboard, so focus cannot be stolen at all; a
        # compositor that honours it must get wrong_target. Either way nothing reaches the other window.
        wait_for(lambda: active_window() == notes, "focus back on the notes window")
        moved = {}

        def bring_other_forward():
            subprocess.run(["hyprctl", "dispatch", host.window_dispatch("focus", other)], check=True, timeout=5,
                           stdout=subprocess.DEVNULL)
            time.sleep(0.5)
            moved["other"] = active_window() == other

        request, reply = ask_case(call, "ask-other-request", None, (TEXT, ""), bring_other_forward, **batch)
        if moved["other"]:
            assert reply.get("code") == "wrong_target", reply
            time.sleep(0.7)
            assert (typed("notes"), typed("other")) == (TEXT, ""), (typed("notes"), typed("other"))
            assert active_window() == other, (active_window(), other)
            outcome = f"{reply['code']}, nothing arrived in either window"
        else:
            assert reply.get("acked") == 3 and reply.get("window") == notes, reply
            wait_for(lambda: typed("notes") == TEXT * 2, f"the text again in the notes window, got {typed('notes')!r}")
            assert typed("other") == "", typed("other")
            outcome = "the focus change was refused while the question was open; the text arrived only in notes"
        print(f"(c) yes with another window brought forward: {outcome}", flush=True)
        assert call("control", mode="off")["owner"] == "off"
    finally:
        for app in apps:
            app.terminate()
        for app in apps:
            app.wait(timeout=5)


# Issue #143: point rings a control for the person, and changes nothing else on the desktop.
POINT_BUTTON = "Ring target"
POINT_LABEL = f"Agent: {POINT_BUTTON}"
RING = bytes.fromhex("202020")  # qml/Commons/Color.qml: appearance.selected
HALO = bytes.fromhex("eeeeee")  # appearance.background: the ring's outline and the label's fill


def show_point(title, label):
    """A blue window with one magenta button, so neither ring colour is on screen without the overlay."""
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gdk, Gtk

    window = Gtk.Window(title=title)
    window.set_decorated(False)
    css = Gtk.CssProvider()
    css.load_from_data(b"window { background: #3060a0; } button { background: magenta; color: white; "
                       b"border: none; border-radius: 0; box-shadow: none; text-shadow: none; }")
    Gtk.StyleContext.add_provider_for_screen(window.get_screen(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    def received(_widget, event):
        with (root / "point-input").open("a") as log:
            log.write(f"{title}: {event.type.value_nick}\n")
        return False

    button = Gtk.Button(label=label)
    button.set_size_request(160, 40)
    for widget in (window, button):
        widget.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.KEY_PRESS_MASK)
        widget.connect("button-press-event", received)
        widget.connect("key-press-event", received)
    fixed = Gtk.Fixed()
    fixed.put(button, 60, 120)
    if title == "KeePassXC":
        fixed.set_size_request(700, 480)
        window.set_resizable(False)  # Hyprland floats fixed-size windows, over the tiled ones.
    window.add(fixed)
    window.show_all()
    Gtk.main()


def capture(region):
    """An owner-side capture as a function from a global pixel to its colour."""
    from ai_mirror import image

    x, y, w, h = region
    raw = subprocess.run(["grim", "-s", "1", "-t", "ppm", "-g", f"{x},{y} {w}x{h}", "-"],
                         check=True, timeout=5, stdout=subprocess.PIPE).stdout
    pixels = image.read_ppm(raw)
    assert len(pixels) == 8 + w * h * 3, (region, len(pixels))

    def rgb(px, py):
        assert x <= px < x + w and y <= py < y + h, (px, py, region)
        start = 8 + ((py - y) * w + px - x) * 3
        return pixels[start:start + 3]

    return rgb


def point_mark(box):
    """Shares of the expected pixels painted now: ring, halo and label fill, and dark label text."""
    x, y, w, h = box
    rgb = capture([x - 8, y - 8, w + 16, h + 48])
    # Straight parts only: the corners are rounded and blended.
    across, down = range(x + 10, x + w - 10), range(y + 8, y + h - 8)
    ring = ([(i, j) for i in across for j in (y - 4, y - 3, y - 2, y + h + 1, y + h + 2, y + h + 3)]
            + [(i, j) for j in down for i in (x - 4, x - 3, x - 2, x + w + 1, x + w + 2, x + w + 3)])
    halo = [(i, j) for i in across for j in (y - 5, y + h + 4)] + [(i, j) for j in down for i in (x - 5, x + w + 4)]
    # The label hangs 4 px below the ring; stay inside its border and its 8 px side padding.
    label = [(i, j) for i in range(x + 4, x + 104) for j in range(y + h + 11, y + h + 27)]

    def share(points, colour):
        return round(sum(rgb(*point) == colour for point in points) / len(points), 3)

    return {"ring": share(ring, RING), "halo": share(halo, HALO),
            "label": share(label, HALO),
            # Antialiased letters rarely reach the exact text colour, so count anything dark.
            "text": round(sum(max(rgb(*point)) < 0x88 for point in label) / len(label), 3)}


def mark_shown(box):
    mark = point_mark(box)
    return mark if min(mark["ring"], mark["halo"]) > 0.95 and mark["label"] > 0.4 and mark["text"] > 0.05 else None


def mark_gone(box):
    mark = point_mark(box)  # not the text: an empty workspace is dark there too
    return mark["ring"] == mark["halo"] == mark["label"] == 0


def desktop():
    def query(name):
        return json.loads(subprocess.check_output(["hyprctl", name, "-j"], text=True, timeout=2))

    clients = sorted((c["address"], c["workspace"]["name"], c["at"], c["size"]) for c in query("clients"))
    return {"clients": clients, "active": query("activewindow").get("address"), "cursor": query("cursorpos")}


def check_point(call):
    from ai_mirror import control, host

    point_path = state_path.with_name("point.json")
    apps = []

    def show(title, label):
        app = subprocess.Popen(["fixture-form", "show-point", title, label])
        apps.append(app)
        # By process: host.windows withholds a private window's title.
        return wait_for(lambda: next((w for w in host.windows() if w["pid"] == app.pid), None),
                        f"mapped {title} window")

    def dispatch(expression):
        subprocess.run(["hyprctl", "dispatch", expression], check=True, timeout=5, stdout=subprocess.DEVNULL)

    def focus(address):
        dispatch(host.window_dispatch("focus", address))
        wait_for(lambda: active_window() == address, f"focus on {address}")

    def point():
        """Point once: the ring and label appear, and nothing else on the desktop changes."""
        before = desktop()
        assert mark_gone(box), "a mark was on screen before pointing"
        reply = call("point", name=POINT_BUTTON)
        assert reply["found"] is True and (reply["box"], reply["label"]) == (box, POINT_LABEL), (reply, box)
        try:
            mark = wait_for(lambda: mark_shown(box), "painted ring and label", timeout=2)
        except AssertionError as exc:
            raise AssertionError(f"{exc}: {point_mark(box)}, {control.now() - reply['until']:+.2f} s from until, "
                                 f"{reply}, published {point_path.read_text()}, {desktop()}") from exc
        after = desktop()
        assert after == before, (before, after)
        return reply, mark, after

    def dismissed(description, act):
        reply, mark, _ = point()
        started = control.now()
        act()
        wait_for(lambda: mark_gone(box), f"no ring after {description}", timeout=1)
        gone = control.now()
        assert gone - started < 1 and gone < reply["until"] - 1, (started, gone, reply)
        print(f"point: {description}: mark seen {mark}, gone {(gone - started) * 1000:.0f} ms later, "
              f"{reply['until'] - gone:.1f} s before its TTL", flush=True)

    state = owner("off")
    assert state, "pointing must be tested without a grant"
    try:
        beside = show("Fixture beside", "Other button")["address"]
        target = show("Fixture point", POINT_BUTTON)["address"]
        focus(target)
        rows = {w["address"]: w for w in host.windows()}
        assert rows[target]["workspace"] == rows[beside]["workspace"], rows
        home = rows[target]["workspace"]
        monitor = host.monitor()

        def painted():
            """The button's box from its own pixels, independently of AT-SPI."""
            (x, y), (w, h) = rows[target]["at"], rows[target]["size"]
            rgb = capture([x, y, w, h])
            magenta = [(i, j) for j in range(y, y + h) for i in range(x, x + w) if rgb(i, j) == b"\xff\x00\xff"]
            if not magenta:
                return None
            xs, ys = zip(*magenta)
            return [min(xs), min(ys), max(xs) - min(xs) + 1, max(ys) - min(ys) + 1]

        box = wait_for(painted, "painted button")
        assert box[2:] == [160, 40], box
        wait_for(lambda: call("a11y_find", name=POINT_BUTTON)["nodes"], "button on the accessibility bus")

        # Left alone, the mark lives its whole TTL. This also proves nothing else dismisses it early.
        reply, mark, unchanged = point()
        print(f"point: ring and label painted around {box} on {monitor['name']}: {mark}", flush=True)
        print(f"point: {len(unchanged['clients'])} clients, active window and cursor unchanged: {unchanged}", flush=True)
        seen = 0
        while True:
            started = control.now()
            gone = mark_gone(box)
            finished = control.now()
            if gone:
                break
            seen = started
            assert finished < reply["until"] + 0.5, (finished, reply, point_mark(box))
        assert seen > reply["until"] - 0.75, (seen, finished, reply)
        assert finished < reply["until"] + 0.5, (finished, reply)
        print(f"point: TTL: mark still painted {reply['until'] - seen:.2f} s before `until`, "
              f"gone {finished - reply['until']:+.2f} s from it", flush=True)

        dismissed("a focus change on the same workspace", lambda: focus(beside))
        assert {w["address"]: w["workspace"] for w in host.windows()}[beside] == home
        assert home in host.visible_workspaces()
        focus(target)

        dismissed("a workspace switch", lambda: dispatch('hl.dsp.focus({ workspace = "7" })'))
        assert "7" in host.visible_workspaces() and home not in host.visible_workspaces()
        dispatch(f'hl.dsp.focus({{ workspace = "{home}" }})')
        wait_for(lambda: home in host.visible_workspaces(), "the fixture workspace again")

        # A private window over the button: a miss, word for word the reply for an absent name.
        private = show("KeePassXC", "Vault entry")
        (px, py), (pw, ph) = private["at"], private["size"]
        assert px < box[0] + box[2] and box[0] < px + pw and py < box[1] + box[3] and box[1] < py + ph, (private, box)
        previous, before = point_path.read_bytes(), desktop()
        for name in (POINT_BUTTON, "Vault entry", "Zyxgy nowhere"):
            reply = call("point", name=name)
            assert reply == {"found": False}, (name, reply)
            assert point_path.read_bytes() == previous, f"{name} published a mark"
            time.sleep(0.4)  # longer than the overlay needs to paint a published point
            assert mark_gone(box), name
            print(f"point: private window over the button: {name!r} gives {json.dumps(reply)}, no mark", flush=True)
        assert desktop() == before, (before, desktop())

        # The same call succeeds once the private window is gone, so the window caused the miss.
        app = apps.pop()
        app.terminate()
        app.wait(timeout=5)
        wait_for(lambda: private["address"] not in {w["address"] for w in host.windows()}, "closed private window")
        focus(target)
        point()
        assert owner("off") == state, (state, state_path.read_text())
        assert not helper_states() and not (root / "point-input").exists(), "pointing sent input"
        print("point: found again without the private window; no grant, no input helper, no key or click received",
              flush=True)
    finally:
        for app in apps:
            app.terminate()
        for app in apps:
            app.wait(timeout=5)


# Issue #150: confirm toolkit events on the guest's private accessibility bus.
def show_atspi():
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import GLib, Gtk

    window = Gtk.Window(title="Fixture accessibility")
    window.set_default_size(470, 220)
    window.set_border_width(16)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    checkbox = Gtk.CheckButton(label="Fixture checkbox", can_focus=False)
    button = Gtk.Button(label="Fixture open dialog", can_focus=False)
    entry = Gtk.Entry(text="Ready")
    css = Gtk.CssProvider()
    css.load_from_data(b"entry { font-size: 32px; }")
    entry.get_style_context().add_provider(css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    def open_dialog(_button):
        popup = Gtk.Dialog(title="Fixture event dialog", transient_for=window, modal=True)
        popup.add_button("Close", Gtk.ResponseType.CLOSE)
        popup.connect("response", lambda widget, _response: widget.destroy())
        popup.show_all()

    button.connect("clicked", open_dialog)
    for widget in (checkbox, button, entry):
        box.pack_start(widget, False, False, 0)
    window.add(box)
    window.show_all()

    def change(_fd, _condition):
        line = sys.stdin.readline()
        if not line:
            Gtk.main_quit()
            return False
        token = line.strip()

        def apply():
            started = time.monotonic()
            entry.set_text(token)
            entry.get_accessible().set_name(token)
            print(started, flush=True)
            return False

        # Let the wait subscribe and take its first sample before changing the fixture.
        GLib.timeout_add(120, apply)
        return True

    GLib.io_add_watch(sys.stdin.fileno(), GLib.PRIORITY_DEFAULT, GLib.IO_IN | GLib.IO_HUP, change)
    Gtk.main()


def fixture_grant(tool):
    pending = tool("control", mode="agent")
    assert pending["owner"] == "pending", pending
    wait_for(lambda: not dialog_closed(), "AT-SPI approval dialog")
    grant = json.loads(subprocess.check_output(
        ["ai-mirror", "control", "confirm", pending["request"]["id"]], text=True, timeout=10))
    assert grant["owner"] == "agent" and grant["enabled_by"] == "human-confirmed", grant
    wait_for(dialog_closed, "dismissed AT-SPI approval dialog")
    return grant


def listener_pid(server):
    children = Path(f"/proc/{server}/task/{server}/children").read_text().split()
    for pid in children:
        try:
            args = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
        except FileNotFoundError:
            continue
        if args[1:3] == [b"-m", b"ai_mirror.atspi_events"]:
            return int(pid)
    return None


def check_atspi_revoke(tool, window, child):
    from ai_mirror.atspi_events import KINDS

    address = shlex.split(subprocess.check_output(
        ["busctl", "--user", "call", "org.a11y.Bus", "/org/a11y/bus", "org.a11y.Bus", "GetAddress"],
        text=True, timeout=3))[1]
    connections = subprocess.check_output(["busctl", f"--address={address}", "--no-pager", "--no-legend",
                                           "list"], text=True, timeout=3)
    # The child can have more than one connection; the subscriptions are on one of them.
    senders = [name for name, pid, *_ in map(str.split, connections.splitlines())
               if name.startswith(":") and pid == str(child)]
    assert senders, f"child {child} is not on the accessibility bus"
    with tempfile.TemporaryFile() as log:
        monitor = subprocess.Popen(["stdbuf", "-oL", "dbus-monitor", "--address", address,
                                    *(f"type='method_call',sender='{sender}',"
                                      f"interface='org.a11y.atspi.Registry',member='{member}'"
                                      for sender in senders
                                      for member in ("RegisterEvent", "DeregisterEvent"))],
                                   stdin=subprocess.DEVNULL, stdout=log)
        try:
            def observed():
                # pread leaves the monitor's shared file offset alone.
                return os.pread(log.fileno(), os.fstat(log.fileno()).st_size, 0)

            wait_for(lambda: b"member=NameLost" in observed(), "accessibility monitor ready")
            with ThreadPoolExecutor(max_workers=1) as worker:
                waiting = worker.submit(tool, "wait", error=None, timeout=6,
                                        text={"window": window, "query": "Never displayed"})
                wait_for(lambda: observed().count(b"member=RegisterEvent") == len(KINDS),
                         "child's active wait subscription", timeout=2)
                assert not waiting.done(), "the wait ended before external revocation"
                deadline = time.monotonic() + 2
                off = json.loads(subprocess.check_output(["ai-mirror", "control", "off"],
                                                         text=True, timeout=2))
                assert off["owner"] == "off", off
                while time.monotonic() < deadline:
                    if observed().count(b"member=DeregisterEvent") == len(KINDS):
                        break
                    time.sleep(0.01)
                else:
                    raise AssertionError(f"Child {child} did not deregister within two seconds: {observed()!r}")
                reply = waiting.result(timeout=7)
                # Revocation may clear the Hyprland event ring during the OCR capture.
                assert (reply.get("result") == "not_confirmed"
                        or reply.get("code") == "sensitive"
                        and "window events were lost during the capture" in reply["message"]), reply
        finally:
            monitor.terminate()
            monitor.wait(timeout=5)


def check_atspi():
    from ai_mirror import a11y, host

    a11y.ensure_enabled()
    fixture = subprocess.Popen(["fixture-form", "show-atspi"], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, text=True)
    try:
        def measure(tool, window):
            samples = {"element": [], "text": []}
            for i in range(20):
                for name, times in samples.items():
                    token = f"{'Green' if name == 'element' else 'Amber'} {i:02}"
                    fixture.stdin.write(token + "\n")
                    fixture.stdin.flush()
                    predicate = ({"name": token} if name == "element"
                                 else {"query": token, "window": window})
                    reply = tool("wait", **{name: predicate}, timeout=10)
                    finished = time.monotonic()
                    assert select.select([fixture.stdout], [], [], 2)[0], token
                    started = float(fixture.stdout.readline())
                    assert started <= finished, (token, started, finished)
                    print(f"latency sample {name} {token}: {reply['result']} "
                          f"{(finished - started) * 1000:.0f} ms, {reply.get('polls')} polls", flush=True)
                    # OCR in the guest misreads the odd token; a sample is latency, not the feature.
                    if reply["result"] == "confirmed":
                        times.append((finished - started) * 1000)
            assert all(len(times) >= 15 for times in samples.values()), {k: len(v) for k, v in samples.items()}
            return {name: round(median(times), 1) for name, times in samples.items()}

        def click(tool, grant, label, where):
            row, = tool("a11y_find", name=label)["nodes"]
            reply = tool("a11y_act", node=row["id"], action="click", generation=grant["generation"],
                         expect={"name": row["name"], "role": row["role"]}, timeout=1)
            assert reply.get("verified") is True and reply["observed"]["where"] == where, reply

        def find_window(title):
            return next((row for row in host.windows() if row["title"] == title), None)

        target = wait_for(lambda: find_window("Fixture accessibility"), "mapped AT-SPI fixture")
        window = target["address"]
        with connect(None, atspi="1") as tool:
            grant = fixture_grant(tool)
            server = grant["held_by"]["pid"]
            child = wait_for(lambda: listener_pid(server), "AT-SPI child of the ordinary server")
            tool("window", action="workspace", address=window, workspace="9", generation=grant["generation"])
            tool("window", action="focus", address=window, generation=grant["generation"])
            output = next(row["id"] for row in host.monitors() if row["name"] == "FIXTURE2")
            assert find_window("Fixture accessibility")["monitor"] == output
            click(tool, grant, "Fixture checkbox", "element")
            click(tool, grant, "Fixture open dialog", "new-window")
            popup = wait_for(lambda: find_window("Fixture event dialog"), "mapped AT-SPI dialog")
            tool("window", action="close", address=popup["address"], generation=grant["generation"])
            check_atspi_revoke(tool, window, child)
            renewed = fixture_grant(tool)
            assert renewed["held_by"] == grant["held_by"] and listener_pid(server) == child, renewed
            click(tool, renewed, "Fixture checkbox", "element")
            with_events = measure(tool, window)
        wait_for(lambda: not Path(f"/proc/{child}").exists(), f"AT-SPI child {child} exit after MCP EOF")
        with connect(None, atspi="0") as tool:
            grant = fixture_grant(tool)
            assert listener_pid(grant["held_by"]["pid"]) is None, grant
            polling = measure(tool, window)
        print(f"AT-SPI latency medians (ms, 20 trials): events={with_events}, polling={polling}", flush=True)
    finally:
        fixture.stdin.close()
        try:
            fixture.wait(timeout=5)
        except subprocess.TimeoutExpired:
            fixture.terminate()
            fixture.wait(timeout=5)
        finally:
            fixture.stdout.close()
            a11y.release_bus()


if sys.argv[1:] == ["show-atspi"]:
    show_atspi()
    sys.exit(0)
if sys.argv[1:] == ["show-preview"]:
    show_preview()
    sys.exit(0)
if sys.argv[1:2] == ["show-text"]:
    show_text(sys.argv[2])
    sys.exit(0)
if sys.argv[1:] == ["check-ask"]:
    from ai_mirror import a11y
    a11y.ensure_enabled()
    try:
        with connect("ordinary") as tool:
            check_ask(tool)
    finally:
        a11y.release_bus()
    (root / "ask-passed").touch()
    sys.exit(0)
if sys.argv[1:2] == ["show-point"]:
    show_point(*sys.argv[2:])
    sys.exit(0)
if sys.argv[1:] == ["check-point"]:
    from ai_mirror import a11y
    a11y.ensure_enabled()
    try:
        with connect("ordinary") as tool:
            check_point(tool)
    finally:
        a11y.release_bus()
    sys.exit(0)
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
check_atspi()
check_keymaps()
(root / "scenario-passed").touch()
