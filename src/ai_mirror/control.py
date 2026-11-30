"""Host control state, the persistent input helper, and screen capture.

One state file decides whether an agent may drive the desktop. Every change
bumps `generation`, so input observed under an older grant is refused. The
kill switch is a separate process: it writes the state and signals every
registered MCP server, which closes its helper so the helper releases all
held keys and buttons (a virtual keyboard can only be released by its owner).
"""
from __future__ import annotations

import fcntl
import json
import os
import re
import select
import shutil
import signal
import secrets
import struct
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from . import guard, host, privacy



def _switched(old, new):
    audit('instance-changed', **{'from': old, 'to': new})
    HELPER.stop()  # its Wayland connection is to the dead compositor and still answers OK
    read_state()   # revokes a grant stamped with the instance that is gone


host.on_switch = _switched

REPO_HELPER = Path(__file__).resolve().parents[2] / 'build/ai-mirror-input'


class MirrorError(Exception):
    """Structured error with a stable machine-readable code.

    `details` carries machine-readable facts the message states in prose --
    how much of a batch was delivered, say (#30). A caller that acts on the
    numbers must not have to parse the sentence.
    """

    def __init__(self, code: str, detail: str = '', details: dict | None = None):
        self.code = code
        self.details = details or {}
        super().__init__(code if not detail else f'{code}: {detail}')


def root() -> Path:
    base = os.environ.get('XDG_RUNTIME_DIR', f'/run/user/{os.getuid()}')
    path = Path(base) / 'ai-mirror'
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def atomic_write_json(path: Path, obj: object) -> None:
    """Write via tmp file + rename so readers (and the bar's FileView) never see partials."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.tmp-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as fh:
            json.dump(obj, fh, indent=1, sort_keys=True)
            fh.write('\n')
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


_HELD: set[str] = set()


@contextmanager
def locked(name: str):
    # Re-entrant: flock on a second fd from the same process would deadlock, and
    # read_state() writes an expiry from inside set_owner's lock.
    if name in _HELD:
        yield
        return
    with open(root() / f'{name}.lock', 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        _HELD.add(name)
        try:
            yield
        finally:
            _HELD.discard(name)


def proc_start(pid: int) -> str | None:
    """Process birth time; guards pid files against pid reuse."""
    try:
        fields = Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()
        return fields[19] if fields[0] != 'Z' else None
    except (OSError, IndexError):
        return None


# -- control state -----------------------------------------------------------

REQUEST_TTL = 30       # seconds a request waits for the human before it lapses
IDLE_LIMIT = 600       # seconds a grant survives without the agent using it


# A request nobody answers usually means nothing drew the dialog, so say where it comes from.
LAPSED = ('nobody answered the request within 30s; the ai-mirror bar widget draws the dialog '
          '(omarchy plugin enable olafkfreund.ai-mirror --section right)')

RESTARTED = 'Hyprland restarted since control was granted; ask again'


def now() -> float:
    """The clock, in one place, so the tests can move it."""
    return time.time()


def stamp() -> str:
    return time.strftime('%Y-%m-%dT%H:%M:%S%z')


def audit(event: str, **fields) -> None:
    """One JSON object per line; the record of who asked and who answered."""
    line = json.dumps({'event': event, 'at': stamp(), **fields}, sort_keys=True)
    path = root() / 'audit.jsonl'
    with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), 'a', encoding='utf-8') as fh:
        fh.write(line + '\n')


def boot_time() -> str | None:
    """When this boot began, which is when the audit log began.

    Not the file's mtime: that is the time of the LAST write, and the question
    a reader has is how far back an empty answer reaches. `root()` lives under
    $XDG_RUNTIME_DIR, which does not survive a reboot, so boot time is the
    honest bound.

    Returns None rather than raising when /proc/stat has no btime: a missing
    bound should cost the caller a sentence, never the whole answer.
    """
    try:
        for line in Path('/proc/stat').read_text().splitlines():
            if line.startswith('btime '):
                return time.strftime('%Y-%m-%dT%H:%M:%S%z', time.localtime(int(line.split()[1])))
    except (OSError, ValueError, IndexError):
        pass
    return None


def read_audit(limit: int = 20) -> dict:
    """The audit log, read back. Never writes, and there is no verb that does.

    `source` is the load-bearing field. root() creates its directory on every
    call, so the directory always exists and only the FILE says whether
    anything was recorded -- and because $XDG_RUNTIME_DIR does not survive a
    reboot, 'no entries' and 'this machine rebooted since' are otherwise the
    same picture. A caller that cannot tell them apart reads the first as an
    all-clear.

    A malformed line is skipped and counted, not fatal. The log is append-only
    from one writer, so a partial line means a crash mid-write; refusing to
    show the other four hundred entries because of it is the wrong trade for
    something reached for when worried.

    `via` and `chain` show what answered, as that process reported it; on a
    shared account they are evidence, not proof.
    """
    path = root() / 'audit.jsonl'
    if not path.exists():
        return {'entries': [], 'source': 'absent', 'total': 0, 'skipped': 0}

    entries, skipped = [], 0
    for line in path.read_text(encoding='utf-8', errors='replace').splitlines():
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            skipped += 1
            continue
        entries.append(obj if isinstance(obj, dict) else {'event': 'unreadable'})

    total = len(entries)
    if limit > 0:
        entries = entries[-limit:]
    return {'entries': entries, 'source': 'file', 'total': total, 'skipped': skipped}


def _load() -> dict:
    try:
        state = json.loads((root() / 'state.json').read_text())
        if isinstance(state, dict):
            return state
    except (OSError, ValueError):
        pass
    return {'owner': 'off', 'generation': 0}


def _a11y_enable() -> dict:
    """Expose accessibility for the agent's tenure, recording what was already on.

    Never blocks taking control: input is the point of control and a11y is a
    bonus, so a missing busctl must not cost the agent its hands. The failure
    surfaces where it matters, when a11y is actually read.
    """
    from . import a11y  # late: a11y imports MirrorError from this module
    try:
        return a11y.enable_bus()
    except MirrorError:
        return {}


def _a11y_restore(before: dict) -> None:
    """Put back only what we switched on, so a human's screen reader stays on."""
    from . import a11y
    for prop, was in (before or {}).items():
        if was is False:
            try:
                a11y.set_bus_property(prop, False)
            except MirrorError:
                pass


