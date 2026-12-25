"""The user's Hyprland session: monitors, windows and validated dispatchers."""
import json
import os
import re
import socket
import subprocess
import time
from pathlib import Path

from . import guard, privacy

ADDRESS_RE = re.compile(r'0x[0-9a-f]{1,16}')
WORKSPACE_RE = re.compile(r'[0-9]{1,3}|special(:[A-Za-z0-9_-]{1,32})?')


SIG = 'HYPRLAND_INSTANCE_SIGNATURE'
LOST = ("Couldn't connect", 'HYPRLAND_INSTANCE_SIGNATURE not set')
on_switch = None  # (old, new) callback; control sets it, host cannot import control
PROBE_TIMEOUT = 2
IPC_LIMIT = 256 * 1024
BINDS_LIMIT = 16 * 1024 * 1024   # 5000 shortcuts are 768 kB on p620, three times IPC_LIMIT (#182)
_BIND = re.compile(r'bind\n\tflags: (.*)\n\tmodmask: (\d+)\n\tsubmap: (.*)\n\tkey: (.*)\n\tkeycode: (\d+)\n'
                   r'\tcatchall: (true|false)\n\tdescription: (.*)\n\tdispatcher: (.*)\n\targ: .*')
# 0.56 prints no flags line and starts the block with bind and a letter for some flags; none is for ignore_mods.
_BIND_056 = re.compile(_BIND.pattern.replace(r'bind\n\tflags: (.*)', '(bind[a-z]*)', 1))
# The socket gave no answer: ask hyprctl, which can report a lost instance for resolve().
IPC_UNAVAILABLE = (FileNotFoundError, ConnectionError, BlockingIOError)


def _live_instances(timeout, env=None):
    result = subprocess.run(['hyprctl', 'instances', '-j'], capture_output=True, text=True, timeout=timeout, env=env)
    try:
        live = {i['instance']: i for i in json.loads(result.stdout)} if not result.returncode else {}
    except (ValueError, TypeError, KeyError):
        live = {}
    if not live:
        raise RuntimeError('Hyprland: Hyprland is not running for this user (hyprctl instances is empty)')
    return live


def _select_instance(live, old, timeout):
    if old in live:
        return old
    try:
        shown = subprocess.run(['systemctl', '--user', 'show-environment'],
                               capture_output=True, text=True, timeout=timeout).stdout
    except (OSError, subprocess.SubprocessError):
        shown = ''
    systemd = next((l.split('=', 1)[1] for l in shown.splitlines() if l.startswith(SIG + '=')), None)
    if systemd in live:
        return systemd
    if len(live) == 1:
        return next(iter(live))
    raise RuntimeError(f'Hyprland: {len(live)} Hyprland instances are running ({", ".join(live)}); '
                       f'set {SIG} to the one to drive')


def resolve(timeout=5, *, strict=False) -> tuple[str | None, str] | None:
    """Resolve Hyprland, requiring a unique reachable display for unattended control."""
    old = os.environ.get(SIG)
    if strict:
        runtime = Path(os.environ.get('XDG_RUNTIME_DIR') or f'/run/user/{os.geteuid()}').resolve()
        env = {**os.environ, 'XDG_RUNTIME_DIR': str(runtime)}
        live = _live_instances(timeout, env=env)
        if len(live) != 1:
            raise RuntimeError('Hyprland: unattended control needs exactly one live instance')
        new = next(iter(live))
        if not re.fullmatch(r'[A-Za-z0-9_-]+', new):
            raise RuntimeError('Hyprland: invalid instance signature')
        reported = live[new].get('wl_socket')
        if not isinstance(reported, str) or not reported:
            raise RuntimeError('Hyprland: instance did not report a Wayland socket')
        path = (runtime / reported).resolve()
        if not path.is_relative_to(runtime) or not path.is_socket():
            raise RuntimeError('Hyprland: Wayland socket is unavailable inside the selected runtime')
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(timeout)
            client.connect(str(path))
        ctl('activewindow', '-j', timeout=timeout, env={**env, SIG: new})
        os.environ['XDG_RUNTIME_DIR'] = str(runtime)
        os.environ['WAYLAND_DISPLAY'] = str(path.relative_to(runtime))
    else:
        live = _live_instances(timeout)
        new = _select_instance(live, old, timeout)
        if new != old and (sock := live[new].get('wl_socket')):
            os.environ['WAYLAND_DISPLAY'] = sock
    if new == old:
        return None
    os.environ[SIG] = new
    if on_switch:
        on_switch(old, new)
    return old, new


