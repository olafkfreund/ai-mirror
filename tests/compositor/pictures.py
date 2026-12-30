"""Take the README pictures inside the throwaway guest (#187). Never on a real desktop.

The driver answers the guest's own dialogs with the virtual keyboard once a `picture-*` marker exists.
"""
import json
import os
import select
import subprocess
import sys
import threading
import time
from pathlib import Path

root = Path(os.environ.get("XDG_RUNTIME_DIR", ""))
if root != Path("/run/ai-mirror-fixture") or not Path("/run/fixture-pictures").exists():
    sys.exit("pictures.py runs only in the compositor-check guest")
out = root / "pictures"


def show_form():
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import GLib, Gtk

    window = Gtk.Window(title="Account settings")
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin=24)
    window.add(box)

    # On a real desktop ai-mirror switches GTK's cursor through the desktop settings, which this guest lacks.
    def cursor():
        theme = "ai-mirror-agent" if (root / "agent-cursor").exists() else "Adwaita"
        Gtk.Settings.get_default().set_property("gtk-cursor-theme-name", theme)
        return True
    GLib.timeout_add(100, cursor)

    for name, value in (("Name", "Robin Example"), ("Email", "robin@example.org"), ("Password", "correct horse")):
        row = Gtk.Box(spacing=12)
        label = Gtk.Label(label=name, xalign=0, width_chars=10)
        entry = Gtk.Entry(text=value, visibility=name != "Password", hexpand=True)
        entry.get_accessible().set_name(name)
        label.set_mnemonic_widget(entry)
        row.pack_start(label, False, False, 0)
        row.pack_start(entry, True, True, 0)
        box.pack_start(row, False, False, 0)
    box.pack_start(Gtk.CheckButton(label="Send me a weekly summary", active=True), False, False, 0)
    buttons = Gtk.Box(spacing=12)
    for name in ("Save changes", "Export", "Delete account"):
        buttons.pack_start(Gtk.Button(label=name), False, False, 0)
    box.pack_start(buttons, False, False, 0)
    about = Gtk.TextView(left_margin=10, top_margin=10, wrap_mode=Gtk.WrapMode.WORD)
    about.get_accessible().set_name("About you")
    about.get_buffer().set_text("About you\n\nI bake bread at the weekend and I am learning to play the "
                                "accordion.\nMy neighbours have asked me to finish learning soon.")
    box.pack_start(about, True, True, 0)
    window.show_all()
    Gtk.main()


def wait_for(check, what, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        found = check()
        if found:
            return found
        time.sleep(0.05)
    raise AssertionError(f"Timed out waiting for {what}")


def enlarge(source, name):
    """The top left of what the agent got, twice the size so that a person can read it."""
    import gi
    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf
    part = GdkPixbuf.Pixbuf.new_from_file(source).new_subpixbuf(0, 0, 560, 230)
    part.scale_simple(1120, 460, GdkPixbuf.InterpType.NEAREST).savev(str(out / f"new-{name}.png"), "png", [], [])


class Server:
    def __init__(self):
        self.process = subprocess.Popen(["ai-mirror", "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        text=True, bufsize=1)
        self.id = 0
        self.rpc("initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                                "clientInfo": {"name": "pictures", "version": "1"}})
        self.process.stdin.write('{"jsonrpc":"2.0","method":"notifications/initialized","params":{}}\n')

    def rpc(self, method, params):
        self.id += 1
        self.process.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.id, "method": method,
                                             "params": params}) + "\n")
        assert select.select([self.process.stdout], [], [], 40)[0], f"no answer to {method}"
        return json.loads(self.process.stdout.readline())["result"]

    def call(self, tool, fails=False, **arguments):
        result = self.rpc("tools/call", {"name": tool, "arguments": arguments})
        reply = json.loads(result["content"][0]["text"])
        assert fails or not result["isError"], reply
        return reply


def layer(namespace):
    return namespace in subprocess.check_output(["hyprctl", "layers", "-j"], text=True, timeout=5)


def owner_view(name, *options):
    """What the person sees: the whole screen, taken without ai-mirror."""
    time.sleep(0.6)  # the last frame of a fade
    subprocess.run(["grim", *options, "-o", "FIXTURE", str(out / f"new-{name}.png")], check=True, timeout=10)


def answer(name):
    """Tell the driver that a dialog is on screen and wait until its key closed it."""
    (root / f"picture-{name}").touch()
    wait_for(lambda: not layer("omarchy-ai-mirror-confirm"), f"the closed {name} dialog")


def take():
    out.mkdir()
    server = Server()
    call = server.call
    form_app = subprocess.Popen(["fixture-pictures", "form"])

    def window(title):
        return next((w["address"] for w in call("windows")["windows"] if w["title"] == title), None)

    form = wait_for(lambda: window("Account settings"), "the form")

    # Hyprland warns about how the test starts it. That is about the guest, not about ai-mirror.
    subprocess.run(["hyprctl", "dismissnotify"], check=True, timeout=5, stdout=subprocess.DEVNULL)
    time.sleep(1)
    call("control", mode="agent")
    wait_for(lambda: layer("omarchy-ai-mirror-confirm"), "the consent dialog")
    owner_view("ask")
    answer("ask")
    generation = wait_for(lambda: (s := call("status"))["owner"] == "agent" and s["generation"], "the grant")

    time.sleep(1)
    save = wait_for(lambda: call("a11y_find", name="Save changes")["nodes"], "the Save button")[0]
    x, y, w, h = save["bounds"]
    call("input", generation=generation, actions=[{"type": "move", "x": x + w // 2, "y": y + h // 2}])
    (root / "agent-cursor").touch()
    time.sleep(0.5)
    call("input", generation=generation, actions=[{"type": "move", "x": x + w // 2 + 4, "y": y + h // 2}])
    owner_view("control", "-c")

    shot = call("screenshot", window=form, image=False)
    assert shot["password_fields"] == "hidden", shot
    enlarge(shot["path"], "password")
    shot = call("screenshot", window=form, marks=True, image=False)
    assert len(shot["marks"]) >= 6, shot
    enlarge(shot["path"], "marks")

    delete = call("a11y_find", name="Delete account")["nodes"][0]
    reply = {}
    asked = threading.Thread(target=lambda: reply.update(call(
        "a11y_act", fails=True, node=delete["id"], action="click", generation=generation)))
    asked.start()
    wait_for(lambda: layer("omarchy-ai-mirror-confirm"), "the question")
    owner_view("risky")
    answer("risky")
    asked.join(20)
    assert reply.get("code") == "declined", reply

    call("control", mode="handoff", reason="type the code from your phone", limit=60)
    wait_for(lambda: layer("omarchy-ai-mirror-handoff"), "the handoff card")
    # ai-mirror has put the person's cursor back; Hyprland draws it at the next movement, here beside the window.
    time.sleep(2)
    moved = subprocess.check_output(["hyprctl", "dispatch", "hl.dsp.cursor.move({ x = 8, y = 420 })"], text=True, timeout=5)
    assert moved.strip() == "ok", moved
    owner_view("handoff")
    subprocess.run(["ai-mirror", "control", "off"], check=True, timeout=5, stdout=subprocess.DEVNULL)
    form_app.terminate()
    (root / "pictures-done").touch()


if __name__ == "__main__":
    show_form() if sys.argv[1:] else take()
