"""One operation dispatcher shared by the CLI, the bar widget and MCP."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

from . import control, guard, host
from .control import MirrorError
from .input import encode, needs_window

MUTATING = {'input', 'window', 'launch', 'a11y_act'}
# Ungated reads. An agent doing any of these lights the watching mark in the bar.
OBSERVING = {'screenshot', 'windows', 'clipboard', 'a11y_tree', 'a11y_find', 'ocr', 'wait', 'index', 'events', 'shell_state'}


def _rdp_client(cls) -> bool:
    """FreeRDP maps ai-mirror's throwaway-keymap keycodes to the wrong scancodes (#92).

    Substring, not a list: FreeRDP 3 also ships as xfreerdp3 and sdl3-freerdp.
    Remmina embeds FreeRDP; its connection list is refused too, which costs a paste.
    """
    cls = str(cls or '').lower()
    return 'freerdp' in cls or cls == 'org.remmina.remmina'


def _window(args: dict, by: str = 'human') -> dict:
    """Read, act, confirm (#53): the dispatch returning says nothing happened."""
    from . import wait
    action, address, enabled = args.get('action'), args.get('address'), args.get('enabled')
    if enabled is not None and not isinstance(enabled, bool):
        raise ValueError('enabled must be true or false')
    timeout = wait._timeout(args.get('timeout'), default=1.5)
    dispatcher = host.window_dispatch(action, address, args.get('workspace'),
                                      args.get('w'), args.get('h'), args.get('mode'))

    def row_of(budget=10):
        return next((r for r in host.windows(budget) if r['address'] == address), None)

    before = row_of()
    if before is None:
        raise MirrorError('no_such_window', f'no window {address}: call windows for current addresses')
    if action in ('resize', 'center') and not before['floating']:
        raise MirrorError('invalid', 'resize/center applies to floating windows; this one is tiled. '
                                     'Float it first; do not retry as is.')
    size = [args.get('w'), args.get('h')]
    # Hyprland reports "03" as 3 and "special" as special:special.
    # ponytail: a workspace renamed by a rule still will not match; compare ids if that bites.
    want = args.get('workspace')
    if isinstance(want, str):
        want = str(int(want)) if want.isdigit() else 'special:special' if want == 'special' else want
    target = enabled if enabled is not None else not before['floating']
    holds = {  # already true: nothing to dispatch
        'focus': lambda: host.focused_address() == address,
        'workspace': lambda: before['workspace'] == want,
        'resize': lambda: before['size'] == size,
        'float': lambda: enabled is not None and before['floating'] == enabled,
    }
    done = {  # true once the action has landed
        'focus': lambda r: host.focused_address() == address,
        'close': lambda r: r is None,
        'float': lambda r: r is not None and r['floating'] == target,
        'workspace': lambda r: r is not None and r['workspace'] == want,
        'resize': lambda r: r is not None and r['size'] == size,
        'fullscreen': lambda r: r is not None and r['fullscreen'] != before['fullscreen'],
        'center': lambda r: r is not None,  # position not checked; a closed window is not_confirmed
    }
    ok = {'ok': True, 'action': action, 'address': address}
    if action in holds and holds[action]():
        return {**ok, 'changed': False, 'verified': True, 'before': before, 'after': before, 'waited_ms': 0}
    if by == 'agent':  # the queries above may have found a restarted Hyprland and revoked the grant
        control.require_agent(_generation(args))
    host.ctl('dispatch', dispatcher)

    after = None

    def check(budget):
        nonlocal after
        after = row_of(budget)
        return done[action](after)

    result = wait.poll(check, timeout)
    if result['result'] == 'unavailable':
        raise MirrorError('unavailable', result['reason'], details={'before': before})
    if result['result'] == 'not_confirmed':
        raise MirrorError('not_confirmed', f'did not reach the requested state within {timeout:g}s; '
                                           'it may still land -- call windows before retrying',
                          details={'before': before, 'after': after, 'waited_ms': result['waited_ms']})
    center = action == 'center'
    # Confirmed after a dispatch that 'holds' did not skip: the state changed by
    # definition. Comparing whole rows would hang it on focusHistoryID and titles.
    return {**ok, 'changed': after['at'] != before['at'] if center else True,
            'verified': None if center else True, 'before': before, 'after': after,
            'waited_ms': result['waited_ms']}


def _spawn(argv: list[str]) -> int:
    """The one process launch starts. Guarded: tests stub this, never Popen."""
    guard.check('api._spawn', 'api._spawn')
    return subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True).pid