def _ipc(signature, request, timeout, limit=IPC_LIMIT) -> str:
    """One request on Hyprland's socket. Each query returns a fresh reply."""
    if not re.fullmatch(r'[A-Za-z0-9_-]+', signature or ''):
        raise FileNotFoundError('no valid Hyprland instance signature')
    runtime = os.environ.get('XDG_RUNTIME_DIR') or f'/run/user/{os.getuid()}'
    deadline = time.monotonic() + timeout
    data = bytearray()
    with socket.socket(socket.AF_UNIX) as connection:
        def wait():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f'Hyprland query {request} timed out')
            connection.settimeout(remaining)
        wait()
        connection.connect(f'{runtime}/hypr/{signature}/.socket.sock')
        connection.sendall(request.encode())
        while len(data) <= limit:
            wait()
            chunk = connection.recv(min(8192, limit + 1 - len(data)))
            if not chunk:
                if not data:
                    raise ConnectionResetError('Hyprland closed the connection without a reply')
                return data.decode()
            data.extend(chunk)
    raise ValueError('Hyprland reply is too large')


def binds(signature, timeout=PROBE_TIMEOUT) -> list[dict]:
    """Every shortcut of the named Hyprland instance, or an exception; never a part of the list (#182).

    The plain-text reply, because the JSON one leaves out `ignore_mods`. No hyprctl and no retry
    on another instance: the caller's answer is for the instance its grant names.
    `flags` is None from Hyprland 0.56, which does not say them all.
    """
    *blocks, rest = _ipc(signature, 'binds', timeout, BINDS_LIMIT).split('\n\n')
    found = [_BIND.fullmatch(block) for block in blocks]
    old = not any(found)
    if old:     # never a mix: a block without its flags is a damaged one
        found = [_BIND_056.fullmatch(block) for block in blocks]
    if rest or not all(found):
        raise ValueError('Hyprland sent a list of shortcuts that cannot be read')
    return [{'flags': None if old else flags.split(', '), 'modmask': int(modmask), 'submap': submap,
             'key': f'code:{code}' if code != '0' else key, 'catchall': catchall == 'true',
             'description': description, 'dispatcher': dispatcher}
            for flags, modmask, submap, key, code, catchall, description, dispatcher
            in (match.groups() for match in found)]


def ctl(*args, timeout=10, env=None, before_retry=None):
    # Callers with their own deadline pass what is left of it: a caller waiting
    # 0.1s for something must not be held for ten by one slow query.
    if args and args[0] == 'dispatch':
        # Queries are left alone on purpose: reading where the windows are
        # disturbs nothing, and guarding it would mock every harmless call.
        guard.check('host.ctl dispatch', 'host.ctl')
    elif len(args) == 2 and args[1] == '-j':
        # No process per query: run_batch asks several before every input line (#146).
        try:
            return _ipc((os.environ if env is None else env).get(SIG), f'j/{args[0]}', timeout)
        except TimeoutError:
            raise subprocess.TimeoutExpired(['hyprctl', *args], timeout) from None
        except (*IPC_UNAVAILABLE, ValueError):
            pass
    run = lambda: subprocess.run(['hyprctl', *args], capture_output=True, text=True, timeout=timeout, env=env)
    result = run()
    # A connect failure means a dispatch never ran, so the retry cannot repeat it.
    if env is None and result.returncode and any(m in result.stderr + result.stdout for m in LOST):
        switched = resolve(min(timeout, 5))
        if switched and args[0] == 'dispatch':
            # The grant that allowed this dispatch was for the old instance.
            raise RuntimeError('Hyprland restarted; the dispatch was not sent. Ask for control again')
        if before_retry is not None:
            before_retry()
        result = run()
    if result.returncode or (args[0] == 'dispatch' and result.stdout.strip() != 'ok'):
        raise RuntimeError('Hyprland: ' + (result.stderr or result.stdout).strip())
    return result.stdout


def diagnostic_session():
    """Read the selected instance with a child environment and no revocation hook."""
    env = os.environ.copy()
    live = _live_instances(PROBE_TIMEOUT)
    env[SIG] = _select_instance(live, env.get(SIG), PROBE_TIMEOUT)
    active = json.loads(ctl('activewindow', '-j', timeout=PROBE_TIMEOUT, env=env))
    if not isinstance(active, dict):
        raise ValueError('Hyprland activewindow response is not an object')
    return env, live[env[SIG]].get('wl_socket')


def _socket_path(name, runtime):
    path = Path(name)
    if not path.is_absolute():
        if not runtime:
            raise ValueError('XDG_RUNTIME_DIR is missing for the Wayland socket')
        path = Path(runtime) / path
    return path.resolve()


