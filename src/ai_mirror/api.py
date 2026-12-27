"""One operation dispatcher shared by the CLI, the bar widget and MCP."""
from __future__ import annotations

import configparser
import os
import re
import selectors
import shutil
import subprocess
import threading
import time
from pathlib import Path

from . import control, guard, host
from .control import MirrorError
from .input import encode, needs_window

MUTATING = {'input', 'window', 'launch', 'a11y_act', 'speak'}
# Ungated reads. An agent doing any of these lights the watching mark in the bar.
OBSERVING = {'screenshot', 'windows', 'clipboard', 'a11y_tree', 'a11y_find', 'ocr', 'wait', 'watch', 'index', 'events',
             'shell_state', 'point'}
POINT_TTL = 4.0  # seconds a point stays on screen
UNATTENDED_POLICY = 'ai-mirror/unattended-enabled'


def _rdp_client(cls) -> bool:
    """FreeRDP maps ai-mirror's throwaway-keymap keycodes to the wrong scancodes (#92).

    Substring, not a list: FreeRDP 3 also ships as xfreerdp3 and sdl3-freerdp.
    Remmina embeds FreeRDP; its connection list is refused too, which costs a paste.
    """
    cls = str(cls or '').lower()
    return 'freerdp' in cls or cls == 'org.remmina.remmina'


def _readback_allowed(can_observe) -> bool:
    return can_observe is None or can_observe()


def status_summary(state: dict, mode: str) -> dict:
    summary = {'owner': state.get('owner', 'off'), 'generation': state.get('generation', 0),
               'observation_mode': mode}
    if summary['owner'] == 'pending' and isinstance(state.get('request'), dict):
        request = state['request']
        summary['request'] = {key: request[key] for key in ('id', 'by', 'since', 'expires') if key in request}
    return summary


def _window(args: dict, *, cancel=None, can_observe=None) -> dict:
    """Read, act, confirm (#53): the dispatch returning says nothing happened."""
    from . import wait
    action, address, enabled = args.get('action'), args.get('address'), args.get('enabled')
    if enabled is not None and not isinstance(enabled, bool):
        raise ValueError('enabled must be true or false')
    timeout = wait._timeout(args.get('timeout'), default=1.5)
    dispatcher = host.window_dispatch(action, address, args.get('workspace'),
                                      args.get('w'), args.get('h'), args.get('mode'), enabled)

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
    generation = _generation(args)

    def recheck():
        if cancel:
            cancel.check()
        control.require_agent(generation, refresh=True)

    recheck()
    host.ctl('dispatch', dispatcher, before_retry=recheck)
    if not _readback_allowed(can_observe):
        return {**ok, 'delivered': True}

    after = None

    def check(budget):
        nonlocal after
        if not _readback_allowed(can_observe):
            return True
        after = row_of(budget)
        return done[action](after)

    result = wait.poll(check, timeout, cancel=cancel)
    if not _readback_allowed(can_observe):
        return {**ok, 'delivered': True}
    if result['result'] == 'unavailable':
        raise MirrorError('unavailable', result['reason'], details={'before': before, 'delivered': True})
    if result['result'] == 'cancelled':
        raise MirrorError('cancelled', 'Confirmation cancelled after dispatch; observe before retrying',
                          details={'before': before, 'after': after})
    if result['result'] == 'not_confirmed':
        raise MirrorError('not_confirmed', f'did not reach the requested state within {timeout:g}s; '
                                           'it may still land -- call windows before retrying',
                          details={'before': before, 'after': after, 'waited_ms': result['waited_ms'], 'delivered': True})
    center = action == 'center'
    # Confirmed after a dispatch that 'holds' did not skip: the state changed by
    # definition. Comparing whole rows would hang it on focusHistoryID and titles.
    return {**ok, 'changed': after['at'] != before['at'] if center else True,
            'verified': None if center else True, 'before': before, 'after': after,
            'waited_ms': result['waited_ms']}


def _desktop_file(desktop_id: str) -> Path:
    if (not isinstance(desktop_id, str) or '..' in desktop_id
            or not re.fullmatch(r'[A-Za-z0-9._-]{1,247}\.desktop', desktop_id)):
        raise ValueError('desktop_id must be an installed ASCII desktop-entry ID ending in .desktop')
    home = os.environ.get('XDG_DATA_HOME') or str(Path.home() / '.local/share')
    data_dirs = os.environ.get('XDG_DATA_DIRS') or '/usr/local/share:/usr/share'
    for base in [Path(home), *map(Path, data_dirs.split(':'))]:
        if not base.is_absolute():
            continue
        root = base / 'applications'
        for directory, children, files in os.walk(root):
            directory = Path(directory)
            prefix = ''.join(part + '-' for part in directory.relative_to(root).parts)
            children[:] = sorted(name for name in children if desktop_id.startswith(prefix + name + '-'))
            if desktop_id[len(prefix):] in files:
                path = directory / desktop_id[len(prefix):]
                _check_desktop_entry(path)
                return path
    raise MirrorError('unavailable', 'desktop_id does not identify an installed application')