def _write(state: dict) -> dict:
    atomic_write_json(root() / 'state.json', state)
    return state


def _lapsed(state: dict) -> bool:
    return state.get('owner') == 'pending' and now() > state.get('request', {}).get('expires', 0)


def _instance_running(sig: str) -> bool:
    """Whether that Hyprland is alive: its lock file names the pid. No hyprctl, and no
    comparison with this process's environment, which may be the stale one."""
    try:
        runtime = os.environ.get('XDG_RUNTIME_DIR') or f'/run/user/{os.getuid()}'
        pid = int((Path(runtime) / 'hypr' / sig / 'hyprland.lock')
                  .read_text().split()[0])
        os.kill(pid, 0)
    except PermissionError:
        return False  # Hyprland runs as this user: a pid we can't signal is someone else's (reused)
    except (KeyError, OSError, ValueError, IndexError):
        return False
    return _is_hyprland(pid)


def _is_hyprland(pid: int) -> bool:
    """A dead Hyprland's pid can be reused: the process must still be Hyprland
    (".Hyprland-wrapp" on NixOS). Unreadable /proc counts as Hyprland."""
    try:
        return 'hyprland' in Path(f'/proc/{pid}/comm').read_text().lower()
    except OSError:
        return True


def _restarted(state: dict) -> bool:
    # The bar calls read_state, so this reads a file and signals a pid, never hyprctl.
    return (state.get('owner') in ('agent', 'pending') and bool(state.get('instance'))
            and not _instance_running(state['instance']))


def _revoke_if_restarted(state: dict) -> None:
    if not _restarted(state):
        return
    with locked('control'):
        state = _load()
        if not _restarted(state):
            return
        audit('instance-changed-revoke', stamped=state['instance'],
              current=os.environ.get(host.SIG), holder=_holder_pid(state.get('held_by')))
        _a11y_restore(state.get('a11y_before') or {})
        _write({'owner': 'off', 'generation': int(state.get('generation', 0)) + 1,
                'since': stamp(), 'enabled_by': None, 'why': RESTARTED})


def read_state() -> dict:
    """The state as it stands, with a request nobody answered already lapsed."""
    state = _load()
    _revoke_if_restarted(state)
    state = _load()
    if not _lapsed(state):
        return state
    with locked('control'):
        state = _load()
        if not _lapsed(state):
            return state
        audit('expired', request=state['request'].get('id'), by=state['request'].get('by'),
              holder=_holder_pid((state.get('request') or {}).get('server')))
        _a11y_restore(state.get('a11y_before') or {})
        return _write({'owner': 'off', 'generation': int(state.get('generation', 0)) + 1,
                       'since': stamp(), 'enabled_by': None, 'why': LAPSED})


def _holder_pid(held_by):
    """The pid in a holder record, for the audit line. None when nobody's server holds it."""
    return held_by.get('pid') if isinstance(held_by, dict) else None


def _holder_running(held_by) -> bool:
    """Whether the process recorded as holding control is still that process.

    A pid on its own is not an identity -- pids are reused -- so the birth time
    recorded with it has to match too. Anything that is not a well-formed
    record of a live process reads as "not running", which errs toward letting
    control be released rather than toward a desktop nobody can take back.
    """
    if not isinstance(held_by, dict):
        return False
    pid = held_by.get('pid')
    if not isinstance(pid, int):
        return False
    return proc_start(pid) == held_by.get('start') and held_by.get('start') is not None


def _may_release(state: dict) -> bool:
    """Whether an agent may end this grant (#40).

    The person at the keyboard is never asked this question -- their stop is
    unconditional, and `set_owner` only consults this for `by == 'agent'`.
    """
    if 'held_by' not in state:
        return True  # granted before #40; behaves as it always did
    held_by = state['held_by']
    if SERVER is not None and held_by == SERVER:
        return True  # our own grant
    if held_by is None:
        # A CLI caller holds it. No server speaks for that grant, and there is
        # no process to outlive: it ends with the idle timeout, the person, or
        # the same CLI.
        return False
    return not _holder_running(held_by)  # a holder that is gone holds nothing


def release_if_held(server: dict | None, generation: int | None = None) -> bool:
    """End a grant, or an unanswered request, that belongs to `server`.

    Called when a server stops. `server` is passed rather than read from the
    module global because `unregister_server` has already cleared it by then --
    and because a server that never registered holds nothing, which is exactly
    what `None` should mean here.

    Silent when the grant is someone else's: a server ending is not a reason to
    take a desktop from another agent (#40).
    """
    state = read_state()
    if state.get('owner') == 'pending':
        mine = (state.get('request') or {}).get('server')
    elif state.get('owner') == 'agent':
        mine = state.get('held_by')
    else:
        return False
    if server is None or mine != server:
        return False
    if generation is not None and state.get('generation') != generation:
        return False
    set_owner('off', 'human')  # ours to end; the ownership check has just been made
    return True