def _launch(args: dict) -> dict:
    """Start a program and report the window it opened (#54).

    After the spawn this never raises: an error would invite a second launch.
    """
    from . import wait
    argv = args.get('argv')
    if not isinstance(argv, list) or not argv or not all(isinstance(a, str) and '\0' not in a for a in argv):
        raise ValueError('argv must be a non-empty array of strings')
    timeout = wait._timeout(args.get('timeout'), default=5.0)
    before = {r['address'] for r in host.windows()}  # raises before anything starts
    pid = _spawn(argv)
    new: list[dict] = []

    def check(budget):
        new[:] = [r for r in host.windows(budget) if r['address'] not in before]
        return bool(new)

    result = wait.poll(check, timeout)
    out = {'ok': True, 'pid': pid, 'waited_ms': result['waited_ms']}
    # .get: windows() keeps only the fields Hyprland sent, and nothing here may raise.
    seen = [{'address': r['address'], 'class': r.get('class'), 'title': r.get('title')} for r in new]
    if result['result'] == 'confirmed':
        if len(seen) == 1:
            out.update(seen[0])
            out['window'] = out.pop('address')
        else:
            out['candidates'] = seen
    elif result['result'] == 'not_confirmed':
        out['note'] = (f'no new window within {timeout:g}s; it may still appear -- '
                       'call windows, do not launch again')
    else:
        out['note'] = (f"started, but windows could not be read: {result['reason']}. "
                       'Call windows; do not launch again')
    return out


SESSION_VARS = ('HYPRLAND_INSTANCE_SIGNATURE', 'WAYLAND_DISPLAY', 'XDG_RUNTIME_DIR')


PROBE_ERRORS = (MirrorError, RuntimeError, ValueError, OSError, subprocess.SubprocessError)
WAYLAND_CAPABILITIES = ('pointer', 'keyboard', 'monitor_capture', 'window_capture')
COPY_CAPTURE = 'ext_image_copy_capture_manager_v1'
OUTPUT_SOURCE = 'ext_output_image_capture_source_manager_v1'
WINDOW_PROTOCOLS = {'ext_foreign_toplevel_list_v1', 'ext_foreign_toplevel_image_capture_source_manager_v1',
                    COPY_CAPTURE, 'wl_shm'}


def _capability(status, reason):
    return {'status': status, 'reason': reason}


def _a11y_capability():
    try:
        import gi
        gi.require_version('Atspi', '2.0')
    except (ImportError, ValueError):
        return _capability('unavailable', 'AT-SPI bindings or typelib are missing')
    # Ask the bus daemon directly so a diagnostic never activates org.a11y.Bus.
    try:
        result = subprocess.run(['busctl', '--user', 'call', 'org.freedesktop.DBus', '/org/freedesktop/DBus',
                                 'org.freedesktop.DBus', 'NameHasOwner', 's', 'org.a11y.Bus'],
                                capture_output=True, text=True, timeout=host.PROBE_TIMEOUT,
                                stdin=subprocess.DEVNULL)
    except PROBE_ERRORS as exc:
        return _capability('unavailable', f'Could not query the accessibility bus: {exc}')
    if result.returncode or result.stdout.strip() != 'b true':
        return _capability('unavailable', 'No running AT-SPI service found on the session bus')
    return _capability('available', 'AT-SPI bindings and the session bus service are present')


