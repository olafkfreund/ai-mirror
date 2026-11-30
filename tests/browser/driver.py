import json
import time
from datetime import timedelta

runtime = "/run/ai-mirror-browser"
scope = (f"runuser -u fixture -- /run/current-system/sw/bin/env -i "
         f"PATH=/run/current-system/sw/bin HOME={runtime}/home XDG_RUNTIME_DIR={runtime} "
         f"XDG_CONFIG_HOME={runtime}/config XDG_DATA_HOME={runtime}/data XDG_CACHE_HOME={runtime}/cache "
         f"WAYLAND_DISPLAY=wayland-1 DBUS_SESSION_BUS_ADDRESS=unix:path={runtime}/no-session-bus "
         f"DBUS_SYSTEM_BUS_ADDRESS=unix:path={runtime}/no-system-bus QT_QPA_PLATFORM=wayland LIBGL_ALWAYS_SOFTWARE=1")
startup = timedelta(seconds=45)
query = timedelta(seconds=18)
fixture.start()
fixture.wait_for_unit("multi-user.target", timeout=startup)
fixture.succeed('test "$(ls /sys/class/net)" = lo')
fixture.succeed("systemctl start fixture-desktop", timeout=query)
fixture.wait_until_succeeds(f"test -S {runtime}/wayland-1", timeout=startup)
fixture.wait_until_succeeds(f"{scope} hyprctl instances -j | jq -e 'length == 1'", timeout=startup)
fixture.succeed(f"{scope} hyprctl -i 0 output create headless FIXTURE", timeout=query)
fixture.wait_until_succeeds(f"{scope} hyprctl -i 0 monitors -j | jq -e 'length == 1'", timeout=startup)
instances = json.loads(fixture.succeed(f"{scope} hyprctl instances -j", timeout=query))
assert len(instances) == 1 and instances[0]["wl_socket"] == "wayland-1"
scope += f" HYPRLAND_INSTANCE_SIGNATURE={instances[0]['instance']}"
fixture.succeed(f"{scope} sh -c 'mkdir -p {runtime}/config/ai-mirror; echo 1 > {runtime}/config/ai-mirror/browser-enabled'")
fixture.succeed(f"systemd-run --unit browser-scenario {scope} python3 /etc/browser-fixture/scenario.py serve")
fixture.wait_until_succeeds(f"test -S {runtime}/scenario.sock", timeout=startup)
fixture.succeed(f"systemd-run --unit browser-profile {scope} ai-mirror-browser launch")
fixture.succeed(f"systemd-run --unit browser-overlay {scope} quickshell --path /etc/browser-fixture/qml/shell.qml")

def call(command):
    return json.loads(fixture.succeed(f"{scope} python3 /etc/browser-fixture/scenario.py {command}", timeout=query))

def armed():
    return f"test -f {runtime}/ai-mirror/browser-armed.json"

def grant():
    requested = call("request")
    assert requested["payload"]["owner"] == "pending", requested
    confirm = (f"{scope} hyprctl layers -j | "
               "jq -e 'any(..|objects; .namespace? == \"omarchy-ai-mirror-confirm\")'")
    fixture.wait_until_succeeds(confirm, timeout=startup)
    time.sleep(1.2)
    fixture.send_key("a")
    fixture.wait_until_fails(confirm, timeout=startup)
    result = call("status")
    assert result["payload"]["owner"] == "agent", result

def ready_path(path):
    fixture.wait_until_succeeds(f"test -f {runtime}/{path}", timeout=startup)

try:
    fixture.wait_until_succeeds(f"{scope} hyprctl activewindow -j | jq -e '.class | test(\"chromium\"; \"i\")'",
                                timeout=startup)
    fixture.send_key("ctrl-l")
    fixture.send_chars("http://127.0.0.1:8765/")
    fixture.send_key("ret")
    ready_path("page-loaded")
    local_state = f"{runtime}/data/ai-mirror/chromium/Local State"
    fixture.wait_until_succeeds(
        f"{scope} jq -e '.profile.info_cache | keys == [\"Default\"]' '{local_state}'",
        timeout=startup,
    )

    # A stale ticket cannot authorize a shortcut sent by the actual input helper.
    fixture.succeed(f"{scope} ai-mirror-browser arm")
    grant()
    virtual = call("virtual-arm")
    assert not virtual["error"] and virtual["payload"]["acked"] > 0, virtual
    time.sleep(1)
    fixture.succeed(f"! {armed()}")
    assert call("read")["error"]
    assert not call("off")["error"]

    fixture.succeed(f"{scope} ai-mirror-browser arm")
    fixture.send_key("alt-shift-y")
    fixture.wait_until_succeeds(armed(), timeout=startup)
    grant()
    result = call("read")
    assert not result["error"], result
    assert result["payload"]["text"] == "Visible fixture text Ω", result

    fixture.succeed(f"{scope} ai-mirror observation paused")
    assert call("read")["payload"]["code"] == "observation_denied"
    fixture.succeed(f"{scope} ai-mirror observation resume")
    assert not call("read")["error"]

    fixture.send_key("n")
    fixture.wait_until_fails(armed(), timeout=startup)
    assert call("read")["error"]
    assert not call("off")["error"]

    fixture.succeed(f"{scope} ai-mirror-browser arm")
    fixture.send_key("alt-shift-y")
    fixture.wait_until_succeeds(armed(), timeout=startup)
    grant()
    fixture.send_key("ctrl-t")
    fixture.wait_until_fails(armed(), timeout=startup)
    assert call("read")["error"]
    assert not call("off")["error"]
    fixture.succeed(f"{scope} ai-mirror-browser arm")
    fixture.send_key("alt-shift-y")
    time.sleep(1)
    fixture.succeed(f"! {armed()}")  # Chromium's internal new-tab page is ineligible
    fixture.send_key("ctrl-shift-tab")
    fixture.succeed(f"{scope} ai-mirror-browser arm")
    fixture.send_key("alt-shift-y")
    fixture.wait_until_succeeds(armed(), timeout=startup)
    grant()
    fixture.send_key("m")
    assert call("read")["error"]
    print("Chromium bridge, real consent dialog, bounded visible text, virtual-arm refusal, pause, navigation, tab and modal verified.")
except BaseException:
    print(fixture.succeed("journalctl -u browser-scenario -u browser-profile -u browser-overlay --no-pager -n 80", timeout=query))
    raise