def set_owner(mode: str, by: str) -> dict:
    """mode=agent asks the human; only confirm_request grants control."""
    if mode not in ('agent', 'off') or by not in ('agent', 'human'):
        raise ValueError('mode must be agent or off')
    with locked('control'):
        state = read_state()
        generation = int(state.get('generation', 0)) + 1
        if mode == 'agent':
            # Who is asking, so the grant can be told from anyone else's (#40).
            # None means a CLI caller: nobody's server speaks for that grant.
            request = {'id': secrets.token_hex(8), 'by': by, 'since': stamp(),
                       'expires': now() + REQUEST_TTL, 'server': SERVER}
            audit('requested', request=request['id'], by=by, holder=_holder_pid(SERVER))
            pending = {'owner': 'pending', 'generation': generation, 'since': stamp(),
                       'enabled_by': None, 'request': request}
            # A stale name here would revoke the request before the human sees it; the
            # grant is stamped by the answerer, whose hyprctl has made its name live.
            instance = os.environ.get(host.SIG)
            if instance and _instance_running(instance):
                pending['instance'] = instance
            # Carry the record across a re-request from a live grant. The
            # properties are already on, so recapturing after the confirm would
            # record what we set ourselves and `off` would restore the wrong
            # thing. Asking again must not lose what asking the first time found.
            if state.get('a11y_before'):
                pending['a11y_before'] = state['a11y_before']
            state = _write(pending)
        else:
            if by == 'agent' and state.get('owner') in ('agent', 'pending') and not _may_release(state):
                holder = state.get('held_by')
                whose = f"another agent (server pid {holder['pid']})" if holder else 'a caller with no server'
                raise MirrorError('not_owner',
                                  f'control is held by {whose}, so it was not released. Ask the '
                                  'person at the keyboard to stop it, or wait for it to end.')
            _a11y_restore(state.get('a11y_before') or {})
            audit('off', by=by, was=state.get('owner'), holder=_holder_pid(state.get('held_by')))
            state = _write({'owner': 'off', 'generation': generation, 'since': stamp(), 'enabled_by': None})
    if mode == 'off':
        signal_servers()
    return state


def _baseline_layers() -> list[str] | None:
    """Namespaces of the surfaces already on screen when control was granted.

    Hyprland cannot say which surface holds the keyboard (#29), so this is the
    next best fact: anything mapped at the moment the human said yes is part of
    the desktop's furniture -- the bar, the background -- and anything that
    appears afterwards is a panel, a launcher or a notification that may have
    taken the keyboard. A snapshot rather than a namespace allowlist, which
    would have to be updated for every plugin ever installed.

    A query that fails returns None and the key is left out, so the check is
    skipped rather than treating every surface as new: "we could not look"
    must not become "everything is suspicious", which would refuse all typing
    for the life of the grant.
    """
    try:
        return sorted({str(one.get('namespace') or '') for one in host.layers()})
    except (RuntimeError, ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError):
        return None


def _chain(pid: int | None = None, depth: int = 3) -> str | None:
    """Names of the nearest ancestors of `pid`, for the audit line. Best effort.

    `comm` only, never argv: a command line can hold anything. Evidence of what
    answered, not proof -- a process on the same account can lie about it.
    """
    names = []
    try:
        pid = pid or os.getpid()
        for _ in range(depth):
            with open(f'/proc/{pid}/status') as fh:
                ppid = int(next(l for l in fh if l.startswith('PPid:')).split()[1])
            if ppid <= 1:
                break
            with open(f'/proc/{ppid}/comm') as fh:
                names.append(fh.read().strip())
            pid = ppid
    except (OSError, ValueError, IndexError, StopIteration):
        pass
    return ' < '.join(names) or None


def _answer(request_id: str, granted: bool, *, via: str = 'cli', key: int | None = None,
            mods: int | None = None, id_given: bool = True) -> dict:
    with locked('control'):
        state = read_state()
        request = state.get('request') or {}
        if state.get('owner') != 'pending' or not request_id or request_id != request.get('id'):
            raise MirrorError('bad_request', 'no request with that id is waiting; ask again')
        generation = int(state.get('generation', 0)) + 1
        if granted:  # before the audit line: a confirm that cannot grant must not read as one (#85)
            baseline = _baseline_layers()
            instance = os.environ.get(host.SIG)  # after the baseline: its hyprctl made this live
            if not instance or not _instance_running(instance):
                # an unstamped grant would outlive any restart
                raise MirrorError('bad_request', 'cannot tell which Hyprland this grant is for; is it running?')
        audit('confirmed' if granted else 'denied', request=request_id, by=request.get('by'),
              holder=_holder_pid(request.get('server')), via=via, key=key, mods=mods,
              pid=os.getpid(), chain=_chain(), id_given=id_given)
        if not granted:
            _a11y_restore(state.get('a11y_before') or {})
            return _write({'owner': 'off', 'generation': generation, 'since': stamp(), 'enabled_by': None})
        # Accessibility is switched on here rather than in set_owner: under #11
        # an agent that merely asks has not been granted anything, and must not
        # turn the bus on before the human has answered.
        granted_state = {'owner': 'agent', 'generation': generation, 'since': stamp(),
                         'enabled_by': 'human-confirmed', 'request_by': request.get('by'),
                         'last_input': now(), 'held_by': request.get('server')}
        granted_state['instance'] = instance
        if baseline is not None:
            granted_state['baseline_layers'] = baseline
        a11y_before = state.get('a11y_before') or _a11y_enable()
        if a11y_before:
            granted_state['a11y_before'] = a11y_before
        return _write(granted_state)