def _capture_capabilities(advertised, env, grim):
    if not grim:
        return _capability('unavailable', 'grim is missing'), _capability('unavailable', 'grim is missing')
    try:
        help_text = subprocess.run([grim, '-h'], capture_output=True, text=True,
                                   timeout=host.PROBE_TIMEOUT, stdin=subprocess.DEVNULL)
        text = help_text.stdout + help_text.stderr
        if help_text.returncode or not re.search(r'^\s+-g\s', text, re.MULTILINE):
            raise ValueError('grim help did not describe the required -g option')
    except PROBE_ERRORS as exc:
        reason = f'Could not inspect the selected grim: {exc}'
        return _capability('unavailable', reason), _capability('unavailable', reason)
    has_toplevel = bool(re.search(r'^\s+-T\s', text, re.MULTILINE))
    if not {'wl_output', 'wl_shm'} <= advertised.keys():
        monitor = _capability('unsupported', 'Missing Wayland output or shared-memory interface')
    elif has_toplevel and OUTPUT_SOURCE in advertised:
        # The pinned grim prefers the ext output source when both backends are present.
        monitor = (_capability('available', 'Selected grim is present and ext output capture is advertised')
                   if COPY_CAPTURE in advertised else
                   _capability('unsupported', 'ext output source requires the image-copy capture manager'))
    elif 'zwlr_screencopy_manager_v1' in advertised:
        monitor = _capability('available', 'grim is present and wlroots screencopy is advertised')
    elif {OUTPUT_SOURCE, COPY_CAPTURE} <= advertised.keys():
        monitor = _capability('unavailable', 'ext output capture is advertised but selected grim support is unknown')
    else:
        monitor = _capability('unsupported', 'No supported monitor capture protocol advertised')

    if not WINDOW_PROTOCOLS <= advertised.keys():
        window = _capability('unsupported', 'Foreign-toplevel list, source, copy or shared-memory interface missing')
    elif not has_toplevel:
        window = _capability('unsupported', 'Selected grim does not advertise -T for window capture')
    else:
        try:
            clients = host.windows(timeout=host.PROBE_TIMEOUT, env=env)
            # The capture path uses the same lower-case hexadecimal identifier.
            stable = any(re.fullmatch('[0-9a-f]+', str(row.get('stableId', ''))) for row in clients)
            window = (_capability('available', 'grim -T, toplevel capture and a mapped Hyprland stable ID were found')
                      if stable else _capability('unavailable', 'No mapped Hyprland window with a usable stable ID'))
        except PROBE_ERRORS as exc:
            window = _capability('unavailable', f'Could not inspect Hyprland window stable IDs: {exc}')
    return monitor, window


def _doctor_capabilities(session, missing, grim):
    herdr = shutil.which('herdr')
    caps = {'a11y': _a11y_capability(),
            'herdr': (_capability('available', 'Optional Herdr binary is present') if herdr
                      else _capability('unavailable', 'Optional Herdr binary is missing'))}
    try:
        if session is None:
            raise ValueError('Selected Hyprland instance is unreachable')
        env, socket = session
        advertised = host.advertised_protocols(env, socket)
    except PROBE_ERRORS as exc:
        caps.update({name: _capability('unavailable', str(exc)) for name in WAYLAND_CAPABILITIES})
        return caps

    for name, interface, minimum in (
        ('pointer', 'zwlr_virtual_pointer_manager_v1', 2),
        ('keyboard', 'zwp_virtual_keyboard_manager_v1', 1),
    ):
        actual = advertised.get(interface, 0)
        if not advertised.get('wl_seat'):
            caps[name] = _capability('unsupported', 'No Wayland seat advertised')
        elif actual < minimum:
            reason = f'{interface} v{minimum} required (advertised v{actual})' if actual else f'{interface} not advertised'
            caps[name] = _capability('unsupported', reason)
        elif 'ai-mirror-input' in missing:
            caps[name] = _capability('unavailable', 'ai-mirror-input is missing')
        else:
            caps[name] = _capability('available', f'Wayland advertises {interface} v{actual}')
    caps['monitor_capture'], caps['window_capture'] = _capture_capabilities(advertised, env, grim)
    return caps


def doctor() -> dict:
    """Check dependencies and session readiness without capture or input."""
    binaries = {name: shutil.which(name) for name in ('hyprctl', 'grim', 'wl-copy', 'wl-paste', 'busctl')}
    missing = [name for name, path in binaries.items() if not path]
    try:
        control.helper_binary()
    except MirrorError:
        missing.append('ai-mirror-input')
    report = {'missing': missing}
    before = os.environ.get(host.SIG)
    session = None
    try:
        session = host.diagnostic_session()
        report['compositor'] = 'reachable'
        after = session[0][host.SIG]
        if after != before:
            report['resolved'] = {'from': before, 'to': after}
    except PROBE_ERRORS as exc:
        unset = [name for name in SESSION_VARS if not os.environ.get(name)]
        report['compositor'] = str(exc)
        if unset:
            report['unset'] = unset
            report['hint'] = ('this shell has no desktop session; export ' + ', '.join(unset) +
                              ' from the running one (see demo/rz for a worked example)')
        if before and any(m in str(exc) for m in host.LOST):
            report['stale'] = before
            report['hint'] = ('Hyprland restarted after this process started; it now finds the '
                              'running instance itself. If this persists, restart the MCP server')
    report['capabilities'] = _doctor_capabilities(session, missing, binaries['grim'])
    return {'ok': not missing and report['compositor'] == 'reachable', **report}


def _generation(args) -> int:
    generation = args.get('generation')
    if type(generation) is not int:
        raise ValueError('generation is required -- from status, windows, a11y_find, a11y_tree or a screenshot frame')
    return generation