def _check_desktop_entry(path: Path) -> None:
    parser = configparser.ConfigParser(interpolation=None, delimiters=('=',),
                                       comment_prefixes=('#',), default_section='')
    parser.optionxform = str
    invalid = 'desktop entry is malformed or is not an application'
    try:
        if not path.is_file():
            raise ValueError(invalid)
        with path.open(encoding='utf-8') as source:
            parser.read_file(source)
        entry = parser['Desktop Entry']
        flags = [entry.get(key, 'false') for key in ('Hidden', 'NoDisplay', 'DBusActivatable')]
        if any(flag not in ('true', 'false') for flag in flags):
            raise ValueError(invalid)
        hidden, no_display, dbus = flags
        if hidden == 'true' or no_display == 'true':
            raise MirrorError('unavailable', 'desktop entry is hidden from the application launcher')
        if (entry.get('Type') != 'Application' or not entry.get('Name')
                or (dbus != 'true' and not entry.get('Exec'))
                or any('\n' in value or '\0' in value for value in entry.values())):
            raise ValueError(invalid)
        # A semicolon escaped in the file is part of a value, not a separator.
        escapes = {'s': ' ', 't': '\t', 'n': '\n', 'r': '\r', ';': ';', '\\': '\\'}

        def unescape(value):
            return re.sub(r'\\(.)|\\$', lambda m: escapes[m[1]], value)

        def desktop_names(key):
            value = entry.get(key, '')
            if not re.fullmatch(r'(?:\\[sntr;\\]|[^\\])*', value):
                raise ValueError(invalid)
            return {unescape(part) for part in re.findall(r'(?:\\.|[^;\\])+', value)}

        only, excluded = desktop_names('OnlyShowIn'), desktop_names('NotShowIn')
        if only & excluded:
            raise ValueError(invalid)
        visible = 'OnlyShowIn' not in entry
        for desktop in os.environ.get('XDG_CURRENT_DESKTOP', '').split(':'):
            if desktop in only or desktop in excluded:
                visible = desktop in only
                break
        if not visible:
            raise MirrorError('unavailable', 'desktop entry is hidden on the current desktop')
        if 'TryExec' in entry and not shutil.which(unescape(entry['TryExec'])):
            raise MirrorError('unavailable', 'desktop entry TryExec is unavailable')
    except (OSError, configparser.Error, KeyError, ValueError) as exc:
        raise MirrorError('invalid', invalid) from exc


def _spawn(argv: list[str], generation: int) -> subprocess.Popen:
    """The one process launch seam. Tests stub this, never its real Popen."""
    control.require_agent(generation, refresh=True)
    guard.check('api._spawn', 'api._spawn')
    try:
        return subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True)
    except OSError as exc:
        raise MirrorError('unavailable', f'could not start launcher: {exc}') from exc


def _launch(args: dict, by: str, generation: int, *, cancel=None, can_observe=None) -> dict:
    """Activate an installed app for MCP or start a CLI process and verify its window."""
    from . import wait

    timeout = wait._timeout(args.get('timeout'), default=5.0)
    started = time.monotonic()

    def remaining():
        return max(0, timeout - (time.monotonic() - started))

    if by == 'agent':
        if 'argv' in args:
            raise ValueError('MCP launch now uses desktop_id instead of argv')
        desktop_id = args.get('desktop_id')
        path = _desktop_file(desktop_id)
        if cancel:
            cancel.check()
        observe = _readback_allowed(can_observe)
        before = {r['address'] for r in host.windows(remaining() if timeout else 0.1)} if observe else None
        if cancel:
            cancel.check()
        launcher = _spawn([os.environ.get('AI_MIRROR_GIO', 'gio'), 'launch', str(path)], generation)
        try:
            while True:
                budget = remaining()
                if cancel and cancel.is_set():
                    raise subprocess.TimeoutExpired('gio', 0)
                try:
                    code = launcher.wait(timeout=min(0.1, budget) if cancel else budget)
                    break
                except subprocess.TimeoutExpired:
                    if not cancel or remaining() <= 0:
                        raise
        except subprocess.TimeoutExpired:
            threading.Thread(target=launcher.wait, daemon=True).start()
            code = None
        except (OSError, subprocess.SubprocessError):
            code = None
        # A failed acknowledgement from a D-Bus app can follow activation.
        out = {'ok': True, 'verified': False, 'desktop_id': desktop_id,
               'activation': 'sent' if code == 0 else 'uncertain',
               'note': 'Window ownership is unverified. Call windows; do not launch again.'}
        if not observe or not _readback_allowed(can_observe):
            return out
        new = []

        def check(budget):
            if not _readback_allowed(can_observe):
                return True
            rows = host.windows(max(min(budget, remaining()), 0.1) if timeout else budget)
            new[:] = [r for r in rows if r['address'] not in before]
            return bool(new)

        result = wait.poll(check, remaining(), cancel=cancel)
        if not _readback_allowed(can_observe):
            return out
        seen = [{'address': r['address'], 'class': r.get('class'), 'title': r.get('title')} for r in new]
        out['waited_ms'] = result['waited_ms']
        out['candidates'] = seen
        return out

    argv = args.get('argv')
    if not isinstance(argv, list) or not argv or not all(isinstance(a, str) and '\0' not in a for a in argv):
        raise ValueError('argv must be a non-empty array of strings')
    before = {r['address'] for r in host.windows(remaining() if timeout else 0.1)}
    if cancel:
        cancel.check()
    process = _spawn(argv, generation)
    pid = process.pid
    identity = None
    new = []

    def check(budget):
        nonlocal identity
        observed = control.proc_start(pid)
        if identity is None:
            identity = observed
        if not identity or observed != identity:
            return True
        rows = host.windows(min(budget, remaining()) if timeout else budget)
        if control.proc_start(pid) != identity:
            return True
        new[:] = [r for r in rows if r['address'] not in before
                  and r.get('pid') == pid and r.get('xwayland') is False]
        return bool(new)

    result = wait.poll(check, remaining(), cancel=cancel)
    out = {'ok': True, 'pid': pid, 'waited_ms': result['waited_ms'], 'verified': False}
    seen = [{'address': r['address'], 'class': r.get('class'), 'title': r.get('title')} for r in new]
    if len(seen) == 1:
        return {**out, 'verified': True, 'window': seen[0]['address'],
                'class': seen[0]['class'], 'title': seen[0]['title']}
    if seen:
        out['candidates'] = seen
    reason = ('Multiple windows belong to the process' if seen else 'No attributable window observed')
    if result['result'] == 'unavailable':
        reason = f"Windows could not be read: {result['reason']}"
    out['note'] = f'{reason}. Call windows; do not launch again.'
    return out