def confirm_request(request_id: str, **answerer) -> dict:
    return _answer(request_id, True, **answerer)


def deny_request(request_id: str, **answerer) -> dict:
    return _answer(request_id, False, **answerer)


def require_agent(generation: int) -> dict:
    state = read_state()
    if state.get('owner') == 'pending':
        raise MirrorError('not_owner', 'a human has been asked; poll status until owner is agent or off')
    if state.get('owner') != 'agent':
        raise MirrorError('not_owner', state.get('why')
                          or 'agent control is off; call control with mode agent to ask the human')
    if now() - state.get('last_input', 0) > IDLE_LIMIT:
        with locked('control'):
            audit('idle', by=state.get('request_by'), holder=_holder_pid(state.get('held_by')))
            _write({'owner': 'off', 'generation': int(state.get('generation', 0)) + 1,
                    'since': stamp(), 'enabled_by': None})
        raise MirrorError('not_owner', f'the grant went unused for {IDLE_LIMIT} seconds; ask again')
    if generation != state.get('generation'):
        raise MirrorError('stale_generation', f"have {state.get('generation')}, want {generation}; observe again")
    if now() - state.get('last_input', 0) > 60:  # ponytail: coarse, so a drag is not a write per batch
        with locked('control'):
            _write({**state, 'last_input': now()})
    return state


def watch() -> None:
    """The moment an agent last looked. The bar shows a mark while this is fresh."""
    (root() / 'watching').write_text(f'{now():.0f}\n')


# -- MCP server registry for the kill switch ---------------------------------

def servers_dir() -> Path:
    path = root() / 'mcp.d'
    path.mkdir(mode=0o700, exist_ok=True)
    return path


SERVER: dict | None = None  # this process's identity while it serves, for #40


def register_server() -> None:
    global SERVER
    pid = os.getpid()
    SERVER = {'pid': pid, 'start': proc_start(pid)}
    atomic_write_json(servers_dir() / f'{pid}.json', dict(SERVER))


def unregister_server() -> None:
    global SERVER
    SERVER = None
    (servers_dir() / f'{os.getpid()}.json').unlink(missing_ok=True)


def signal_servers() -> list[int]:
    signalled = []
    for record in servers_dir().glob('*.json'):
        try:
            data = json.loads(record.read_text())
            pid = int(data['pid'])
            if data.get('start') and data['start'] == proc_start(pid):
                os.kill(pid, signal.SIGUSR1)
                signalled.append(pid)
                continue
        except (OSError, ValueError, KeyError, TypeError):
            pass
        record.unlink(missing_ok=True)  # stale
    return signalled


# -- persistent input helper -------------------------------------------------

def helper_binary() -> str:
    found = os.environ.get('AI_MIRROR_HELPER') or shutil.which('ai-mirror-input')
    if found:
        return found
    if REPO_HELPER.is_file():
        return str(REPO_HELPER)
    raise MirrorError('unavailable', 'ai-mirror-input helper not found (install the flake package or build src/ai_mirror_input)')


class Helper:
    """One ai-mirror-input process. Closing its stdin makes it release everything and exit."""

    def __init__(self):
        self.proc: subprocess.Popen | None = None
        self.origin = (0, 0)
        self.box = None

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def start(self, box=None) -> None:
        if self.running:
            if box is None or self.box == box:
                return
            self.cancel()
            self.stop()
        guard.check('control.Helper.start', 'control.HELPER with a fake helper')
        box = box if box is not None else host.layout_box()
        if not (0 < box[2] < 2**31 and 0 < box[3] < 2**31):
            raise MirrorError('unavailable', 'layout extent is outside the input helper range')
        self.box = box
        self.origin = box[:2]
        env = dict(os.environ, AI_MIRROR_EXTENT_W=str(box[2]), AI_MIRROR_EXTENT_H=str(box[3]))
        proc = subprocess.Popen([helper_binary()], env=env, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                text=True, bufsize=1, close_fds=True)
        ready, _, _ = select.select([proc.stdout], [], [], 15)
        line = proc.stdout.readline().strip() if ready else ''
        if line != 'READY':
            proc.kill()
            raise MirrorError('unavailable', f'input helper not ready: {line[:80]!r}')
        self.proc = proc

    def cmd(self, line: str, timeout: float = 15.0) -> str:
        guard.check('control.Helper.cmd', 'control.HELPER with a fake helper')
        proc = self.proc
        if proc is None:
            raise RuntimeError('helper not started')
        try:
            proc.stdin.write(line + '\n')
            proc.stdin.flush()
            ready, _, _ = select.select([proc.stdout], [], [], timeout)
        except (OSError, ValueError) as exc:
            raise RuntimeError(f'helper write failed: {exc}') from None
        if not ready:
            raise RuntimeError('helper ack timeout')
        ack = proc.stdout.readline().strip()
        if not ack:
            raise RuntimeError('helper exited mid-batch')
        return ack

    def cancel(self) -> None:
        if self.running:
            try:
                self.cmd('C')
            except RuntimeError:
                self.abort()

    def abort(self) -> None:
        """Signal-safe: close stdin; the helper releases held input on EOF and exits."""
        proc = self.proc
        if proc is not None and proc.stdin and not proc.stdin.closed:
            try:
                proc.stdin.close()
            except (OSError, ValueError):
                pass

    def stop(self) -> None:
        self.abort()
        if self.proc is not None:
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None


HELPER = Helper()