def check_display(timeout=PROBE_TIMEOUT) -> None:
    """Refuse a Wayland client on a display other than the selected instance's (#146).

    Called right before each child that connects to Wayland: windows and consent
    come from the selected Hyprland, so pixels and input must reach the same one.
    """
    from .control import MirrorError  # control imports host
    if 'WAYLAND_SOCKET' in os.environ:
        raise MirrorError('wrong_display', 'an inherited WAYLAND_SOCKET prevents verifying the Wayland display')
    display = os.environ.get('WAYLAND_DISPLAY') or 'wayland-0'
    selected = _live_instances(timeout).get(os.environ.get(SIG), {}).get('wl_socket')
    runtime = os.environ.get('XDG_RUNTIME_DIR')
    if not selected or _socket_path(display, runtime) != _socket_path(selected, runtime):
        raise MirrorError('wrong_display', f"WAYLAND_DISPLAY {display} is not the selected instance's "
                                           f"socket {selected or '(none reported)'}")


def advertised_protocols(env, selected_socket):
    """Read Wayland globals on the same socket as the selected Hyprland instance."""
    if not isinstance(selected_socket, str) or not selected_socket:
        raise ValueError('Selected Hyprland instance did not report a Wayland socket')
    if 'WAYLAND_SOCKET' in env:
        raise ValueError('Inherited WAYLAND_SOCKET prevents verifying the Wayland display')
    runtime = env.get('XDG_RUNTIME_DIR')
    display = env.get('WAYLAND_DISPLAY') or 'wayland-0'
    actual = _socket_path(display, runtime)
    if actual != _socket_path(selected_socket, runtime):
        raise ValueError('WAYLAND_DISPLAY does not match the selected Hyprland instance')
    if not actual.is_socket():
        raise ValueError('Selected Hyprland Wayland socket is unavailable')
    probe = subprocess.run(['wayland-info'], capture_output=True, text=True, timeout=PROBE_TIMEOUT,
                           stdin=subprocess.DEVNULL, env=env)
    if probe.returncode:
        raise RuntimeError('wayland-info could not read the selected display')
    advertised = {}
    for name, version in re.findall(r"^interface: '([a-z0-9_]+)', +version: +([0-9]+), +name: +[0-9]+$",
                                    probe.stdout, re.MULTILINE):
        advertised[name] = max(advertised.get(name, 0), int(version))
    if not advertised:
        raise ValueError('wayland-info returned no recognizable registry entries')
    return advertised


def monitors(timeout=10) -> list[dict]:
    """Logical monitor rects in global layout coordinates."""
    return _monitor_rects(json.loads(ctl('monitors', '-j', timeout=timeout)))


def _monitor_rects(monitors):
    rows = []
    for m in monitors:
        width, height = m['width'], m['height']
        if m.get('transform', 0) % 2:
            width, height = height, width
        rows.append({'name': m['name'], 'x': m['x'], 'y': m['y'],
                     'w': round(width / m['scale']), 'h': round(height / m['scale']),
                     'scale': m['scale'], 'transform': m.get('transform', 0),
                     'focused': bool(m.get('focused')), 'id': m.get('id')})
    return rows


def _pointer_monitors(signature):
    return _monitor_rects(json.loads(_ipc(signature, 'j/monitors', 1)))


def pointer_layout():
    """The fields that affect pointer mapping, independent of monitor focus."""
    signature = os.environ.get(SIG)
    rows = None
    try:
        rows = _pointer_monitors(signature)
    except IPC_UNAVAILABLE:
        pass  # ctl can resolve a replacement instance.
    if rows is None:
        rows = monitors()
        signature = os.environ.get(SIG)
    outputs = [{k: m[k] for k in ('name', 'id', 'x', 'y', 'w', 'h', 'scale', 'transform')} for m in rows]
    if not outputs:
        raise RuntimeError('Hyprland has no active outputs')
    return signature, sorted(outputs, key=lambda m: m['name'])


def visible_workspaces(timeout=10) -> set[str]:
    """Workspace names currently on a screen, including special ones.

    monitors() deliberately returns only geometry, and changing that would
    change a contract other callers rely on, so this asks separately.
    """
    names = set()
    for m in json.loads(ctl('monitors', '-j', timeout=timeout)):
        for key in ('activeWorkspace', 'specialWorkspace'):
            name = (m.get(key) or {}).get('name')
            if name:
                names.add(str(name))
            elif key == 'activeWorkspace':
                # Without it, a private window on that monitor would count as hidden.
                raise ValueError('Hyprland reported a monitor without a workspace name')
    return names


