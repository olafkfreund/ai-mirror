import json
import os
import shlex
import time
from contextlib import suppress
from datetime import timedelta

boot = timedelta(seconds=120)
startup = timedelta(seconds=30)
query = timedelta(seconds=8)
runtime = "/run/ai-mirror-fixture"
qml = "/etc/ai-mirror-fixture/qml"
layout_override = os.environ.get("AI_MIRROR_FIXTURE_LAYOUT")
shell_entry = os.environ.get("AI_MIRROR_FIXTURE_SHELL")
isolation_only = os.environ.get("AI_MIRROR_ISOLATION_ONLY") == "1"
pictures = os.environ.get("AI_MIRROR_PICTURES") == "1"
session_deadline = time.monotonic()
guest_env = (f"runuser -u fixture -- /run/current-system/sw/bin/env PATH=/run/current-system/sw/bin "
             f"HOME={runtime}/home XDG_RUNTIME_DIR={runtime} "
             f"XDG_CONFIG_HOME={runtime}/config XDG_DATA_HOME={runtime}/data "
             f"XDG_CACHE_HOME={runtime}/cache WAYLAND_DISPLAY=wayland-1 "
             f"DBUS_SESSION_BUS_ADDRESS=unix:path={runtime}/bus "
             "QT_QPA_PLATFORM=wayland LIBGL_ALWAYS_SOFTWARE=1")

hyprctl = f"{guest_env} hyprctl -i 0"


def ready(command: str, explanation: str) -> None:
    while time.monotonic() < session_deadline:
        code, _ = fixture.execute(command, timeout=query)
        if code == 0:
            return
        time.sleep(0.025)
    raise AssertionError(f"Timed out waiting for {explanation}")


def layer(namespace: str) -> str:
    return f"{hyprctl} layers -j | jq -e 'any(..|objects; .namespace? == {json.dumps(namespace)})'"


def target_logged(message: str) -> str:
    return f"journalctl -u fixture-target -o cat --no-pager | grep -Fq {shlex.quote(message)}"


def start_qml(name: str, source: str) -> None:
    fixture.succeed(
        f"systemd-run --unit fixture-{name} {guest_env} quickshell --path {shlex.quote(source)}",
        timeout=query,
    )


def run_ask() -> None:
    """#144: answer the grant and the three asks in the real dialog, with the real keyboard."""
    global session_deadline
    session_deadline = time.monotonic() + 80
    confirm = layer("omarchy-ai-mirror-confirm")
    journal = "journalctl -u fixture-ask -o cat --no-pager"
    fixture.succeed(f"systemd-run --unit fixture-ask {guest_env} fixture-form check-ask", timeout=query)

    def reached(command: str, explanation: str) -> None:
        while time.monotonic() < session_deadline:
            if fixture.execute(command, timeout=query)[0] == 0:
                return
            if fixture.execute("systemctl is-failed --quiet fixture-ask", timeout=query)[0] == 0:
                raise AssertionError(f"The ask scenario failed before {explanation}:\n"
                                     + fixture.succeed(f"{journal} -n 25", timeout=query))
            time.sleep(0.025)
        raise AssertionError(f"Timed out waiting for {explanation}")

    for marker, key in (("grant", "a"), ("yes", "a"), ("no", "esc"), ("other", "a")):
        reached(f"test -f {runtime}/ask-{marker}-request && {confirm}", f"the {marker} dialog")
        # The real confirmation dialog refuses every key for the first second.
        time.sleep(1.3)
        fixture.send_key(key)
    reached(f"test -f {runtime}/ask-passed", "the three ask cases")
    print(fixture.succeed(journal, timeout=query))
    print("Ask before a risky batch: yes delivers, no sends nothing, a changed front window is wrong_target.")


def take_pictures() -> None:
    """#187: the README pictures, with the guest's own dialogs answered by the virtual keyboard."""
    fixture.succeed(f"systemd-run --unit fixture-pictures {guest_env} fixture-pictures", timeout=query)
    failed = "systemctl is-failed --quiet fixture-pictures"
    for marker, key in (("picture-ask", "a"), ("picture-risky", "esc"), ("pictures-done", "")):
        fixture.wait_until_succeeds(f"test -f {runtime}/{marker} || {failed}", timeout=timedelta(seconds=250))
        if fixture.execute(failed, timeout=query)[0] == 0:
            raise AssertionError(fixture.succeed("journalctl -u fixture-pictures -o cat --no-pager -n 40", timeout=query))
        if key:
            time.sleep(1.3)  # the dialog refuses every key for the first second
            fixture.send_key(key)
    fixture.copy_from_machine(f"{runtime}/pictures")