def run(op: str, args: dict | None = None, by: str = 'human') -> dict:
    args = args or {}
    if by == 'agent' and op in OBSERVING:
        control.watch()
    if op == 'doctor':
        return doctor()
    if op == 'status':
        state = control.read_state()
        # `audit` names the verb rather than embedding the trail. A reader
        # asking "what happened" tries status first, and a pointer is the
        # difference between discoverable and merely present; embedding a
        # slice would put the trail in every status call including the MCP
        # one, which is the CLI-only decision in through a side door.
        return {**state, 'monitors': host.monitors(), 'audit': 'ai-mirror audit'}
    if op == 'audit':
        # NOT in OBSERVING: that marks the bar as watched for by='agent'
        # calls, and there is no agent path here -- `audit` is deliberately
        # absent from mcp.SPECS. See plan/2026-09-27-44-audit-verb.md, and
        # the test that asserts the absence so it stays a decision.
        result = control.read_audit(int(args.get('n', 20)))
        since = control.boot_time()
        return {**result, **({'since': since} if since else {})}
    if op == 'control':
        mode = args.get('mode')
        if mode in ('confirm', 'deny'):
            # Only the human answers, and the agent reaches this dispatcher with by='agent'.
            if by == 'agent':
                raise MirrorError('not_owner', 'only the person at the keyboard confirms or denies a request')
            via, key, mods = args.get('via'), args.get('key'), args.get('mods')
            if via not in (None, 'dialog-key', 'dialog-click'):
                raise ValueError('via must be dialog-key or dialog-click')
            if (key is not None or mods is not None) and via != 'dialog-key':
                raise ValueError('key and mods go with via=dialog-key')
            if any(x is not None and (type(x) is not int or x < 0) for x in (key, mods)):
                raise ValueError('key and mods must be non-negative integers')
            given = bool(args.get('id'))
            if mode == 'confirm' and not given:
                raise MirrorError('invalid', 'confirm needs the request id (ai-mirror status shows it): '
                                             'a confirm must name what it approves')
            request = args.get('id') or control.read_state().get('request', {}).get('id')
            answer = control.confirm_request if mode == 'confirm' else control.deny_request
            return answer(request, via=via or 'cli', key=key, mods=mods, id_given=given)
        return control.set_owner(mode, by)
    if op == 'screenshot':
        dest = Path(args.get('out') or control.root() / 'shot.png').absolute()
        return control.screenshot(dest, args.get('output'), args.get('region'), args.get('max_size'),
                                  args.get('window'))
    if op == 'shell_state':
        from . import shell
        return shell.state()
    if op == 'windows':
        # Layer surfaces too: a menu or panel is not a window, and it is what
        # an agent types into once it has opened one (#26).
        gen = control.read_state().get('generation')  # before the walk: a change mid-walk makes it stale
        return {'windows': host.windows(), 'layers': host.layers(), 'generation': gen}
    if op == 'events':
        from . import events
        if not events.RUNNING:
            raise MirrorError('unavailable', 'events are kept only by the MCP server')
        if not events.CONNECTED:
            raise MirrorError('unavailable', 'the Hyprland event socket is not connected; observe with windows')
        state = control._load()
        if not events.held(state):
            raise MirrorError('not_owner', 'events are recorded only while you hold control; ask with control')
        since, limit = args.get('since', 0), args.get('limit', 100)
        if type(since) is not int or since < 0:
            raise ValueError('since must be an integer >= 0')
        if type(limit) is not int or not 1 <= limit <= 512:
            raise ValueError('limit must be an integer from 1 to 512')
        gen = state.get('generation')
        if events.RECORDER.generation != gen:
            # A new grant whose first event has not arrived: the ring may be the last grant's.
            return {'events': [], 'next': events.RECORDER.cursor(), 'dropped': False, 'generation': gen}
        return {**events.RECORDER.since(since, limit), 'generation': gen}
    if op == 'clipboard':
        if args.get('action') == 'read':
            result = subprocess.run(['wl-paste', '--no-newline'], capture_output=True, timeout=10)
            data = result.stdout[:65536].decode('utf-8', 'replace') if result.returncode == 0 else ''
            return {'text': data, 'truncated': len(result.stdout) > 65536}
        if args.get('action') == 'write':
            if by == 'agent':
                control.require_agent(_generation(args))
            text = args.get('text')
            if not isinstance(text, str) or len(text.encode()) > 1 << 20:
                raise ValueError('text must be a string up to 1 MiB')
            # wl-copy forks a daemon that serves the clipboard; it must not inherit our
            # stdout, which is the MCP JSON-RPC channel.
            # --type: without it wl-copy sniffs the content, and text like "d: x" is offered as
            # application/x-coff with no text target, so nothing can paste it (#92).
            subprocess.run(['wl-copy', '--type', 'text/plain;charset=utf-8'], input=text.encode(),
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=10)
            return {'ok': True}
        raise ValueError('action must be read or write')
    if op == 'a11y_tree':
        from . import a11y
        gen = control.read_state().get('generation')
        return {**a11y.tree(args.get('app'), args.get('depth', 12), args.get('max_nodes', 400)), 'generation': gen}
    if op == 'a11y_find':
        from . import a11y
        gen = control.read_state().get('generation')
        return {**a11y.find(args.get('name'), args.get('role'), args.get('app'), args.get('limit', 20)), 'generation': gen}
    if op == 'terminal_read':
        from . import herdr
        return herdr.read(args.get('window'), _generation(args), args.get('pane'), mcp=by == 'agent')
    if op == 'ocr':
        from . import ocr
        region, window = args.get('region'), args.get('window')
        if (region is None) == (window is None):
            raise ValueError('give exactly one of window or region')
        gen = control.read_state().get('generation')  # before the capture, as a11y_find does
        if window is not None:
            row = next((w for w in host.windows() if w['address'] == window), None)
            if not row:
                raise MirrorError('no_such_window', f'no window {window}; call windows')
            # A hidden window's rectangle shows whatever is on screen there instead (#92 review).
            if str(row.get('workspace')) not in host.visible_workspaces():
                raise MirrorError('invalid', f'window {window} is not on a visible workspace, so its '
                                             'text cannot be read; focus it first')
            region = [*row['at'], *row['size']]
        elif (not isinstance(region, list) or len(region) != 4 or any(type(v) is not int for v in region)
              or region[2] <= 0 or region[3] <= 0):
            raise ValueError('region must be [x, y, width, height] in layout pixels, width and height positive')
        return {**ocr.read(region, args.get('find'), args.get('limit', 50)), 'generation': gen}
    if op == 'wait':
        # Read-only, and outside the ownership gate for the same reason as
        # index: observing is not acting. A caller whose control was revoked
        # already fails on its next input with not_owner.
        from . import wait
        return wait.until(args)
    if op == 'index':
        # Read-only, and deliberately outside the ownership gate: orienting
        # before asking for control is the point of having it.
        from . import index
        return index.build(args)
    if op in MUTATING:
        # Agents always need a current grant; the human using the CLI does too, so
        # scripted input never lands while control is off.
        generation = _generation(args)
        control.require_agent(generation)
        if op == 'input':
            actions = args.get('actions')
            window = args.get('window')
            confirm = None
            if args.get('confirm') is not None:
                from . import wait
                confirm = wait.confirmation(args['confirm'])  # raises before anything is sent
            if needs_window(actions) and not window:
                # A model told only "no" retries; this one says what to do.
                raise MirrorError('invalid', 'typing must name the window it types into: '
                                             'call windows, pick the address of the window you '
                                             'mean -- or, for a menu, panel or launcher, of the '
                                             'surface under layers -- and pass it as window. Pointer actions do '
                                             'not need it.')
            if needs_window(actions) and any(isinstance(a, dict) and a.get('type') == 'type' for a in actions) and any(
                    w['address'] == window and _rdp_client(w.get('class')) for w in host.windows()):
                raise MirrorError('invalid', 'typing into an RDP window sends the wrong keys, so nothing was '
                                             'typed. Put the text on the clipboard (clipboard write) and paste '
                                             'it with key ["CTRL","V"]; use key for Enter, Tab and shortcuts.')
            lines, owners = encode(actions, with_owners=True)
            if confirm is None:
                return control.run_batch(lines, generation, window=window, owners=owners)
            _, timeout, before, finish = confirm
            try:
                # Capped apart from timeout: a slow read must not hold the keystroke back.
                b0 = before(1.0)
            except Exception as exc:  # noqa: BLE001 - still send; finish reports it
                b0 = exc
            out = control.run_batch(lines, generation, window=window, owners=owners)
            return {**out, 'confirm': finish(b0)}
        if op == 'window':
            return _window(args, by)
        if op == 'launch':
            return _launch(args)
        if op == 'a11y_act':
            from . import a11y
            return a11y.act(args.get('node'), args.get('action'), args.get('text'), args.get('expect'),
                         args.get('timeout'), args.get('value'))
    raise ValueError(f'Unknown operation: {op}')