def layout_box(rows=None) -> tuple[int, int, int, int]:
    rows = rows if rows is not None else monitors()
    x0, y0 = min(m['x'] for m in rows), min(m['y'] for m in rows)
    x1, y1 = max(m['x'] + m['w'] for m in rows), max(m['y'] + m['h'] for m in rows)
    return x0, y0, x1 - x0, y1 - y0


def monitor(name=None) -> dict:
    rows = monitors()
    for m in rows:
        if (m['name'] == name) if name else m['focused']:
            return m
    if name:
        raise ValueError(f"unknown output {name!r}; use one of {[m['name'] for m in rows]} or 'all'")
    return rows[0]


def focused_address(timeout=10) -> str | None:
    """The focused window's address, or None when nothing holds focus.

    A failed query is NOT None. `ctl` raises, and that is left to propagate:
    "no window is focused" and "we could not find out" are different facts, and
    collapsing them is how a guard built on this would start failing open. The
    caller refuses on either, but it does not say the same thing about them.
    """
    window = json.loads(ctl('activewindow', '-j', timeout=timeout))
    address = window.get('address')
    return address if isinstance(address, str) and ADDRESS_RE.fullmatch(address) else None


def cursor_position() -> tuple[int, int]:
    row = json.loads(ctl('cursorpos', '-j'))
    x, y = row['x'], row['y']
    if type(x) is not int or type(y) is not int:
        raise ValueError('Hyprland returned an invalid cursor position')
    return x, y


def windows(timeout=10, *, env=None, unmapped=False) -> list[dict]:
    return rows(json.loads(ctl('clients', '-j', timeout=timeout, env=env)), unmapped)


def rows(clients, unmapped=False) -> list[dict]:
    """The window rows of one `clients -j` reply, with the privacy verdict taken. Pure.

    `unmapped` is for the code that decides what may be compared (#182), never for a reply: it keeps the windows
    not on screen yet, the full strings, and `by_title`, whether the title alone makes the window private.
    """
    keys = ('address', 'class', 'title', 'at', 'size', 'monitor', 'floating', 'pinned', 'fullscreen', 'focusHistoryID', 'pid', 'stableId', 'xwayland')
    cut = None if unmapped else 240
    rows = []
    if not isinstance(clients, list) or any(not isinstance(row, dict) for row in clients):
        raise ValueError('Hyprland clients response is not a list of windows')
    for w in clients:
        if not unmapped and not w.get('mapped', True):
            continue
        row = {k: (w[k][:cut] if isinstance(w[k], str) else w[k]) for k in keys if k in w}
        row['workspace'] = (w.get('workspace') or {}).get('name')
        # On the full strings: a private-browsing marker sits at the end of a long title.
        known = isinstance(w.get('class'), str) and isinstance(w.get('title'), str)
        row['private'] = privacy.kind(w['class'], w['title']) if known else privacy.UNKNOWN
        if unmapped:
            row['mapped'] = bool(w.get('mapped', True))
            row['by_title'] = known and bool(privacy.kind('', w['title']))
        if row['private']:
            row['title'] = f'<withheld: {row["private"]}>'
        rows.append(row)
    return rows


def window_at(x, y, windows, layers):
    """Resolve a global point conservatively from Hyprland's reported stacking."""
    def contains(rect):
        left, top, width, height = rect
        return left <= x < left + width and top <= y < top + height

    def valid(rect):
        return (len(rect) == 4 and all(type(v) is int for v in rect)
                and rect[2] > 0 and rect[3] > 0)

    monitor = next((m for m in monitors() if contains([m['x'], m['y'], m['w'], m['h']])), None)
    if monitor is None:
        return None, 'no_window'
    for layer in layers:
        if (layer['monitor'] != monitor['name'] or layer['level'] < 2
                or layer['namespace'] == 'omarchy-ai-mirror-frame'):
            continue
        rect = layer.get('rect') or []
        if not valid(rect) or contains(rect):
            return None, 'covered'

    visible = visible_workspaces()
    floating, full, tiled = [], [], []
    for win in windows:
        same_monitor = win.get('monitor') == monitor['id']
        if win.get('pinned') and not same_monitor:
            continue
        if not win.get('pinned') and win.get('workspace') not in visible:
            continue
        rect = [*(win.get('at') or []), *(win.get('size') or [])]
        if not valid(rect):
            if same_monitor:
                return None, 'ambiguous'
            continue
        if not contains(rect):
            continue
        if win.get('fullscreen') and same_monitor:
            full.append(win['address'])
        else:
            group = floating if win.get('floating') or win.get('pinned') else tiled
            group.append(win['address'])
    candidates = full + floating or tiled
    if len(candidates) == 1:
        return candidates[0], 'window'
    return None, 'ambiguous' if candidates else 'no_window'