def run_scenario(pixel_check: str) -> None:
    global session_deadline
    session_deadline = time.monotonic() + 240  # the AT-SPI latency pairs add about 80 s of waits
    confirm = layer("omarchy-ai-mirror-confirm")
    takes_keyboard = ("journalctl -u fixture-target -o cat --no-pager "
                      "| grep -F 'fixture focus ' | tail -1 | grep -Fq 'fixture focus false'")
    fixture.succeed(
        f"systemd-run --unit fixture-scenario {guest_env} fixture-form",
        timeout=query,
    )
    ready(f"test -f {runtime}/socket2-ready", "fixture socket2 listener")
    ready(f"test -f {runtime}/deny-request && {confirm} && {takes_keyboard}",
          "deny dialog with keyboard focus")
    fixture.send_key("esc")
    ready(f"test -f {runtime}/allow-request && {confirm} && {takes_keyboard}",
          "allow dialog with keyboard focus")
    # The real confirmation dialog refuses every key for the first second.
    time.sleep(1.1)
    fixture.send_key("a")
    ready(f"test -f {runtime}/ready-for-batch", "unattended control and text delivery")
    ready(target_logged("fixture text fixture-text"), "text in the fixture")
    ready(target_logged("fixture focus true"), "fixture focus")
    red = "$1 >= 200 && $1 > 2 * $2 && $1 > 2 * $3"
    ready(pixel_check + f" | awk 'NF == 3 && ({red}) {{ seen=1 }} END {{ exit !seen }}'",
          "painted red control frame")
    fixture.succeed(f"touch {runtime}/start-batch", timeout=query)
    ready(target_logged("fixture F8 down"), "held key on the fixture")
    fixture.send_key("meta_l-shift-esc")
    ready(target_logged("fixture F8 up"), "released key on the fixture")
    ready(pixel_check + f" | awk 'NF == 3 && !({red}) {{ seen=1 }} END {{ exit !seen }}'",
          "clear control frame")
    fixture.succeed(f"touch {runtime}/stop-observed", timeout=query)
    ready(f"test -f {runtime}/scenario-passed", "stop, reconnect refusal and explicit re-arming")
    print("Ordinary SSH consent, unattended SSH control, held-key release and re-arming verified.")


