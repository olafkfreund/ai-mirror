"""Read one explicitly armed Chromium document through its native-messaging port."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import secrets
import select
import socket
import stat
import struct
import subprocess
import sys
import time

from . import control, guard, host, privacy
from .control import MirrorError

ORIGIN = 'chrome-extension://pbmdpojpglbepdmafojkjebbnfpcjlla/'
HOST_MANIFEST = 'org.aimirror.browser.json'
TEXT_LIMIT = 65536
FRAME_LIMIT = 2 * TEXT_LIMIT + 1024
TIMEOUT = 3
DOCUMENT = re.compile(r'[0-9a-fA-F]{32}')
UNAVAILABLE = 'arm the visible tab in the dedicated Chromium window'
A11Y_FRAME = 'omarchy-ai-mirror-frame'


def enabled() -> bool:
    config = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config')
    try:
        return (config / 'ai-mirror/browser-enabled').read_bytes() == b'1\n'
    except OSError:
        return False


def _record(name: str) -> dict:
    try:
        data = json.loads((control.root() / name).read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _live(record: dict) -> bool:
    pid, birth = record.get('pid'), record.get('start')
    return type(pid) is int and pid > 1 and isinstance(birth, str) and control.proc_start(pid) == birth


def _profile() -> Path:
    data = Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local/share').resolve()
    profile = data / 'ai-mirror/chromium'
    for path in (profile, profile / 'Default', profile / 'NativeMessagingHosts',
                 profile / 'config/chromium/NativeMessagingHosts', profile / 'Local State'):
        if path.resolve() == path:
            continue
        raise MirrorError('unavailable', 'the dedicated browser directory must not be a symlink')
    return profile


def _single_profile(profile: Path) -> bool:
    try:
        state = json.loads((profile / 'Local State').read_text())
        return set(state['profile']['info_cache']) == {'Default'}
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _enrollment() -> dict:
    record = _record('browser-enrollment.json')
    profile = _profile()
    if (not _live(record) or record.get('instance') != os.environ.get(host.SIG)
            or record.get('profile') != str(profile)):
        raise MirrorError('unavailable', UNAVAILABLE)
    try:
        exe = os.readlink(f"/proc/{record['pid']}/exe")
    except OSError:
        raise MirrorError('unavailable', UNAVAILABLE) from None
    if exe != record.get('exe'):
        raise MirrorError('unavailable', UNAVAILABLE)
    if not _single_profile(profile):
        raise MirrorError('unavailable', 'wait for the dedicated Chromium Default profile to finish opening')
    return record


def launch() -> int:
    profile = _profile()
    spec = os.environ.get('AI_MIRROR_BROWSER_MANIFEST')
    extension = os.environ.get('AI_MIRROR_BROWSER_EXTENSION')
    chromium = os.environ.get('AI_MIRROR_CHROMIUM')
    exe = os.environ.get('AI_MIRROR_CHROMIUM_EXE')
    instance = os.environ.get(host.SIG)
    if not all((spec, extension, chromium, exe, instance)):
        raise MirrorError('unavailable', 'launch the packaged reader from the Hyprland session')
    with control.locked('browser'):
        enrollment_path = control.root() / 'browser-enrollment.json'
        ticket_path = control.root() / 'browser-arm.json'
        if _live(_record(enrollment_path.name)):
            raise MirrorError('unavailable', 'the dedicated Chromium is already running')
        ticket_path.unlink(missing_ok=True)
        profile.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = profile.stat()
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise MirrorError('unavailable', 'the dedicated Chromium directory must be private')
        manifests = profile / 'NativeMessagingHosts'
        manifests.mkdir(mode=0o700, exist_ok=True)
        control.atomic_write_json(manifests / HOST_MANIFEST, json.loads(Path(spec).read_text()))
        config = profile / 'config'
        control.atomic_write_json(config / 'chromium/NativeMessagingHosts' / HOST_MANIFEST,
                                  json.loads(Path(spec).read_text()))
        env = dict(os.environ, XDG_CONFIG_HOME=str(config), CHROME_CONFIG_HOME=str(config))
        args = [chromium, '--ozone-platform=wayland', '--force-renderer-accessibility',
                '--no-first-run', '--no-default-browser-check',
                '--password-store=basic', '--disable-sync', '--disable-extensions-except=' + extension,
                '--load-extension=' + extension, '--user-data-dir=' + str(profile), '--profile-directory=Default']
        guard.check('browser.launch', 'browser.launch')
        process = subprocess.Popen(args, env=env, stdin=subprocess.DEVNULL)
        try:
            record = {'pid': process.pid, 'start': control.proc_start(process.pid), 'instance': instance,
                      'exe': exe, 'profile': str(profile)}
            control.atomic_write_json(enrollment_path, record)
        except BaseException:
            process.terminate()
            process.wait()
            raise
    try:
        return process.wait()
    finally:
        with control.locked('browser'):
            if _record(enrollment_path.name) == record:
                enrollment_path.unlink(missing_ok=True)
                ticket_path.unlink(missing_ok=True)


def _prepare_arm() -> None:
    enrollment = _enrollment()
    with control.locked('control'):
        state = control._load()
        if state.get('owner') != 'off':
            raise MirrorError('not_owner', 'stop desktop control before selecting a tab')
        control.atomic_write_json(control.root() / 'browser-arm.json',
                                  {'generation': state['generation'], 'enrollment': enrollment})


def _consume_arm(enrollment: dict) -> None:
    with control.locked('control'):
        state = control._load()
        ticket = _record('browser-arm.json')
        if (state.get('owner') != 'off' or ticket.get('generation') != state.get('generation')
                or ticket.get('enrollment') != enrollment):
            raise MirrorError('not_owner', 'prepare a local tab selection before granting desktop control')
        (control.root() / 'browser-arm.json').unlink()


def _bounded_read(fd: int, amount: int, deadline: float) -> bytes:
    data = bytearray()
    while len(data) < amount:
        ready, _, _ = select.select([fd], [], [], max(0, deadline - time.monotonic()))
        if not ready:
            raise TimeoutError('browser bridge timed out')
        chunk = os.read(fd, amount - len(data))
        if not chunk:
            raise EOFError('browser bridge closed')
        data.extend(chunk)
    return bytes(data)


def _receive(fd: int, limit: int) -> dict:
    deadline = time.monotonic() + TIMEOUT
    length, = struct.unpack('=I', _bounded_read(fd, 4, deadline))
    if not 0 < length <= limit:
        raise ValueError('invalid browser frame length')
    value = json.loads(_bounded_read(fd, length, deadline))
    if not isinstance(value, dict):
        raise ValueError('invalid browser frame')
    return value


def _frame(value: dict) -> bytes:
    payload = json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode()
    if not 0 < len(payload) <= FRAME_LIMIT:
        raise ValueError('invalid browser frame length')
    return struct.pack('=I', len(payload)) + payload


def _peer(sock: socket.socket) -> int:
    pid, uid, _ = struct.unpack('3i', sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    if uid != os.getuid():
        raise MirrorError('not_owner')
    return pid


def _viewport(enrollment: dict) -> tuple:
    rows = host.windows(timeout=1)
    candidates = [row for row in rows if row.get('pid') == enrollment['pid']]
    if len(candidates) != 1:
        raise MirrorError('unavailable', UNAVAILABLE)
    row = candidates[0]
    address = row.get('address')
    stable = str(row.get('stableId', ''))
    if not isinstance(address, str) or not host.ADDRESS_RE.fullmatch(address) or not re.fullmatch('[0-9a-f]+', stable):
        raise MirrorError('unavailable', UNAVAILABLE)
    if privacy.of(row):
        raise MirrorError('sensitive', 'the browser window is private')
    visible = host.visible_workspaces()
    monitor = next((m for m in host.monitors(timeout=1) if m['id'] == row.get('monitor')), None)
    x, y = row['at']
    w, h = row['size']
    if (monitor is None or str(row.get('workspace')) not in visible or
            not monitor['x'] <= x < x + w <= monitor['x'] + monitor['w'] or
            not monitor['y'] <= y < y + h <= monitor['y'] + monitor['h'] or
            host.focused_address() != address or
            privacy.covering((x, y, w, h), [r for r in rows if r.get('address') != address], visible)):
        raise MirrorError('unavailable', UNAVAILABLE)
    raw_layers = json.loads(host.ctl('layers', '-j', timeout=1))
    for group in raw_layers.values():
        for level, layers in group['levels'].items():
            if int(level) < 2:
                continue
            for layer in layers:
                if layer.get('namespace') == A11Y_FRAME:
                    continue
                lx, ly, lw, lh = (layer[key] for key in ('x', 'y', 'w', 'h'))
                if lx < x + w and x < lx + lw and ly < y + h and y < ly + lh:
                    raise MirrorError('unavailable', UNAVAILABLE)
    return address, stable, row['workspace'], monitor['id'], x, y, w, h


def _browser_scope(enrollment: dict) -> tuple:
    window = _viewport(enrollment)
    if _enrollment() != enrollment:
        raise MirrorError('unavailable', UNAVAILABLE)
    return window


def _request_peer(sock: socket.socket, generation: int) -> None:
    pid = _peer(sock)
    state = control.read_state()
    if (state.get('owner') != 'agent' or state.get('generation') != generation or
            state.get('held_by') != {'pid': pid, 'start': control.proc_start(pid)}):
        raise MirrorError('not_owner')


def _document(hello: dict) -> dict:
    if (set(hello) != {'op', 'tab', 'window', 'document'} or hello.get('op') != 'arm' or
            any(type(hello.get(key)) is not int or hello[key] < 0 for key in ('tab', 'window')) or
            not isinstance(hello.get('document'), str) or not DOCUMENT.fullmatch(hello['document'])):
        raise ValueError('invalid browser document')
    return {key: hello[key] for key in ('tab', 'window', 'document')}


def _body(response: dict) -> dict:
    if response.get('error') == 'visibility':
        raise MirrorError('unavailable', 'the browser could not prove viewport visibility')
    value = response.get('text')
    if (set(response) != {'text', 'truncated'} or not isinstance(value, str) or
            len(value.encode()) > TEXT_LIMIT or type(response.get('truncated')) is not bool):
        raise ValueError('invalid browser text')
    return response


def _native_request(sock, stdin, stdout, enrollment, window, document):
    request = _receive(sock.fileno(), 1024)
    generation = request.get('generation')
    if set(request) != {'op', 'generation'} or request.get('op') != 'read' or type(generation) is not int:
        raise ValueError('invalid browser request')
    _request_peer(sock, generation)
    policy = control.read_observation_policy()
    if policy['mode'] == 'paused':
        raise MirrorError('observation_denied')
    if _browser_scope(enrollment) != window:
        raise MirrorError('unavailable', UNAVAILABLE)
    nonce = secrets.token_hex(16)
    stdout.write(_frame({'op': 'read', 'nonce': nonce}))
    stdout.flush()
    result = _receive(stdin, FRAME_LIMIT)
    payload = result.pop('body', None)
    if result != {'op': 'result', 'nonce': nonce, **document} or not isinstance(payload, dict):
        raise ValueError('invalid browser reply')
    data = _body(payload)
    _request_peer(sock, generation)
    if control.read_observation_policy() != policy:
        raise MirrorError('observation_denied')
    if _browser_scope(enrollment) != window:
        raise MirrorError('unavailable', UNAVAILABLE)
    sock.sendall(_frame(data))


def _socket(pid: int) -> Path:
    return control.root() / f'browser-{pid}.sock'


def native(origin: str) -> None:
    enrollment = _enrollment()
    if origin != ORIGIN or os.getppid() != enrollment['pid']:
        raise MirrorError('not_owner')
    stdin, stdout = sys.stdin.fileno(), sys.stdout.buffer
    document = _document(_receive(stdin, 1024))
    window = _browser_scope(enrollment)
    _consume_arm(enrollment)
    identity = {'pid': os.getpid(), 'start': control.proc_start(os.getpid()), 'enrollment': enrollment}
    registered = control.root() / 'browser-armed.json'
    endpoint = _socket(identity['pid'])
    try:
        with socket.socket(socket.AF_UNIX) as listener:
            endpoint.unlink(missing_ok=True)
            listener.bind(str(endpoint))
            endpoint.chmod(0o600)
            listener.listen(1)
            with control.locked('browser'):
                control.atomic_write_json(registered, identity)
            stdout.write(_frame({'op': 'armed'}))
            stdout.flush()
            while True:
                ready, _, _ = select.select([stdin, listener], [], [])
                if stdin in ready:
                    return  # navigation, focus change or port closure disarms the document
                connection, _ = listener.accept()
                with connection:
                    connection.settimeout(TIMEOUT)
                    try:
                        _native_request(connection, stdin, stdout, enrollment, window, document)
                    except MirrorError as exc:
                        if exc.code in ('not_owner', 'observation_denied'):
                            connection.sendall(_frame({'error': exc.code}))
                            continue
                        return
                    except (EOFError, OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError):
                        return
    finally:
        with control.locked('browser'):
            if _record(registered.name) == identity:
                registered.unlink(missing_ok=True)
            endpoint.unlink(missing_ok=True)


def _authorize(generation: int, can_observe) -> None:
    if not enabled() or control.SERVER is None:
        raise MirrorError('not_owner', 'the opt-in reader requires its MCP grant')
    control.require_agent(generation)
    if can_observe is None or not can_observe():
        raise MirrorError('observation_denied')


def read(generation: int, can_observe) -> dict:
    _authorize(generation, can_observe)
    armed = _record('browser-armed.json')
    enrollment = _enrollment()
    if not _live(armed) or armed.get('enrollment') != enrollment:
        raise MirrorError('unavailable', UNAVAILABLE)
    try:
        endpoint = _socket(armed['pid'])
        entry = endpoint.lstat()
        if not stat.S_ISSOCK(entry.st_mode) or stat.S_IMODE(entry.st_mode) != 0o600 or entry.st_uid != os.getuid():
            raise MirrorError('unavailable', UNAVAILABLE)
        with socket.socket(socket.AF_UNIX) as connection:
            connection.settimeout(TIMEOUT)
            connection.connect(str(endpoint))
            if _peer(connection) != armed['pid'] or not _live(armed):
                raise MirrorError('unavailable', UNAVAILABLE)
            _authorize(generation, can_observe)
            connection.sendall(_frame({'op': 'read', 'generation': generation}))
            response = _receive(connection.fileno(), FRAME_LIMIT)
        if response == {'error': 'observation_denied'}:
            raise MirrorError('observation_denied')
        result = _body(response)
    except (EOFError, OSError, ValueError, KeyError, TypeError, UnicodeError):
        raise MirrorError('unavailable', UNAVAILABLE) from None
    _authorize(generation, can_observe)
    if _record('browser-armed.json') != armed:
        raise MirrorError('unavailable', UNAVAILABLE)
    return {**result, 'generation': generation}


def main(argv: list[str]) -> int:
    try:
        if argv[:1] == ['native'] and len(argv) == 2:
            native(argv[1])
        elif enabled() and argv == ['launch']:
            return launch()
        elif enabled() and argv == ['arm']:
            _prepare_arm()
            print('Select the visible tab and invoke its ai-mirror extension action.')
        else:
            raise MirrorError('unavailable', 'enable the browser reader and use launch or arm')
        return 0
    except (MirrorError, EOFError, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print(str(exc) if isinstance(exc, MirrorError) else 'browser reader unavailable', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