def _require_focus(window: str) -> None:
    """Refuse unless the focused window is exactly the one the caller named.

    Refuses with `wrong_target`, not `stale_generation` (#31): nothing has been
    revoked and no generation has moved. The caller should observe and aim at
    the window it meant, which is a different response from "you no longer have
    control", and an agent told the latter stops instead.

    Positive by construction: one value proceeds. An empty workspace, a window
    that closed, a different window and a query that could not be answered all
    arrive here as "not that address", so nothing depends on knowing which of
    them Hyprland produces. The reason is chosen AFTER the refusal, never as
    part of deciding it -- that ordering is what keeps "we could not tell" from
    quietly becoming "nothing is wrong".
    """
    try:
        focused = host.focused_address()
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as exc:
        raise MirrorError('unavailable', f'could not read which window has focus: {exc}') from None
    if focused != window:
        raise MirrorError('wrong_target',
                          f'focus is {focused or "no window"}, not {window}; input was NOT sent. '
                          'Observe again and target the window you mean.')
    _refuse_new_surfaces(window)


KEYBOARD_LEVEL = 2  # top and overlay; a surface below cannot take the keyboard from a window
DEPARTED_CAP = 32   # a message aid, not a ledger


def _forget_departed(departed: list, gone) -> list:
    """The namespaces that were part of the desktop when control was granted and are not now.

    Kept so a refusal can tell a caller which shape it is looking at: a surface
    that appeared out of nowhere, or one that was furniture, went, and came
    back (#39). The second is the more suspicious of the two and reads
    differently. Capped, oldest first, because it exists to word a sentence.
    """
    kept = [name for name in departed if name not in gone]
    return (kept + sorted(gone))[-DEPARTED_CAP:]


def _closed_since_grant(generation) -> set:
    from . import events  # here, not at the top: events imports control
    return events.RECORDER.closed_layers(generation)


def _furniture(mapped: list[dict]) -> tuple[list[str], list[str]] | None:
    """The shell's own surfaces: those mapped continuously since control was granted.

    Returns `(still, departed)`: the baseline namespaces still mapped, and the
    ones seen to leave (#39). `None` when the grant has no baseline to compare
    against. Presence at the instant of the grant is not enough (#39) -- the
    dialog the person clicked to confirm is itself a surface, and so is any
    notification that happened to be up, and treating either as furniture for
    the life of the grant exempts exactly what the guards exist to refuse.
    Anything that has left is dropped from the baseline for good. Departures
    also come from the MCP server's event record (#97), which can only add to them.
    """
    state = read_state()
    baseline = state.get('baseline_layers')
    if baseline is None:
        return None  # granted before this check existed; nothing to compare against
    # Every level, not just KEYBOARD_LEVEL and above: omarchy-background sits at
    # 0, and dropping it for being below the threshold this refusal uses would
    # make the wallpaper "new" on the first check and refuse everything after.
    present = {str(one.get('namespace') or '') for one in mapped}
    closed = _closed_since_grant(state.get('generation'))
    still = [name for name in baseline if name in present and name not in closed]
    departed = state.get('baseline_departed') or []
    if len(still) != len(baseline):
        gone = set(baseline) - set(still)
        departed = _forget_departed(departed, gone)
        with locked('control'):
            # Re-read inside the lock: a grant can end between the read above
            # and here, and writing then would resurrect a dead grant's state.
            fresh = read_state()
            if fresh.get('generation') == state.get('generation'):
                _write({**fresh, 'baseline_layers': still, 'baseline_departed': departed})
    return still, departed


def _refuse_new_surfaces(window: str) -> None:
    """Refuse a window-addressed keystroke while a surface mapped since the grant is up.

    The focused window is not the whole answer to "where will this land": an
    overlay above it can hold the keyboard while Hyprland still reports the
    window as focused, and then the keystroke goes somewhere the result names
    wrongly (#29). Nothing can be queried to settle it, so the honest move is
    to refuse and say which surface is in the way -- the caller can wait for it
    to go, or address it directly.

    Surfaces that have been mapped continuously since control was granted are
    not in the way (see `_furniture`): they are the shell the desktop always
    has up.
    """
    try:
        mapped = host.layers()
    except (RuntimeError, ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError):
        return  # a failed query is not evidence of a surface; _require_focus already passed
    furniture = _furniture(mapped)
    if furniture is None:
        return
    still, departed = furniture
    new = [one for one in mapped
           if one.get('level', 0) >= KEYBOARD_LEVEL and str(one.get('namespace') or '') not in still]
    if new:
        # Two shapes, and the second is the more suspicious: something that was
        # part of the desktop when control was granted, went, and is back (#39).
        returned = [one for one in new if str(one.get('namespace') or '') in departed]
        appeared = [one for one in new if one not in returned]
        def _names(surfaces):
            return ', '.join(f'{one["namespace"] or "?"} ({one["address"]})' for one in surfaces)
        parts = []
        if appeared:
            parts.append(f'{_names(appeared)} opened since control was granted')
        if returned:
            parts.append(f'{_names(returned)} went away and came back since control was granted, '
                         'so it no longer counts as part of the desktop')
        may = 'It may hold the keyboard' if len(new) == 1 else 'Any of them may hold the keyboard'
        go = 'Wait for it to go' if len(new) == 1 else 'Wait for them to go'
        raise MirrorError('wrong_target',
                          f'{"; ".join(parts)}. {may}, so input for window {window} was NOT sent. '
                          f'{go}, or pass an address above as the window to type into it.')