def _empty_clipboard(stderr: str) -> bool:
    lower = stderr.strip().lower()
    return 'no selection' in lower or 'nothing is copied' in lower


CLIPBOARD_LIMIT = 65536
CLIPBOARD_SECONDS = 10


def _clipboard_types() -> list[str]:
    """What the clipboard offers now; refuses one a password manager marked."""
    try:
        probe = subprocess.run(['wl-paste', '--list-types'], stdin=subprocess.DEVNULL,
                               capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError) as exc:
        raise MirrorError('unavailable', f'wl-paste failed: {exc}') from exc
    if probe.returncode != 0:
        if _empty_clipboard(probe.stderr):
            return []
        raise MirrorError('unavailable', f'wl-paste failed: {probe.stderr.strip()[:200]}')
    types = [line.strip() for line in probe.stdout.splitlines() if line.strip()]
    if 'x-kde-passwordManagerHint' in types:
        raise MirrorError('sensitive', 'clipboard is marked sensitive by a password manager')
    return types


def _drain(proc, deadline: float) -> tuple[bytes, bytes]:
    """stdout up to one byte over the limit, and the start of stderr; both, so neither pipe can fill."""
    out, err = bytearray(), bytearray()
    with selectors.DefaultSelector() as selector:
        selector.register(proc.stdout, selectors.EVENT_READ, out)
        selector.register(proc.stderr, selectors.EVENT_READ, err)
        while selector.get_map() and len(out) <= CLIPBOARD_LIMIT:
            remaining = deadline - time.monotonic()
            ready = selector.select(remaining) if remaining > 0 else []
            if not ready:
                raise MirrorError('unavailable', 'the clipboard owner did not deliver its contents in time')
            for key, _ in ready:
                chunk = os.read(key.fd, CLIPBOARD_LIMIT + 1 - len(out) if key.data is out else 4096)
                if not chunk:
                    selector.unregister(key.fileobj)
                elif key.data is out or len(err) < 4096:
                    key.data.extend(chunk)
    return bytes(out), bytes(err)