def layers() -> list[dict]:
    """Every mapped layer surface: the bar, the wallpaper, and the menus,
    panels and launchers that take the keyboard (#26).

    `hyprctl layers -j` is {monitor: {levels: {"0".."3": [layer, ...]}}}, with
    levels background, bottom, top, overlay. It says nothing about which layer
    holds the keyboard -- measured on Hyprland 0.56 -- so the level is kept:
    it is what the input guard reasons from. A failed query raises, as in
    focused_address: "no layers" and "could not ask" are different facts.
    """
    rows = []
    for monitor, data in json.loads(ctl('layers', '-j')).items():
        for level, entries in ((data or {}).get('levels') or {}).items():
            for layer in entries or []:
                address = layer.get('address')
                if not (isinstance(address, str) and ADDRESS_RE.fullmatch(address)):
                    continue
                rows.append({'address': address,
                             'namespace': str(layer.get('namespace', ''))[:240],
                             'monitor': monitor, 'level': int(level),
                             'pid': layer.get('pid'),
                             'rect': [layer.get(k) for k in ('x', 'y', 'w', 'h')]})
    return rows


LAYER_KEYBOARD_LUA = (
    'local o={} for _,l in ipairs(hl.get_layers()) do '
    'if l.mapped then '
    'o[#o+1]=tostring(l.address).."|"..tostring(l.namespace).."|"..tostring(l.layer).."|"..tostring(l.keyboard_interactivity) '
    'end end return table.concat(o,"\\n")'
)


def layer_keyboard() -> list[dict] | None:
    """Query Hyprland for mapped layer keyboard interactivity (0=none, 1=exclusive, 2=on_demand)."""
    sig = os.environ.get(SIG)
    if not sig:
        return None
    try:
        result = subprocess.run(
            ['hyprctl', '--instance', sig, 'repl', LAYER_KEYBOARD_LUA],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=1.0,
        )
    except (OSError, subprocess.SubprocessError, UnicodeDecodeError):
        return None
    if result.returncode:
        return None
    out = result.stdout.strip()
    if not out:
        return []
    rows = []
    for line in out.splitlines():
        parts = line.split('|')
        if len(parts) != 4:
            return None
        address, namespace, raw_level, raw_interactivity = parts
        if raw_interactivity == 'nil':
            return None
        try:
            level = int(raw_level)
            interactivity = int(raw_interactivity)
        except ValueError:
            return None
        if not 0 <= interactivity <= 2:
            return None
        rows.append({
            'address': address,
            'namespace': namespace,
            'level': level,
            'interactivity': interactivity,
        })
    return rows


def _int(value, name, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f'{name} must be an integer {low}..{high}')
    return value


def window_dispatch(action: str, address: str, workspace=None, w=None, h=None, mode=None, enabled=None) -> str:
    """Build one Lua dispatcher from validated tokens only; nothing free-form reaches Lua."""
    if not isinstance(address, str) or not ADDRESS_RE.fullmatch(address):
        raise ValueError('address must look like 0x55d1c2a3 (from windows)')
    target = f'window = "address:{address}"'
    if action == 'focus':
        return f'hl.dsp.focus({{ {target} }})'
    if action == 'close':
        return f'hl.dsp.window.close({{ {target} }})'
    if action == 'float':
        verb = 'set' if enabled is True else 'unset' if enabled is False else 'toggle'
        return f'hl.dsp.window.float({{ {target}, action = "{verb}" }})'
    if action == 'center':
        return f'hl.dsp.window.center({{ {target} }})'
    if action == 'fullscreen':
        if mode not in (None, 'fullscreen', 'maximized'):
            raise ValueError('mode must be fullscreen or maximized')
        return f'hl.dsp.window.fullscreen({{ {target}, mode = "{mode or "fullscreen"}" }})'
    if action == 'workspace':
        if not isinstance(workspace, str) or not WORKSPACE_RE.fullmatch(workspace):
            raise ValueError('workspace must be a number or special[:name]')
        return f'hl.dsp.window.move({{ {target}, workspace = "{workspace}", follow = false }})'
    if action == 'resize':
        # ponytail: exact size only; relative/position moves added when an agent needs them
        return (f'hl.dsp.window.resize({{ {target}, x = {_int(w, "w", 1, 16384)}, '
                f'y = {_int(h, "h", 1, 16384)}, relative = false }})')
    raise ValueError('action must be focus, close, float, center, fullscreen, workspace or resize')