def _require_layer(layer: dict, layers: list[dict]) -> str | None:
    """Refuse unless the named layer surface is the topmost thing on screen.

    Hyprland does not say which layer holds the keyboard (measured again on
    0.56.0: `layers -j` carries `address, alpha, h, namespace, pid, w, x, y`
    and nothing else), and `activewindow` keeps naming the window underneath
    an overlay that has taken the keyboard. #26 therefore also demanded that
    no window have focus -- and that never holds for a quickshell overlay, so
    the supported way to type into a panel could not succeed while the
    unsupported one (addressing the window) worked by accident (#29).

    What is left is the condition Hyprland can actually answer: no other
    surface is mapped at this one's level or above, on any monitor, so a
    surface that takes the keyboard from the top can only be this one. A
    window that still holds focus is no longer a refusal -- it is returned,
    so the result can name it as where these keys land if the surface does
    not take them. Delivered is still not accepted.

    Same-level furniture (#39's definition, see `_furniture`) is not a rival:
    it is the shell's own always-mapped surface, such as the notification host,
    and cannot be a newcomer that took the keyboard. Furniture above still is
    one (#83).
    """
    try:
        focused = host.focused_address()
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as exc:
        raise MirrorError('unavailable', f'could not read which window has focus: {exc}') from None
    furniture = _furniture(layers)
    rivals = [other for other in layers
              if other['address'] != layer['address']
              and (other['level'] > layer['level']
                   or (other['level'] == layer['level']
                       and (furniture is None
                            or str(other.get('namespace') or '') not in furniture[0])))]
    if rivals:
        names = ', '.join(f'{r["namespace"] or "?"} ({r["address"]})' for r in rivals)
        raise MirrorError('wrong_target',
                          f'another surface is open at the same level or above: {names}; '
                          f'cannot tell which has the keyboard, so input was NOT sent. '
                          'Close it, or wait for it to go, and observe again.')
    return focused


def _require_target(window: str) -> dict | None:
    """Refuse unless `window` -- a window's address or a layer surface's -- has the keyboard.

    A mapped layer surface goes through _require_layer. Everything else goes
    through #24's _require_focus exactly as before, which is already positive:
    an address that is not a mapped window cannot be the focused one.

    A layer query that fails falls through to _require_focus too, and that is
    not failing open: if the target really was a surface, focus is "no
    window", which is not its address, and the keystroke is refused. Returns
    the layer, when it is one, so the result can name it.
    """
    try:
        layers = host.layers()
    except (RuntimeError, ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError):
        layers = []
    for layer in layers:
        if layer['address'] == window:
            focused = _require_layer(layer, layers)
            return dict(layer, focused_window=focused)
    _require_focus(window)
    return None


def _target_gone(window: str) -> bool:
    """True only if `window` is in neither the layer list nor the window list.

    "Could not ask" is not "gone": read errors propagate and the caller refuses.
    """
    if any(layer['address'] == window for layer in host.layers()):
        return False
    return not any(w['address'] == window for w in host.windows())


def _partial(exc: MirrorError, delivered: int, lines: list[str],
             owners: list[int] | None) -> MirrorError:
    """Restate a mid-batch refusal in terms of what already landed (#30).

    The recheck runs before every line, so a refusal on line N arrives after
    N-1 lines have been delivered. Saying "input was NOT sent" of the call is
    then false, and false in the direction that makes a caller retry -- and
    type a second time into a desktop that already has the first copy.

    Nothing is delivered on a refusal at line 0, so the original wording (and
    its code) is kept for that case, which is the common one.
    """
    if delivered == 0:
        return exc
    details = {'delivered': delivered, 'of': len(lines)}
    prefix = f'partial: {delivered} of {len(lines)} lines delivered'
    if owners:
        done = owners[delivered - 1] + (1 if delivered >= len(owners) or owners[delivered] != owners[delivered - 1] else 0)
        total = owners[-1] + 1
        details |= {'actions_completed': done, 'actions_total': total}
        prefix += f' (actions 1-{done} of {total} completed)' if done else f' (no action completed of {total})'
    reason = str(exc).split(': ', 1)[-1].split('; input was NOT sent')[0].rstrip('. ')
    return MirrorError(exc.code, f'{prefix}, then {reason}. The rest was not sent '
                       'and held keys were released.', details | exc.details)


def _on_output(x, y, outputs):
    return any(m['x'] <= x < m['x'] + m['w'] and m['y'] <= y < m['y'] + m['h'] for m in outputs)


def _live_pointer_layout():
    try:
        return host.pointer_layout()
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        raise MirrorError('unavailable', 'could not check the current pointer layout') from exc


def _frame_target(frame, x, y):
    if frame is None:
        return
    try:
        current = _window_capture(frame['window'])
        layers = host.layers()
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        raise MirrorError('wrong_target', 'window frame target is unavailable; capture the output again') from exc
    if current['view_only'] or any(current[key] != frame[key] for key in ('stable_id', 'region', 'output')):
        raise MirrorError('wrong_target', 'window frame target moved or is covered; capture the output again')
    wx, wy, width, height = current['region']
    if not (wx <= x < wx + width and wy <= y < wy + height):
        raise MirrorError('wrong_target', 'pointer is outside the window frame')
    for layer in layers:
        if layer['level'] < KEYBOARD_LEVEL or layer['namespace'] == 'omarchy-ai-mirror-frame':
            continue
        rect = layer.get('rect', [])
        if len(rect) != 4 or any(type(v) is not int for v in rect):
            raise MirrorError('wrong_target', 'a layer may cover the window frame; capture the output again')
        lx, ly, lw, lh = rect
        if lx <= x < lx + lw and ly <= y < ly + lh:
            raise MirrorError('wrong_target', 'a layer covers the window frame; capture the output again')