def _clipboard_read() -> dict:
    types = _clipboard_types()
    text_types = [t for t in types if t.startswith('text/')]
    if not text_types:
        return {'text': '', 'type': 'none'}
    mime = ('text/plain;charset=utf-8' if 'text/plain;charset=utf-8' in text_types
            else 'text/plain' if 'text/plain' in text_types else text_types[0])
    deadline = time.monotonic() + CLIPBOARD_SECONDS
    try:
        proc = subprocess.Popen(['wl-paste', '--no-newline', '--type', mime],
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError as exc:
        raise MirrorError('unavailable', f'wl-paste failed: {exc}') from exc
    try:
        raw, stderr = _drain(proc, deadline)
        truncated = len(raw) > CLIPBOARD_LIMIT  # then the child is killed below
        if not truncated:
            code = proc.wait(timeout=max(0, deadline - time.monotonic()))
            if code != 0:
                err = stderr.decode('utf-8', 'replace')
                if _empty_clipboard(err):
                    return {'text': '', 'type': 'none'}
                raise MirrorError('unavailable', f'wl-paste failed: {err.strip()[:200]}')
    except subprocess.SubprocessError as exc:
        raise MirrorError('unavailable', f'wl-paste failed: {exc}') from exc
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                stream.close()
    # The types and the text come from separate wl-paste processes, so another copy can land
    # between them. Residual: two copies, the second offering the first one's types again,
    # both inside this read.
    if _clipboard_types() != types:
        raise MirrorError('unavailable', 'the clipboard changed during the read; try again')
    return {'text': raw[:CLIPBOARD_LIMIT].decode('utf-8', 'replace'), 'truncated': truncated, 'type': mime}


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


def _doctor_confirmation_helper(display: str | None) -> dict:
    from . import shell

    try:
        reported = shell.confirmation_executable(display)
        dialog = Path(reported)
        if not dialog.is_absolute() or not reported.isprintable() or '\ufffd' in reported:
            raise ValueError('Quickshell did not report a valid absolute executable path for the confirmation helper')
        diagnostic = Path(__file__).resolve().parents[2] / 'bin' / 'ai-mirror'
        paths = {}
        for name, path in (('dialog', dialog), ('diagnostic', diagnostic)):
            try:
                resolved = path.resolve(strict=True)
                if not resolved.is_file() or not os.access(resolved, os.X_OK):
                    raise ValueError('not an executable file')
            except (OSError, RuntimeError, ValueError) as exc:
                raise ValueError(f'Could not verify the {name} launcher as an executable file') from exc
            paths[f'{name}_path'] = str(resolved)
    except PROBE_ERRORS as exc:
        return {'status': 'unverified', 'reason': str(exc)}
    # The same launcher can sit under an overlay loaded before the `ask` kind existed (#144): there
    # a risky action's question is never shown and lapses into a refusal. Read-only, like the path.
    try:
        kinds = shell.confirmation_kinds(display)
        if 'ask' in kinds:
            paths['ask'] = 'supported'
        else:
            paths.update(ask='unsupported', ask_reason='The running overlay cannot show the question asked '
                         f'before a risky action, so each one is refused after 30 seconds. {shell.OLD_OVERLAY}')
        if 'point' in kinds:
            paths['point'] = 'supported'
        else:
            paths.update(point='unsupported', point_reason='The running overlay cannot draw the ring that point '
                         f'asks for, so nothing shows on screen. {shell.OLD_OVERLAY}')
    except PROBE_ERRORS as exc:
        paths.update(ask='unknown', ask_reason=str(exc), point='unknown', point_reason=str(exc))
    if paths['dialog_path'] == paths['diagnostic_path']:
        return {'status': 'matching', **paths}
    return {'status': 'mismatch', **paths,
            'reason': 'The dialog and doctor use different builds. If the overlay is stale, restart the '
                      'Omarchy shell or refresh the standalone overlay, then rerun doctor and reconnect '
                      'any outdated MCP client'}


def doctor() -> dict:
    """Check dependencies and session readiness without capture or input."""
    from . import ocr

    binaries = {name: shutil.which(name) for name in ('hyprctl', 'grim', 'wl-copy', 'wl-paste', 'busctl')}
    missing = [name for name, path in binaries.items() if not path]
    try:
        control.helper_binary()
    except MirrorError:
        missing.append('ai-mirror-input')
    report = {'missing': missing}
    try:
        report['ocr_languages'] = ocr.languages()
    except MirrorError as exc:
        report.update(ocr_languages=None, ocr_language_error=str(exc))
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
    report['confirmation_helper'] = _doctor_confirmation_helper(session[1] if session else None)
    return {'ok': not missing and report['compositor'] == 'reachable', **report}


def _generation(args) -> int:
    generation = args.get('generation')
    if type(generation) is not int:
        raise ValueError('generation is required -- from status, windows, a11y_find, a11y_tree or a screenshot frame')
    return generation


FOCUS_WAIT = 1.0     # after a yes: how long the target window gets to hold the keyboard again
# Matched with every run of spaces, - and _ read as one space.
CLOSES = re.compile(r'\b((close|kill|exit|quit)s?|(close|kill) ?window|(force ?)?kill ?active|terminate|halt|log ?(out|off)|'
                    r'sign ?out|end (the )?(current )?session|shut ?down|reboot|power ?off|'
                    r'(restart|turn off) (the )?(computer|pc|machine)|restart hyprland|'
                    r'wlogout|log (me|you) (out|off)|logging (out|off)|end (the |this )?(hyprland|desktop|user) session|'
                    r'shut (the |this )?(computer|pc|machine|system) down|hyprshutdown|uwsm stop|'
                    r'(pkill|killall)\b[^;&|]*\bhyprland)\b|'
                    r'\bHL\.Dispatcher\(signal\)|\bwindow\.signal\b', re.I)    # neither says that it ends the program
# The system menu, the power menu and the power panel ask; the main Omarchy menu does not (#182).
MENUS = re.compile(r'\b(system|session) ?menu\b|\bpower ?(menu|panel|options)\b|\bomarchy ?menu system\b', re.I)
POWER = re.compile(r'\W*(power|restart( (the )?system)?)\W*', re.I)     # a whole label
BINDS_FRESH = 10.0   # seconds before Hyprland's list is read again: about 25 ms, next to 164 ms for a key batch
BINDS_KEEP = 600.0   # how long the last good list of the same instance stands in for one that cannot be read
_MODMASK = {1: 'SHIFT', 4: 'CTRL', 8: 'ALT', 64: 'META'}
_CLOSE_BINDS: tuple[tuple, list[str]] | None = None
_LIVE_BINDS: tuple[str, float, list[tuple]] | None = None    # instance, when it was read, closing binds


def _asks(label, command) -> bool:
    label, command = (re.sub(r'[-_\s]+', ' ', text) for text in (label, command))
    return bool(any(rule.search(text) for rule in (CLOSES, MENUS) for text in (label, command)) or POWER.fullmatch(label))


def _live_close_binds(rows) -> list[tuple]:
    """(modifiers, key, ignore_mods) of each row that closes something and that a press here can fire.

    ignore_mods is None when Hyprland does not say (0.56)."""
    return [(frozenset(name for bit, name in _MODMASK.items() if row['modmask'] & bit), row['key'],
             None if row['flags'] is None else 'ignore_mods' in row['flags'])
            for row in rows
            if (not row['submap'] or 'submap_universal' in (row['flags'] or ()))
            and not row['catchall'] and not row['modmask'] & ~sum(_MODMASK)
            and _asks(row['description'], row['dispatcher'])]


def _close_binds() -> list:
    """Every bind that closes a window, ends the session or opens the system or power menu (#144, #182).

    Hyprland's own list, which has the defaults and what changed at run time, and the owner's files,
    which alone show the command behind a harmless label. A list that cannot be read is replaced by
    the last good one for a while, and then by `risk.UNREAD_BINDS`; never by "there are none".
    """
    global _LIVE_BINDS
    from . import risk
    # The instance the grant names: this process's environment may name one that is gone.
    instance, now = control.read_state().get('instance'), control.monotonic()
    known = _LIVE_BINDS if _LIVE_BINDS and _LIVE_BINDS[0] == instance else None
    if known is None or now - known[1] >= BINDS_FRESH:
        try:
            known = _LIVE_BINDS = (instance, now, _live_close_binds(host.binds(instance)))
        except (OSError, ValueError):
            if known is None or now - known[1] > BINDS_KEEP:
                return [risk.UNREAD_BINDS, *_lua_close_binds()]
    return [*known[2], *_lua_close_binds()]


def _lua_close_binds() -> list[str]:
    """The closing binds in the owner's own Hyprland files, as key combos (#144).

    From the bind index, by its label or its command: a bind whose command is a
    Lua function has only its label to go by. Read again only when a config file
    changed, because the index also asks Hyprland for its bind count.
    """
    global _CLOSE_BINDS
    from . import index
    try:
        stamp = tuple(sorted((p.name, p.stat().st_mtime_ns) for p in index.HYPR_DIR.glob('*.lua')))
        if _CLOSE_BINDS is None or _CLOSE_BINDS[0] != (str(index.HYPR_DIR), stamp):
            binds = [b['keys'] for b in index.keys()['binds']
                     if not b.get('computed') and _asks(b.get('label') or '', b.get('command') or '')]
            _CLOSE_BINDS = ((str(index.HYPR_DIR), stamp), binds)
        return list(_CLOSE_BINDS[1])
    except (OSError, ValueError, KeyError, TypeError):
        return []   # no readable config: Hyprland's own list and the built-in combos still ask


_NOT_PROBED = object()


def _input_gate(actions, lines, owners, window, generation, cancel, unattended, probe=None):
    """Ask before a risky batch (#144).

    Returns the lines to send, their owners, the keys they leave down, the keys
    they assume are down beforehand, and the `confirm` baseline if it was read here.

    Runs after the grant check and before one line is sent. A no raises
    `declined`, so nothing of the batch is sent.
    """
    from . import a11y, ask, risk
    from .input import key_code
    held = control.held_keys(generation)
    ordinary = sorted(held - risk._MODS.keys())
    if ordinary:
        if not window:
            raise MirrorError('invalid', f"{', '.join(ordinary)} is still held from an earlier batch, so this batch "
                                         'must name its window too: pass window, or release it with key_up')
        # The held key types into whatever has the keyboard; run_batch checks pointer lines only as pointer lines.
        try:
            control._require_target(window)
        except BaseException:
            control.HELPER.cancel()     # as run_batch does: the key must not go on typing into another window
            raise
    typing = bool(window) and needs_window(actions)
    focus = a11y.focused(window) if typing else None
    # A bind can sit on a bare mouse button or scroll step, so those need the list too.
    close = _close_binds() if any(line.startswith(('P ', 'K ', 'B ', 'S ')) for line in lines) else []
    reasons, down = risk.input_reasons(actions, focus, held, close)
    if not reasons:
        return lines, owners, down, held, _NOT_PROBED
    baseline = _NOT_PROBED
    ask.action({'rule': 'input', 'role': focus['role'] if focus else 'unknown',
                'name': focus['names'][0] if focus else '', 'reason': ' '.join(reasons)},
               generation, cancel, unattended=unattended is not None)
    # The question took the keyboard and released every held key. The yes is for this batch, in this
    # field: the target must hold the keyboard again, and the focused element must be the same one.
    if typing:
        deadline = control.monotonic() + FOCUS_WAIT
        while True:
            try:
                control._require_target(window)
                break
            except MirrorError:
                if control.monotonic() >= deadline:
                    raise
            if cancel:
                cancel.check()
            time.sleep(0.05)
        # The `confirm` baseline can take a second: read it now, so nothing slow sits between the
        # element check below and the send.
        if probe is not None:
            baseline = probe()
        again = a11y.focused(window)
        # The yes was for one element. An app that never shows its focus (many terminals) is held to the
        # window check above, by the owner's choice (#144); focus that appears or vanishes is a change.
        if bool(focus) != bool(again):
            raise MirrorError('wrong_target', 'the focused element could not be read, so the approval cannot '
                                              'be tied to it; nothing was sent. Use a11y_act on the control '
                                              'itself, or focus a field that a11y_find can see, then send again')
        if focus and again['identity'] != focus['identity']:
            raise MirrorError('stale_node', 'the focused element changed while the question was open; '
                                            'observe again before sending input')
    # Only carried modifiers go down again, first, so the combo that runs is the one approved. A carried
    # ordinary key stays released: pressing it again would be an action nobody approved.
    mods = sorted(k for k in held if k in risk._MODS)
    again_down = [f'K {key_code(k)} 1' for k in mods]
    after = risk.input_reasons(actions, None, mods, close)[1]
    # The question released every key, so these lines assume nothing is held.
    return again_down + lines, owners[:1] * len(again_down) + owners, after, set(), baseline


def _send_input(actions, lines, owners, window, generation, cancel, unattended, probe, frame):
    """Judge the batch, then deliver it with the helper state it was judged for."""
    for attempt in (1, 2):
        send, send_owners, after, assumed, baseline = _input_gate(
            actions, lines, owners, window, generation, cancel, unattended, probe)
        if baseline is _NOT_PROBED and probe is not None:
            baseline = probe()
        try:
            out = control.run_batch(send, generation, window=window, owners=send_owners, cancel=cancel,
                                    held=assumed, **frame)
        except MirrorError as exc:
            # The helper had to be started again and holds nothing now. Nothing was sent: judge the
            # batch again without the keys it no longer holds. Once is enough; they are forgotten.
            if exc.code != 'held_changed' or attempt == 2:
                raise
            continue
        control.commit_held(generation, after)
        return out, baseline


def _point(args: dict, *, cancel=None, can_observe=None) -> dict:
    """Ring one control for the human. A miss never says why: a reason would reveal a private window."""
    from . import a11y, ocr, privacy
    name = args.get('name')
    if not isinstance(name, str) or not name.strip():
        raise ValueError('name must be the visible name or text of one control')
    box, found, source = None, '', 'a11y'
    windows, visible = host.windows(), host.visible_workspaces()
    # enable=False: pointing only observes, so it must not switch the accessibility bus on.
    look = a11y.find(name, args.get('role'), args.get('app'), 1, cancel=cancel, enable=False)
    node = look['nodes'][0] if look['nodes'] else {}
    if node.get('withheld'):
        return {'found': False}     # a password field keeps its name and bounds; neither may leave
    on_screen = {w['address'] for w in windows if w.get('workspace') in visible}
    # A control on a hidden workspace has global bounds too, over whatever is shown there.
    if 'bounds' in node and node.get('bounds_space') != 'toolkit' and node.get('window') in on_screen:
        box, found = node['bounds'], node['name']
    elif look.get('unreadable'):
        # The text may be in a window that was withheld, and OCR could read it if the application has recovered.
        return {'found': False}
    else:
        source = 'ocr'
        m = host.monitor()
        try:
            read = ocr.read([m['x'], m['y'], m['w'], m['h']], name, 1, capture_watch=args.get('_capture_watch'))
        except MirrorError as exc:
            if exc.code != 'sensitive':
                raise
            read = {'lines': []}
        # Unverified masking could have left a password field's text readable.
        lines = read['lines'] if read.get('password_fields') != 'not_checked' else []
        if lines:
            box, found = lines[0]['box'], lines[0]['text']
    if box is None or privacy.refuse(tuple(box), windows, visible):
        return {'found': False}
    if cancel:
        cancel.check()
    label = 'Agent: ' + found[:60]
    until = control.now() + POINT_TTL
    # Last, so a policy withdrawn during the lookup leaves nothing on screen.
    if can_observe is not None and not can_observe():
        raise MirrorError('observation_denied', 'desktop observation is restricted')
    if control._highlight_enabled():
        control.atomic_write_json(control.root() / 'point.json', {'box': box, 'label': label, 'until': until})
    return {'found': True, 'box': box, 'label': label, 'source': source, 'until': until,
            **({'bounds_approximate': True} if source == 'a11y' and node.get('bounds_approximate') else {})}


def run(op: str, args: dict | None = None, by: str = 'human', *, cancel=None, can_observe=None,
        unattended: tuple[Path, str] | None = None) -> dict:
    args = args or {}
    if cancel:
        cancel.check()
    if by == 'agent' and op in OBSERVING and not (op == 'clipboard' and args.get('action') == 'write'):
        control.watch()
    if op == 'observation':
        if by != 'human':
            raise MirrorError('not_owner', 'only the person at the keyboard can manage observation policy')
        if 'mode' in args or 'highlight' in args:
            if 'highlight' in args and not isinstance(args['highlight'], bool):
                raise ValueError('highlight must be true or false')
            return control.set_observation_policy(args.get('mode'), highlight=args.get('highlight'))
        return control.read_observation_policy()
    if op == 'doctor':
        return doctor()
    if op == 'status':
        state = control.read_state()
        observation_mode = control.read_observation_policy()['mode']
        if not _readback_allowed(can_observe):
            return status_summary(state, observation_mode)
        monitors = host.monitors()
        state = control.read_state()
        # `audit` names the verb rather than embedding the trail. A reader
        # asking "what happened" tries status first, and a pointer is the
        # difference between discoverable and merely present; embedding a
        # slice would put the trail in every status call including the MCP
        # one, which is the CLI-only decision in through a side door.
        return {**state, 'observation_mode': observation_mode, 'monitors': monitors, 'audit': 'ai-mirror audit'}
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
        if mode == 'resume':
            if by != 'human':
                raise MirrorError('not_owner', 'only the desktop owner can resume a handoff')
            return control.resume_handoff(args.get('id'))
        if mode == 'handoff':
            return control.set_owner(mode, by, reason=args.get('reason', ''), limit=args.get('limit', 120))
        if mode == 'arm':
            if by != 'human':
                raise MirrorError('not_owner', 'only the desktop owner can arm unattended control')
            policy = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config') / UNATTENDED_POLICY
            if not control.unattended_enabled(policy):
                raise MirrorError('remote_policy', 'unattended control is disabled')
            host.resolve(strict=True)
            return control.arm_unattended(os.environ[host.SIG], policy)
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
        return control.set_owner(mode, by, unattended=unattended)
    if op == 'screenshot':
        dest = Path(args.get('out') or control.root() / 'shot.png').absolute()
        return control.screenshot(dest, args.get('output'), args.get('region'), args.get('max_size'),
                                  args.get('window'), track_layout=args.get('_track_layout', False),
                                  capture_watch=args.get('_capture_watch'), marks=args.get('marks'),
                                  mask_private=args.get('mask_private', True))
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
            return _clipboard_read()
        if args.get('action') == 'write':
            generation = _generation(args)
            control.require_agent(generation)
            text = args.get('text')
            data = text.encode() if isinstance(text, str) else None
            if data is None or len(data) > 1 << 20:
                raise ValueError('text must be a string up to 1 MiB')
            # wl-copy forks a daemon that serves the clipboard; it must not inherit our
            # stdout, which is the MCP JSON-RPC channel.
            # --type: without it wl-copy sniffs the content, and text like "d: x" is offered as
            # application/x-coff with no text target, so nothing can paste it (#92).
            control.require_agent(generation, refresh=True)
            subprocess.run(['wl-copy', '--type', 'text/plain;charset=utf-8'], input=data,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=10)
            return {'ok': True}
        raise ValueError('action must be read or write')
    if op == 'a11y_tree':
        from . import a11y
        gen = control.read_state().get('generation')
        return {**a11y.tree(args.get('app'), args.get('depth', 12), args.get('max_nodes', 400), cancel=cancel), 'generation': gen}
    if op == 'a11y_find':
        from . import a11y
        gen = control.read_state().get('generation')
        return {**a11y.find(args.get('name'), args.get('role'), args.get('app'), args.get('limit', 20), cancel=cancel), 'generation': gen}
    if op == 'point':
        return _point(args, cancel=cancel, can_observe=can_observe)
    if op == 'browser_read':
        from . import browser
        if by != 'agent':
            raise MirrorError('not_owner', 'the browser reader is available only through MCP')
        result = browser.read(_generation(args), can_observe)
        control.watch()
        return result
    if op == 'terminal_read':
        from . import herdr
        return herdr.read(args.get('window'), _generation(args), args.get('pane'), mcp=by == 'agent')
    if op in ('ocr', '_wait_pixels'):
        from . import image, ocr
        deadline = args.get('_deadline')
        budget = {'deadline': deadline} if deadline is not None else {}
        region, window = args.get('region'), args.get('window')
        if (region is None) == (window is None):
            raise ValueError('give exactly one of window or region')
        gen = control.read_state().get('generation')  # before the capture, as a11y_find does
        if window is not None:
            prepared = control._window_capture(window, **budget)
            region = prepared['region']
        elif (not isinstance(region, list) or len(region) != 4 or any(type(v) is not int for v in region)
              or region[2] <= 0 or region[3] <= 0):
            raise ValueError('region must be [x, y, width, height] in layout pixels, width and height positive')
        options = {'stable': prepared['stable_id'], 'window': window} if window is not None else {}
        capture_watch = args.get('_capture_watch')
        if op == '_wait_pixels':
            stable = options.get('stable')
            with ocr.capture_guard(region, stable, capture_watch, deadline) as scene:
                ppm, _ = ocr.masked_capture(region, stable, window, scene, scale=1, deadline=deadline)
                pixels = image.read_ppm(ppm)
            result = {'pixels': pixels, 'target': prepared if window is not None else region}
        else:
            result = ocr.read(region, args.get('find'), args.get('limit', 50), args.get('language'),
                              capture_watch=capture_watch, **options, **budget)
        if window is not None:
            after = control._window_capture(window, **budget)
            if after != prepared:
                raise MirrorError('stale_frame', 'window changed during OCR')
            result.update(view_only=after['view_only'], note=after['note'])
        return {**result, 'generation': gen}
    if op == 'wait':
        # Read-only, and outside the ownership gate for the same reason as
        # index: observing is not acting. A caller whose control was revoked
        # already fails on its next input with not_owner.
        from . import wait
        return wait.until(args, cancel=cancel, can_observe=can_observe)
    if op == 'watch':
        # A watch lives in the MCP server that started it, so a one-shot process cannot start one.
        from . import watch
        action = args.get('action')
        if action == 'status':
            return watch.status()
        if action == 'cancel':
            return watch.cancel(by)
        raise MirrorError('invalid', 'start is MCP-only' if action == 'start' else 'action must be status or cancel')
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
        if op == 'speak':
            from . import speech
            return speech.say(args['text'], generation, cancel=cancel)
        if op == 'input':
            actions = args.get('actions')
            window = args.get('window')
            confirm = None
            if args.get('confirm') is not None:
                from . import wait
                confirm = wait.confirmation(args['confirm'], cancel=cancel,
                                            can_observe=can_observe)  # raises before anything is sent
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
            pointer_frame = {'frame': args['_frame']} if '_frame' in args else {}
            if '_mark_targets' in args:
                pointer_frame['mark_targets'] = args['_mark_targets']
            if confirm is None or not _readback_allowed(can_observe):
                return _send_input(actions, lines, owners, window, generation, cancel, unattended, None,
                                   pointer_frame)[0]
            confirm_name, timeout, before, finish = confirm

            def probe():
                try:
                    # Capped apart from timeout: a slow read must not hold the keystroke back.
                    return before(1.0)
                except Exception as exc:  # noqa: BLE001 - still send; finish reports it
                    return exc

            out, b0 = _send_input(actions, lines, owners, window, generation, cancel, unattended, probe,
                                  pointer_frame)
            if not _readback_allowed(can_observe):
                return out
            if confirm_name == 'focus_changed' and window:
                started = time.monotonic()
                with wait._atspi_wake(window, cancel=cancel, budget=timeout) as wake:
                    spent = time.monotonic() - started  # setup comes out of the confirm's timeout
                    res = finish(b0, wake=wake, spent=spent) if wake is not None else finish(b0, spent=spent)
                    return {**out, 'confirm': res}
            return {**out, 'confirm': finish(b0)}
        if op in ('window', 'launch', 'a11y_act'):      # each can move the focus under a held key
            from . import risk
            held = control.held_keys(generation)
            if risk.pressing(held) or risk.deleting(held):
                raise MirrorError('invalid', risk.PRESS_HELD if risk.pressing(held) else risk.DELETE_HELD)
        if op == 'window':
            result = _window(args, cancel=cancel, can_observe=can_observe)
            control.note_preview(args['address'], generation)
            return result
        if op == 'launch':
            return _launch(args, by, generation, cancel=cancel, can_observe=can_observe)
        if op == 'a11y_act':
            from . import a11y, ask

            def recheck():
                # At the write itself: a request cancelled after the yes must not write (#144).
                if cancel:
                    cancel.check()
                return control.require_agent(generation, refresh=True)

            target_pids = []

            def preview():
                if target_pids and type(target_pids[0]) is int and target_pids[0] > 0:
                    control.note_preview(None, generation, pid=target_pids[0])

            try:
                result = a11y.act(
                    args.get('node'), args.get('action'), args.get('text'), args.get('expect'),
                    args.get('timeout'), args.get('value'), recheck=recheck, can_observe=can_observe,
                    on_target_pid=target_pids.append,
                    confirm=lambda what: ask.action(what, generation, cancel, unattended=unattended is not None))
            except MirrorError as exc:
                # Delivered but not read back still addressed that window.
                if exc.code == 'not_confirmed':
                    preview()
                raise
            preview()
            return result
    raise ValueError(f'Unknown operation: {op}')