fixture.start()
fixture.wait_for_unit("multi-user.target", timeout=boot)
try:
    fixture.wait_until_succeeds("test -c /dev/dri/card0", timeout=startup)
    fixture.succeed("dmesg | grep -F '[drm] Initialized virtio_gpu'")
    fixture.succeed("test \"$(ls /sys/class/net)\" = lo", timeout=query)
    if layout_override:
        fixture.copy_from_host(layout_override, "/run/fixture-layout.lua")
    if pictures:
        fixture.succeed("touch /run/fixture-pictures", timeout=query)
    fixture.succeed("systemctl start fixture-desktop", timeout=query)
    fixture.wait_until_succeeds(f"test -S {runtime}/wayland-1 && test -S {runtime}/bus", timeout=startup)
    fixture.succeed(f"test \"$(stat -c '%a:%u' {runtime})\" = \"700:$(id -u fixture)\"", timeout=query)
    fixture.wait_until_succeeds(f"{hyprctl} version -j | jq -e 'type == \"object\"'", timeout=startup)
    # Under emulation the IPC reply can time out while the output is still mapping.
    # Read back the named monitor instead of asking the compositor to create it twice.
    fixture.execute(f"{hyprctl} output create headless FIXTURE", timeout=query)
    fixture.wait_until_succeeds(
        f"{hyprctl} monitors -j | jq -e 'any(.[]; .name == \"FIXTURE\")'",
        timeout=startup,
    )
    if not isolation_only:
        fixture.execute(f"{hyprctl} output create headless FIXTURE2", timeout=query)
        fixture.wait_until_succeeds(
            f"{hyprctl} monitors -j | jq -e 'any(.[]; .name == \"FIXTURE2\")'",
            timeout=startup,
        )
    fixture.succeed(f"{guest_env} grim {runtime}/frame.png; test -s {runtime}/frame.png", timeout=query)
    fixture.succeed("grep -F 'Renderer: llvmpipe' /run/ai-mirror-fixture/hypr/*/hyprland.log", timeout=query)
    monitors = json.loads(fixture.succeed(f"{hyprctl} monitors -j", timeout=query))
    print(monitors)
    monitor = next(monitor for monitor in monitors if monitor["name"] == "FIXTURE")
    coordinate = f"{monitor['x'] + 1},{monitor['y'] + int(monitor['height'] / monitor['scale']) - 2} 1x1"
    pixel_check = (f"{guest_env} grim -t ppm -g {shlex.quote(coordinate)} - "
                   "| tail -c 3 | od -An -tu1 | xargs")
    instances = json.loads(fixture.succeed(f"{guest_env} hyprctl instances -j", timeout=query))
    assert len(instances) == 1 and instances[0]["wl_socket"] == "wayland-1", instances
    guest_env += f" HYPRLAND_INSTANCE_SIGNATURE={instances[0]['instance']}"
    fixture.succeed(f"{guest_env} ai-mirror control off", timeout=query)
    entry = f"plugin/{shell_entry}" if shell_entry else "shell.qml"
    scenario = f"{guest_env} python3 /etc/ai-mirror-fixture/scenario.py"
    frame_layer = layer("omarchy-ai-mirror-frame")
    if not isolation_only:
        fixture.wait_for_unit("sshd.service", timeout=startup)
        print(fixture.succeed(f"{guest_env} fixture-form check-form", timeout=startup))
        stale_shell = f"{qml}/stale/{entry}"
        start_qml("stale-shell", stale_shell)
        fixture.wait_until_succeeds(frame_layer, timeout=startup)
        fixture.succeed(f"systemd-run --unit fixture-stale-scenario {scenario} stale", timeout=query)
        fixture.wait_until_succeeds(f"test -f {runtime}/stale-request && " + layer("omarchy-ai-mirror-confirm"),
                                    timeout=startup)
        time.sleep(1.1)
        fixture.send_key("a")
        fixture.wait_until_succeeds(f"test -f {runtime}/stale-passed", timeout=startup)
        print(fixture.succeed("journalctl -u fixture-stale-scenario -o cat --no-pager", timeout=query))
        fixture.succeed(f"{guest_env} qs kill --path {shlex.quote(stale_shell)}", timeout=query)
        fixture.wait_until_succeeds("! systemctl is-active --quiet fixture-stale-shell", timeout=query)
    start_qml("shell", f"{qml}/{entry}")
    fixture.wait_until_succeeds(frame_layer, timeout=startup)
    if not isolation_only:
        print(fixture.succeed(f"{scenario} matching", timeout=startup))
        run_ask()
        print(fixture.succeed(f"{guest_env} fixture-form check-point 2>&1", timeout=timedelta(seconds=60)))
    if pictures:
        take_pictures()
    start_qml("target", f"{qml}/target.qml")
    fixture.wait_until_succeeds(
        f"{hyprctl} clients -j | jq -e 'any(.[]; .title == \"ai-mirror fixture\")'",
        timeout=startup,
    )
    print("Isolated virtual DRM output, Wayland frame and packaged overlay verified.")
    if not isolation_only:
        start_qml("toast", f"{qml}/toast.qml")
        run_scenario(pixel_check)
        for marker in ("one-grant task verified", "live preview verified"):
            print(fixture.succeed(
                f"journalctl -u fixture-scenario -o cat --no-pager | grep -F {shlex.quote(marker)}",
                timeout=query,
            ))
    fixture.succeed("systemctl stop fixture-shell fixture-target", timeout=query)
    fixture.wait_until_succeeds(
        f"{hyprctl} layers -j | jq -e 'all(..|objects; .namespace? != \"omarchy-ai-mirror-frame\")'",
        timeout=query,
    )
    fixture.succeed("systemctl stop fixture-desktop", timeout=query)
    fixture.succeed(f"test ! -e {runtime}", timeout=query)
except Exception:
    with suppress(Exception):
        print(fixture.succeed(f"tail -60 {runtime}/hypr/*/hyprland.log || true", timeout=query))
        for unit in ("seatd", "sshd", "fixture-desktop", "fixture-stale-shell", "fixture-stale-scenario",
                     "fixture-ask", "fixture-shell", "fixture-target", "fixture-toast", "fixture-scenario"):
            print(fixture.succeed(f"journalctl -u {unit} --no-pager -n 30", timeout=query))
        frame = f"{runtime}/failure.png"
        code, _ = fixture.execute(f"{guest_env} grim {frame}", timeout=query)
        if code == 0:
            fixture.copy_from_machine(frame)
    raise