def run_batch(lines: list[str], generation: int, helper: Helper = HELPER,
              window: str | None = None, owners: list[int] | None = None,
              frame: dict | None = None) -> dict:
    """Run encoded input; recheck ownership and focus before every line, release on any failure.

    `window` follows `helper` rather than preceding it because callers already
    pass the helper positionally. `owners` (from `encode(..., with_owners=True)`)
    lets a refusal say how far the batch got in actions, not just in lines.
    """
    require_agent(generation)
    pointer = any(line.startswith(('M ', 'B ', 'S ')) for line in lines)
    try:
        layout = _live_pointer_layout() if pointer else None
    except MirrorError:
        helper.cancel()
        raise
    target = frame.get('_target') if pointer and frame else None
    if layout is not None and frame and frame.get('_layout') != layout:
        helper.cancel()
        raise MirrorError('stale_frame', 'desktop layout changed; take a fresh screenshot')
    box = host.layout_box(layout[1]) if layout is not None else None
    if layout is not None:
        for line in lines:
            if line.startswith('M '):
                x, y = map(int, line[2:].split())
                if not _on_output(x, y, layout[1]):
                    helper.cancel()
                    raise MirrorError('invalid', 'pointer point is outside all active outputs')
    if box is None:
        helper.start()
    else:
        helper.start(box)
    ox, oy = box[:2] if box else helper.origin
    buttons = set()
    surface = None
    delivered = 0
    pressed, action, closed = set(), None, False
    for line in lines:
        state = read_state()
        if state.get('owner') != 'agent' or state.get('generation') != generation:
            helper.cancel()
            raise _partial(MirrorError('stale_generation', 'control changed during the batch'),
                           delivered, lines, owners)
        if window is not None:
            # Per line, for the same reason ownership is: a batch is not atomic
            # and the desktop moves underneath one.
            owner = owners[delivered] if owners and delivered < len(owners) else None
            if owner != action:
                pressed, action = set(), owner
            try:
                surface = _require_target(window)
            except MirrorError as exc:
                head, _, edge = line.rpartition(' ')
                rescued = False
                if (exc.code == 'wrong_target' and owners is not None and edge == '0'
                        and line[:2] in ('K ', 'B ') and head in pressed):
                    try:
                        rescued = _target_gone(window)
                    except Exception:  # noqa: BLE001 - any failure to look refuses, and still sends C
                        rescued = False
                if not rescued:
                    helper.cancel()
                    raise _partial(exc, delivered, lines, owners) from None
                closed = True
        if line.startswith(('M ', 'B ', 'S ')):
            try:
                if _live_pointer_layout() != layout:
                    raise MirrorError('stale_frame', 'desktop layout changed during the batch')
                if line.startswith('M '):
                    x, y = map(int, line[2:].split())
                    if not buttons:
                        _frame_target(target, x, y)
                    line = f'M {x - ox} {y - oy}'
                elif target and (line.startswith('S ') or line.endswith(' 1')):
                    # A coordinate-free action must check where the pointer is now.
                    _frame_target(target, *host.cursor_position())
            except (MirrorError, OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError) as exc:
                helper.cancel()
                failure = exc if isinstance(exc, MirrorError) else MirrorError('unavailable', 'could not check the pointer target')
                raise _partial(failure, delivered, lines, owners) from None
        try:
            ack = helper.cmd(line)
        except RuntimeError as exc:
            helper.cancel()
            code = 'stale_generation' if read_state().get('generation') != generation else 'unavailable'
            raise _partial(MirrorError(code, str(exc)), delivered, lines, owners) from None
        if ack != 'OK':
            helper.cancel()
            raise _partial(MirrorError('unavailable', f'helper {ack[:80]!r}'),
                           delivered, lines, owners)
        if line[:2] in ('K ', 'B '):
            head, _, edge = line.rpartition(' ')
            (pressed.add if edge == '1' else pressed.discard)(head)
            if line.startswith('B '):
                (buttons.add if edge == '1' else buttons.discard)(head)
        delivered += 1
    result = {'ok': True, 'acked': len(lines), 'generation': generation}
    if window is not None:
        result['window'] = window
        if closed:
            result['closed'] = True
            result['note'] = (f'keys pressed in {window}, which then closed; the matching key-up '
                              'was sent after it closed, to whatever has focus now. Application '
                              'acceptance and task completion are NOT verified -- observe before '
                              'reporting the outcome.')
            return result
        # Delivered is not accepted, and accepted is not done. The helper acked
        # the keystrokes; whether the application took them, and whether the
        # task happened, are things only a fresh observation can say.
        if surface:
            where = f'surface {surface["namespace"]} ({window}), the topmost surface on screen'
            if surface.get('focused_window'):
                where += (f'; window {surface["focused_window"]} still holds focus, so if that '
                          'surface does not take the keyboard these keys landed in that window')
        else:
            where = f'{window}, which still had focus'
        result['note'] = (f'delivered to {where}. Application acceptance and task '
                          'completion are NOT verified -- observe before reporting the outcome.')
    return result


# -- capture -----------------------------------------------------------------

def _window_capture(window):
    wins = host.windows()
    win = next((w for w in wins if w.get('address') == window), None)
    stable = str(win.get('stableId', '')) if win else ''
    if not win or not re.fullmatch('[0-9a-f]+', stable):
        raise MirrorError('invalid', f'no window {window!r} with a usable stableId')
    category = privacy.kind(win.get('class', ''), win.get('title', ''))
    if category:
        raise MirrorError('sensitive', f'window is {category}; not captured')
    (x, y), (width, height) = win['at'], win['size']
    name = next((m['name'] for m in host.monitors() if m.get('id') == win.get('monitor')), None)
    visible = host.visible_workspaces()
    on_screen = str(win.get('workspace')) in visible
    covered = bool(privacy.covering((x, y, width, height),
                                    [w for w in wins if w['address'] != window], visible))
    note = ('workspace is not visible; this is a view, not a target for input' if not on_screen else
            'another window overlaps this one; this is a view, not a target for input' if covered else
            'window is visible and clear')
    return {'stable_id': stable, 'window': window, 'region': [x, y, width, height], 'output': name,
            'visible': on_screen, 'view_only': not on_screen or covered, 'note': note}


def screenshot(dest: Path, output: str | None = None, region=None, max_size=None, window=None,
               track_layout: bool = False) -> dict:
    """Capture global layout pixels with grim, or one window; return frame metadata."""
    extra, target = {}, []
    layout = _live_pointer_layout() if track_layout else None
    if window is not None:
        if output is not None or region is not None:
            raise ValueError('window cannot be combined with output or region')
        prepared = _window_capture(window)
        x, y, width, height = prepared['region']
        name = prepared['output']
        extra = {k: prepared[k] for k in ('window', 'visible', 'view_only', 'note')}
        target = ['-T', prepared['stable_id']]
    elif region is not None:
        if not isinstance(region, list) or len(region) != 4 or any(type(v) is not int for v in region):
            raise ValueError('region must be [x, y, width, height] in layout pixels')
        if region[2] <= 0 or region[3] <= 0:
            raise ValueError('region width and height must be positive')
        x, y, width, height = region
        name = output
    elif output == 'all':
        x, y, width, height = host.layout_box()
        name = 'all'
    else:
        monitor = host.monitor(output)
        x, y, width, height, name = monitor['x'], monitor['y'], monitor['w'], monitor['h'], monitor['name']
    # Before grim, not after: every agent-visible frame comes through here,
    # including the one mcp.py base64s. ocr.read captures with its own grim and
    # makes this same check; change both together. The code is its own, so an agent can tell a
    # refusal that will never succeed from a capture that merely failed.
    refusal = None if window is not None else privacy.refuse(
        (x, y, width, height), host.windows(), host.visible_workspaces())
    if refusal:
        raise MirrorError('sensitive', refusal)
    options = target or ['-g', f'{x},{y} {width}x{height}']
    scale = 1.0
    if max_size is not None:
        if type(max_size) is not int or not 320 <= max_size <= 3840:
            raise ValueError('max_size must be 320–3840')
        scale = min(1.0, max_size / max(width, height))
        options += ['-s', str(scale)]
    dest.parent.mkdir(parents=True, exist_ok=True)
    state = read_state()
    result = subprocess.run(['grim', *options, str(dest)], capture_output=True, text=True, timeout=30,
                            stdin=subprocess.DEVNULL)
    if result.returncode:
        raise MirrorError('unavailable', f'grim failed: {result.stderr.strip()[:300]}')
    if track_layout:
        try:
            if ((window is not None and _window_capture(window) != prepared)
                    or _live_pointer_layout() != layout):
                raise MirrorError('stale_frame', 'desktop layout or window changed during capture')
        except Exception:
            dest.unlink(missing_ok=True)
            raise
        extra['_layout'] = layout
        if window is not None:
            extra['_target'] = prepared
    with dest.open('rb') as png:
        image_width, image_height = struct.unpack('>II', png.read(24)[16:24])
    return {'path': str(dest), 'generation': state.get('generation', 0), 'owner': state.get('owner', 'off'),
            'width': image_width, 'height': image_height, 'region': [x, y, width, height],
            'output': name, 'scale': scale, **extra}


def _grim_stdout(stable, scale):
    guard.check('grim stdout capture', 'control._grim_stdout')
    return subprocess.Popen(['grim', '-T', stable, '-s', str(scale), '-'],
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)


def _read_png(process):
    deadline = time.monotonic() + 5
    limit = 8 * 1024 * 1024
    data = bytearray()
    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([process.stdout], [], [], remaining)[0]:
                raise MirrorError('unavailable', 'grim capture timed out')
            chunk = os.read(process.stdout.fileno(), min(65536, limit + 1 - len(data)))
            if not chunk:
                break
            data.extend(chunk)
            if len(data) > limit:
                raise MirrorError('unavailable', 'grim capture exceeds 8 MiB')
        try:
            code = process.wait(timeout=max(0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired as exc:
            raise MirrorError('unavailable', 'grim capture timed out') from exc
        if code:
            raise MirrorError('unavailable', 'grim capture failed')
        return bytes(data)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        process.stdout.close()


def comparison_capture(window: str, max_size: int = 1280) -> tuple[dict, bytes]:
    if not window or type(window) is not str:
        raise ValueError('compare needs a nonempty window')
    if type(max_size) is not int or not 320 <= max_size <= 1280:
        raise ValueError('comparison max_size must be 320–1280')
    layout = _live_pointer_layout()
    before = _window_capture(window)
    _, _, width, height = before['region']
    scale = min(1.0, max_size / max(width, height))
    png = _read_png(_grim_stdout(before['stable_id'], scale))
    after = _window_capture(window)
    if after != before or _live_pointer_layout() != layout:
        raise MirrorError('unavailable', 'window changed during capture')
    if len(png) < 33 or png[:16] != b'\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR':
        raise MirrorError('unavailable', 'grim returned an invalid PNG header')
    image_width, image_height = struct.unpack('>II', png[16:24])
    if not 0 < image_width <= max_size or not 0 < image_height <= max_size:
        raise MirrorError('unavailable', 'grim returned invalid PNG dimensions')
    return {**before, '_target': before, '_layout': layout, 'width': image_width,
            'height': image_height, 'scale': scale}, png
