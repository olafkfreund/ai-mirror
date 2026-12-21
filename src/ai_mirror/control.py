"""Host control state, the persistent input helper, and screen capture.

One state file decides whether an agent may drive the desktop. Every change
bumps `generation`, so input observed under an older grant is refused. The
kill switch and grant watchdog publish revocation before signaling the CLI or
MCP processes with live input helpers for that grant. Closing the helper's
stdin releases its held keys and buttons.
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
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from . import guard, host, image, privacy



def _switched(old, new):
    read_state()
    HELPER.stop()  # its Wayland connection is to the dead compositor and still answers OK
    _audit_transition('instance-changed', **{'from': old, 'to': new})


host.on_switch = _switched

REPO_HELPER = Path(__file__).resolve().parents[2] / 'build/ai-mirror-input'
REMOTE_POLICY = 'remote-policy'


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


_LOCKS = threading.local()


@contextmanager
def locked(name: str):
    held = vars(_LOCKS).setdefault('held', set())
    if name in held:
        yield
        return
    with open(root() / f'{name}.lock', 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        held.add(name)
        try:
            yield
        finally:
            held.discard(name)


OBSERVATION_ACTIVE_MODES = ('normal', 'grant-only')
OBSERVATION_MODES = (*OBSERVATION_ACTIVE_MODES, 'paused')


def read_observation_policy() -> dict:
    """The local preference is independent of the grant and defaults to normal on upgrade."""
    try:
        stored = json.loads((root() / 'observation.json').read_text())
    except FileNotFoundError:
        return {'mode': 'normal', 'revision': 0, 'resume_mode': 'normal'}
    except (OSError, ValueError):
        stored = {}
    if isinstance(stored, dict):
        mode, revision, resume = (stored.get(key) for key in ('mode', 'revision', 'resume_mode'))
        has_highlight = 'highlight' in stored
        highlight = stored.get('highlight')
        if (mode in OBSERVATION_MODES and type(revision) is int and revision > 0
                and resume in OBSERVATION_ACTIVE_MODES and (mode == 'paused' or mode == resume)
                and (not has_highlight or isinstance(highlight, bool))):
            policy = {'mode': mode, 'revision': revision, 'resume_mode': resume}
            if has_highlight:
                policy['highlight'] = highlight
            return policy
    return {'mode': 'paused', 'revision': None, 'resume_mode': None}


def set_observation_policy(mode: str | None = None, *, highlight: bool | None = None) -> dict:
    if mode is not None and mode not in (*OBSERVATION_MODES, 'resume'):
        raise ValueError('observation mode must be normal, grant-only, paused, or resume')
    if highlight is not None and not isinstance(highlight, bool):
        raise ValueError('highlight must be true or false')
    if mode is None and highlight is None:
        return read_observation_policy()
    with locked('control'):
        previous = read_observation_policy()
        resume = previous['resume_mode']
        if mode is None:
            if resume is None:
                raise MirrorError('invalid', 'observations are paused; choose normal or grant-only to repair the policy')
            mode = previous['mode']
        elif mode == 'resume':
            if resume is None:
                raise MirrorError('invalid', 'the prior observation mode is unreadable; choose normal or grant-only')
            mode = resume
        elif mode == 'paused' and resume is None:
            raise MirrorError('invalid', 'observations are paused; choose normal or grant-only to repair the policy')
        revision = previous['revision']
        if revision is None:
            # Repair must not reuse a revision from an observation in flight.
            revision = time.monotonic_ns()
        policy = {'mode': mode, 'revision': revision + 1,
                  'resume_mode': resume if mode == 'paused' else mode}
        if highlight is not None:
            policy['highlight'] = highlight
        elif 'highlight' in previous:
            policy['highlight'] = previous['highlight']
        atomic_write_json(root() / 'observation.json', policy)
    return policy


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
    """Wall time for the bar and pending request timestamps."""
    return time.time()


def monotonic() -> float:
    return time.monotonic()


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


def _a11y_setup(generation: int) -> dict:
    """Save properties before the first write so even partial setup can be restored."""
    from . import a11y
    before = {}
    for prop in a11y.A11Y_PROPS:
        try:
            value = a11y.bus_property(prop)
            if value is False:
                before[prop] = value
        except MirrorError:
            pass
    if before:
        atomic_write_json(root() / 'a11y-restore.json', {'generation': generation, 'before': before})
    for prop in before:
        try:
            a11y.set_bus_property(prop, True)
        except MirrorError:
            pass
    return before


def _a11y_restore(before: dict) -> None:
    """Put back only what we switched on, so a human's screen reader stays on."""
    from . import a11y
    for prop in a11y.A11Y_PROPS:
        if before.get(prop) is False:
            try:
                a11y.set_bus_property(prop, False)
            except MirrorError:
                pass


def _cleanup_a11y(generation: int | None = None, legacy: dict | None = None) -> None:
    with locked('a11y'):
        path = root() / 'a11y-restore.json'
        try:
            record = json.loads(path.read_text())
        except (OSError, ValueError):
            record = {}
        state = _load()
        # A confirmation holds the a11y lock until it publishes or rolls back.
        # A delayed cleanup must never put back the settings of a new grant.
        if state.get('owner') in ('agent', 'handoff'):
            return
        if generation is not None and record and record.get('generation') != generation:
            return
        _a11y_restore(record.get('before') or legacy or {})
        path.unlink(missing_ok=True)


def _audit_transition(event: str, **fields) -> None:
    try:
        audit(event, **fields)
    except OSError:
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
        if proc_start(pid) is None:
            return False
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


def _holder(state: dict):
    return (state.get('request') or {}).get('server') if state.get('owner') == 'pending' else state.get('held_by')


def _holder_pid(holder):
    return holder.get('pid') if isinstance(holder, dict) else None


def _holder_running(holder) -> bool:
    pid = _holder_pid(holder)
    return (type(pid) is int and pid > 0 and holder.get('start') is not None
            and proc_start(pid) == holder['start'])


def _key(state: dict) -> tuple:
    return (state.get('owner'), state.get('generation'), state.get('instance'), _holder(state),
            state.get('request'))


def _ended(state: dict) -> tuple[str, str] | None:
    owner, instance = state.get('owner'), state.get('instance')
    if owner not in ('agent', 'pending', 'handoff'):
        return None
    if instance and not _instance_running(instance):
        return 'instance-changed-revoke', RESTARTED
    if _lapsed(state):
        return 'expired', LAPSED
    holder = _holder(state)
    if holder is not None and not _holder_running(holder):
        return 'holder-exited', 'the requesting MCP server exited; ask again'
    if owner == 'handoff':
        until = (state.get('handoff') or {}).get('until')
        if holder is None or not instance or type(until) not in (int, float) or not monotonic() < until:
            return 'expired', 'the handoff has ended; ask again'
    if owner == 'agent':
        deadline = state.get('idle_deadline')
        if 'held_by' not in state or not instance or type(deadline) not in (int, float):
            return 'legacy', 'this grant must be renewed; ask again'
        if monotonic() >= deadline:
            return 'idle', f'the grant went unused for {IDLE_LIMIT} seconds; ask again'
    return None


def _carry_arming(state: dict, replacement: dict) -> None:
    armed = state.get('armed_instance')
    instance = replacement.get('instance')
    if isinstance(armed, str) and armed and (instance == armed or instance is None and _instance_running(armed)):
        replacement['armed_instance'] = armed


def _revoke_locked(state: dict, expected: dict | None = None, why: str | None = None, *,
                   disarm: bool = False) -> dict:
    if expected is not None and _key(state) != _key(expected):
        return state
    off = {'owner': 'off', 'generation': int(state.get('generation', 0)) + 1,
           'since': stamp(), 'enabled_by': None}
    if why:
        off['why'] = why
    if not disarm:
        _carry_arming(state, off)
    _write(off)
    signal_helpers(state)
    return off


def _finish_revocation(state: dict, event: str, **fields) -> None:
    request = state.get('request') or {}
    _audit_transition(event, holder=_holder_pid(_holder(state)), request=request.get('id'), **fields)
    generation = state.get('generation')
    owner = state.get('owner')
    expected = state.get('grant_generation')
    if expected is None:
        expected = (generation + 1 if owner == 'pending' else generation) if owner in ('agent', 'pending') else None
    try:
        _cleanup_a11y(expected, state.get('a11y_before'))
    except OSError:
        pass


def _effective_locked(state: dict) -> tuple[dict, tuple | None]:
    ended = _ended(state)
    if ended is None:
        return state, None
    event, reason = ended
    return _revoke_locked(state, expected=state, why=reason), (state, event)


def read_state() -> dict:
    """Publish expiry or session loss before returning the effective state."""
    with locked('control'):
        state, cleanup = _effective_locked(_load())
    if cleanup:
        _finish_revocation(*cleanup)
    return state


def holds_grant(state: dict, *, mcp: bool | None = None) -> bool:
    """The calling transport's own live grant, without refreshing inactivity."""
    if (state.get('owner') != 'agent' or state.get('instance') != os.environ.get(host.SIG)
            or _ended(state)):
        return False
    if mcp is None:
        mcp = SERVER is not None
    holder = _holder(state)
    return (SERVER is not None and holder == SERVER) if mcp else (SERVER is None and holder is None)


def note_preview(window, generation, *, pid=None):
    from . import mask

    before = _load()
    if before.get('generation') != generation or not holds_grant(before):
        return
    vetted_at = now()
    try:
        rows = host.windows()
    except (MirrorError, *_IPC_ERRORS):
        return
    if window is not None:
        matches = [row for row in rows if row.get('address') == window]
    else:
        matches = [row for row in rows if type(pid) is int and pid > 0 and row.get('pid') == pid]
    if len(matches) != 1:
        return
    row = matches[0]
    address = row['address']
    # Runs on the request thread (libatspi is not thread-safe), so a typing stream skips the
    # password walk for an unchanged window vetted under 2 s ago; the overlay treats 5 s as fresh.
    last = before.get('preview') or {}
    if ((last.get('address'), last.get('title'), last.get('class')) == (address, row.get('title'), row.get('class'))
            and 0 <= vetted_at - last.get('vetted_at', 0) < 2):
        return
    verdict = 'private'
    if not privacy.of(row):
        verdict = 'unknown'
        try:
            x, y = row['at']
            width, height = row['size']
            rect = (x, y, width, height)
            if all(type(v) is int for v in rect) and width > 0 and height > 0:
                boxes, status = mask.password_boxes(rect, windows=rows, window=address, require_window=True)
                if status == 'none' and not boxes:
                    verdict = 'none'
                elif status == 'hidden' or (boxes and status == 'none'):
                    verdict = 'password'
        except (MirrorError, *_IPC_ERRORS):
            pass
    preview = {'address': address, 'title': row.get('title'), 'class': row.get('class'),
               'mask': verdict, 'vetted_at': vetted_at}
    with locked('control'):
        state = _load()
        if (_key(state) == _key(before) and holds_grant(state)
                and state.get('preview', {}).get('vetted_at', 0) <= vetted_at):
            _write(state | {'preview': preview})


def release_if_held(server: dict | None, generation: int | None = None) -> bool:
    """An exiting server can end only its matching grant or request."""
    if server is None:
        return False
    with locked('control'):
        state = _load()
        if (_holder(state) != server or state.get('owner') not in ('agent', 'pending', 'handoff')
                or generation is not None and state.get('generation') != generation):
            return False
        _revoke_locked(state, expected=state)
    _finish_revocation(state, 'off', by='agent', was=state['owner'])
    return True


def unattended_enabled(policy_path: Path) -> bool:
    try:
        return policy_path.is_file()
    except OSError:
        return False


def arm_unattended(instance: str, policy_path: Path) -> dict:
    """Arm a resolved instance from the trusted owner entry point."""
    with locked('control'):
        if not unattended_enabled(policy_path) or not instance or not _instance_running(instance):
            raise MirrorError('remote_policy', 'unattended control needs an enabled policy and a live Hyprland instance')
        return _write({**_load(), 'armed_instance': instance})


def _check_unattended(state: dict, unattended: tuple[Path, str]) -> None:
    policy_path, instance = unattended
    if not unattended_enabled(policy_path):
        raise MirrorError('remote_policy', 'unattended control is disabled')
    if not _holder_running(SERVER):
        raise MirrorError('remote_policy', 'unattended control requires a registered MCP server')
    if (not instance or state.get('armed_instance') != instance or instance != os.environ.get(host.SIG)
            or not _instance_running(instance)):
        raise MirrorError('remote_policy', 'unattended control is not armed for this live Hyprland instance')


def resume_handoff(handoff_id: str) -> dict:
    cleanup = None
    try:
        with locked('control'):
            state, cleanup = _effective_locked(_load())
            if (state.get('owner') != 'handoff' or not handoff_id or state['handoff']['id'] != handoff_id
                    or state.get('instance') != os.environ.get(host.SIG)):
                raise MirrorError('stale_generation', 'this handoff is no longer current')
            del state['handoff']
            return _write(state | {'owner': 'agent', 'generation': state['generation'] + 1,
                                   'idle_deadline': monotonic() + IDLE_LIMIT})
    finally:
        if cleanup:
            _finish_revocation(*cleanup)


def set_owner(mode: str, by: str, *, reason: str = '', limit: int = 120, unattended: tuple[Path, str] | None = None) -> dict:
    """Request control, optionally using the dedicated server's policy path and launch signature."""
    if mode == 'handoff':
        if by != 'agent':
            raise MirrorError('not_owner', 'only the agent holding control can request a handoff')
        if type(reason) is not str or len(reason) > 120 or type(limit) is not int or not 30 <= limit <= 300:
            raise MirrorError('invalid', 'handoff needs a reason of at most 120 characters and a limit of 30–300 seconds')
        with locked('control'):
            old = _load()
            if not holds_grant(old, mcp=True):
                raise MirrorError('not_owner', 'handoff requires this server to hold control')
            if old.get('enabled_by') == REMOTE_POLICY or not old.get('grant_id'):
                raise MirrorError('invalid', 'handoff needs a fresh human-confirmed grant')
            handoff = {'id': secrets.token_hex(8), 'reason': reason, 'until': monotonic() + limit}
            old.pop('preview', None)
            state = _write(old | {'owner': 'handoff', 'generation': old['generation'] + 1, 'handoff': handoff})
        signal_helpers(old, helpers_only=True)
        if HELPER.generation == old['generation']:
            HELPER.cancel()
        return state
    if mode not in ('agent', 'off') or by not in ('agent', 'human'):
        raise ValueError('mode must be agent or off')
    if mode == 'off':
        unattended = None
    if unattended is not None and by != 'agent':
        raise MirrorError('remote_policy', 'unattended control requires an agent request')
    cleanup = None
    with locked('control'):
        old = _load()
        if mode == 'off' and by == 'human':
            state = _revoke_locked(old, disarm=True)
            cleanup = (old, 'off')
        else:
            if unattended is not None:
                _check_unattended(old, unattended)
            state, cleanup = _effective_locked(old)
            active = state.get('owner') in ('agent', 'pending', 'handoff')
            if mode == 'agent':
                if (unattended is None and state.get('owner') == 'pending' and _holder(state) == SERVER
                        and 'authorization' not in state['request']):
                    return state
                if active:
                    raise MirrorError('not_owner', 'control is already held or a human answer is pending')
                request = {'id': secrets.token_hex(8), 'by': by, 'since': stamp(),
                           'expires': now() + REQUEST_TTL, 'server': SERVER}
                pending = {'owner': 'pending', 'generation': int(state.get('generation', 0)) + 1,
                           'since': stamp(), 'enabled_by': None, 'request': request}
                instance = os.environ.get(host.SIG)
                if unattended is not None:
                    request['authorization'] = REMOTE_POLICY
                    pending['instance'] = unattended[1]
                elif instance and _instance_running(instance):
                    pending['instance'] = instance
                _carry_arming(state, pending)
                state = _write(pending)
            elif active:
                holder = _holder(state)
                if holder != SERVER:
                    raise MirrorError('not_owner', 'control is held by another agent; ask the person at the keyboard to stop it')
                state = _revoke_locked(old, expected=old)
                cleanup = (old, 'off')
    if cleanup:
        prior, event = cleanup
        _finish_revocation(prior, event, by=by, was=prior.get('owner'))
    if mode == 'off' and by == 'human':
        # Outside the control lock, so revoking never waits for the watch lock.
        from . import watch
        try:
            watch.cancel('owner')
        except OSError as exc:
            _audit_transition('watch-cancel-failed', error=str(exc))
    if mode == 'agent':
        _audit_transition('requested', request=request['id'], by=by, holder=_holder_pid(SERVER))
    if unattended is not None:
        return _finalize(state, _answer_fields(request, REMOTE_POLICY, id_given=False), unattended)
    return state


def _baseline_surfaces() -> list[list[str]] | None:
    """[address, namespace] of the surfaces already on screen when control was granted.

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
        return sorted([one['address'], str(one.get('namespace') or '')] for one in host.layers())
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


def _answer_fields(request: dict, via: str, key: int | None = None,
                   mods: int | None = None, id_given: bool = True) -> dict:
    return {'by': request.get('by'), 'via': via, 'key': key, 'mods': mods,
            'pid': os.getpid(), 'chain': _chain(), 'id_given': id_given}


def _answer(request_id: str, granted: bool, *, via: str = 'cli', key: int | None = None,
            mods: int | None = None, id_given: bool = True) -> dict:
    pending = read_state()
    request = pending.get('request') or {}
    error = MirrorError('bad_request', 'no request with that id is waiting; ask again')
    if pending.get('owner') != 'pending' or not request_id or request_id != request.get('id'):
        raise error
    if 'authorization' in request:
        raise MirrorError('remote_policy', 'this request is reserved for unattended control')
    fields = _answer_fields(request, via, key, mods, id_given)
    if not granted:
        with locked('control'):
            state = _load()
            if (_key(state) != _key(pending) or _ended(state)
                    or pending.get('instance') not in (None, os.environ.get(host.SIG))):
                raise error
            off = _revoke_locked(state, expected=pending)
        _finish_revocation(pending, 'denied', **fields)
        return off
    return _finalize(pending, fields)


def _finalize(pending: dict, fields: dict, unattended: tuple[Path, str] | None = None) -> dict:
    request = pending['request']
    baseline = _baseline_surfaces()
    instance = unattended[1] if unattended is not None else os.environ.get(host.SIG)
    if unattended is None and (not instance or not _instance_running(instance)
                               or pending.get('instance') not in (None, instance)):
        raise MirrorError('bad_request', 'cannot tell which Hyprland this grant is for; is it running?')

    def check_pending(state):
        if _key(state) != _key(pending):
            raise MirrorError('bad_request', 'no request with that id is waiting; ask again')
        if unattended is not None:
            if (request.get('authorization') != REMOTE_POLICY or _holder(state) != SERVER
                    or state.get('instance') != instance):
                raise MirrorError('remote_policy', 'unattended control reservation does not match this server and instance')
            _check_unattended(state, unattended)
        elif instance != os.environ.get(host.SIG) or not _instance_running(instance):
            raise MirrorError('bad_request', 'cannot tell which Hyprland this grant is for; is it running?')
        if _ended(state):
            raise MirrorError('bad_request', 'no request with that id is waiting; ask again')

    generation = int(pending.get('generation', 0)) + 1
    grant = {'owner': 'agent', 'generation': generation, 'since': stamp(), 'instance': instance,
             'enabled_by': REMOTE_POLICY if unattended is not None else 'human-confirmed',
             'request_by': request.get('by'), 'grant_id': request['id'], 'grant_generation': generation,
             'held_by': request.get('server')}
    if baseline is not None:
        grant['baseline_surfaces'] = baseline
    try:
        grant['baseline_windows'] = sorted(row['address'] for row in host.windows())
    except _IPC_ERRORS:
        pass  # An unavailable baseline cannot establish when a window opened.
    with locked('a11y'):
        try:
            with locked('control'):
                check_pending(_load())
            _cleanup_a11y()
            _a11y_setup(generation)
            _start_watchdog(pending, grant)
            with locked('control'):
                state = _load()
                check_pending(state)
                grant['idle_deadline'] = monotonic() + IDLE_LIMIT
                _carry_arming(state, grant)
                _write(grant)
        except (MirrorError, OSError):
            with locked('control'):
                state = _load()
                _revoke_locked(state, expected=pending, why='confirmation failed; ask again')
            _cleanup_a11y(generation)
            raise
    _audit_transition('confirmed', request=request['id'], holder=_holder_pid(_holder(grant)), **fields)
    return grant


def confirm_request(request_id: str, **answerer) -> dict:
    return _answer(request_id, True, **answerer)


def deny_request(request_id: str, **answerer) -> dict:
    return _answer(request_id, False, **answerer)


def _require_locked(state: dict, generation: int) -> None:
    if not holds_grant(state):
        raise MirrorError('not_owner', state.get('why') or ('a human has been asked; poll status'
                          if state.get('owner') == 'pending' else 'this caller needs its own agent grant; ask again'))
    if generation != state.get('generation'):
        raise MirrorError('stale_generation', f"have {state.get('generation')}, want {generation}; observe again")


def require_agent(generation: int, *, refresh: bool = False) -> dict:
    cleanup = None
    try:
        with locked('control'):
            state, cleanup = _effective_locked(_load())
            _require_locked(state, generation)
            if refresh:
                state = _write({**state, 'idle_deadline': monotonic() + IDLE_LIMIT})
        return state
    finally:
        if cleanup:
            _finish_revocation(*cleanup)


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
    server = {'pid': pid, 'start': proc_start(pid)}
    atomic_write_json(servers_dir() / f'{pid}.json', server)
    SERVER = server


def unregister_server() -> None:
    global SERVER
    SERVER = None
    (servers_dir() / f'{os.getpid()}.json').unlink(missing_ok=True)


def _helper_record() -> Path:
    return root() / 'input.d' / f'{os.getpid()}.json'


def _bind_helper(generation: int) -> None:
    if not callable(signal.getsignal(signal.SIGUSR1)):
        raise MirrorError('unavailable', 'input requires a revocation signal handler')
    with locked('control'):
        state = _load()
        _require_locked(state, generation)
        identity = {'pid': os.getpid(), 'start': proc_start(os.getpid())}
        atomic_write_json(_helper_record(), identity | {'generation': generation,
                          'instance': state['instance'], 'holder': _holder(state)})


def signal_helpers(state: dict, *, helpers_only=False) -> None:
    """Release input and interrupt work owned by the revoked grant."""
    holder = _holder(state)
    records = list((root() / 'input.d').glob('*.json'))
    holder_pid = _holder_pid(holder)
    if type(holder_pid) is int and not helpers_only:
        records.insert(0, servers_dir() / f'{holder_pid}.json')
    signalled = set()
    for path in records:
        try:
            data = json.loads(path.read_text())
            pid = data['pid']
            if pid in signalled or (helpers_only and pid == os.getpid()):
                continue
            if not _holder_running(data):
                path.unlink(missing_ok=True)
                continue
            if path.parent.name == 'mcp.d':
                if data != holder:
                    continue
            elif (data.get('holder') != holder
                  or any(data.get(key) != state.get(key) for key in ('generation', 'instance'))):
                continue
            with_pidfd = os.pidfd_open(pid)
            try:
                if _holder_running(data):
                    signal.pidfd_send_signal(with_pidfd, signal.SIGUSR1)
                    signalled.add(pid)
            finally:
                os.close(with_pidfd)
        except (OSError, ValueError, KeyError, TypeError):
            continue


# -- detached grant watchdog -------------------------------------------------

WATCHDOG_START_TIMEOUT = 3
WATCHDOG_INTERVAL = 0.25


def _start_watchdog(pending: dict, grant: dict) -> None:
    # sys.executable is the interpreter from the packaged entry point. Its
    # module directory also makes this work from bin/ai-mirror in a checkout.
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]))
    read_fd, write_fd = os.pipe()
    try:
        try:
            proc = subprocess.Popen(
                [sys.executable, '-m', 'ai_mirror', '_watchdog', str(write_fd),
                 str(grant['generation']), pending['request']['id']],
                env=env, pass_fds=(write_fd,), start_new_session=True,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        finally:
            os.close(write_fd)
        ready, _, _ = select.select([read_fd], [], [], WATCHDOG_START_TIMEOUT)
        if not ready or os.read(read_fd, 1) != b'1':
            proc.kill()
            proc.wait()
            raise MirrorError('unavailable', 'grant watchdog failed to start')
    except (OSError, subprocess.SubprocessError) as exc:
        raise MirrorError('unavailable', 'grant watchdog failed to start') from exc
    finally:
        os.close(read_fd)


def watchdog(ready_fd: int, generation: int, request_id: str) -> int:
    def waiting(state):
        return (state.get('owner') == 'pending' and state.get('generation') == generation - 1
                and (state.get('request') or {}).get('id') == request_id)

    try:
        with locked('control'):
            state = _load()
            if not waiting(state) or _ended(state):
                return 1
            expected_holder = _holder(state)
        os.write(ready_fd, b'1')
    finally:
        os.close(ready_fd)
    while True:
        with locked('control'):
            state = _load()
            if not waiting(state) and not (state.get('owner') in ('agent', 'handoff')
                    and state.get('grant_id') == request_id and _holder(state) == expected_holder):
                return 0
            _, cleanup = _effective_locked(state)
        if cleanup:
            _finish_revocation(*cleanup)
            return 0
        time.sleep(WATCHDOG_INTERVAL)


# -- persistent input helper -------------------------------------------------

def helper_binary() -> str:
    found = os.environ.get('AI_MIRROR_HELPER') or shutil.which('ai-mirror-input')
    if found:
        return found
    if REPO_HELPER.is_file():
        return str(REPO_HELPER)
    raise MirrorError('unavailable', 'ai-mirror-input helper not found (install the flake package or build src/ai_mirror_input)')


# Keys an earlier batch left down (#144): the next batch is judged with them, so key_down CTRL in
# one call and ENTER in the next is still Ctrl+Enter. They are only as real as the helper process
# that holds them, so they are remembered for one generation AND one process: a helper that died or
# was replaced holds nothing, whatever was recorded.
_HELD: tuple[int | None, object, frozenset[str]] = (None, None, frozenset())


def held_keys(generation: int) -> set[str]:
    held_generation, process, keys = _HELD
    if held_generation != generation or HELPER.proc is not process:
        return set()
    if process is not None and (process.poll() is not None or process.stdin.closed):
        return set()
    return set(keys)


def commit_held(generation: int, keys) -> None:
    """Remember what a batch left down. Only for a batch that was delivered in full."""
    global _HELD
    _HELD = (generation, HELPER.proc, frozenset(keys))


def clear_held() -> None:
    global _HELD
    _HELD = (None, None, frozenset())


class Helper:
    """One ai-mirror-input process. Closing its stdin makes it release everything and exit."""

    def __init__(self):
        self.proc: subprocess.Popen | None = None
        self.origin = (0, 0)
        self.generation: int | None = None
        self.box = None
        self.aborted = False

    @property
    def running(self) -> bool:
        return self.proc is not None and not self.proc.stdin.closed and self.proc.poll() is None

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
        host.check_display()
        proc = subprocess.Popen([helper_binary()], env=env, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                bufsize=0, close_fds=True)
        ready, _, _ = select.select([proc.stdout], [], [], 15)
        line = proc.stdout.readline().strip() if ready else b''
        if line != b'READY':
            proc.kill()
            proc.wait()
            raise MirrorError('unavailable', f'input helper not ready: {line[:80]!r}')
        self.proc = proc
        self.aborted = False

    def bind(self, generation: int) -> None:
        if self.proc is None or self.generation == generation:
            return
        if self.generation is not None:
            self.stop()
            self.start()
        _bind_helper(generation)
        self.generation = generation

    def cmd(self, line: str, timeout: float = 15.0) -> str:
        guard.check('control.Helper.cmd', 'control.HELPER with a fake helper')
        proc = self.proc
        if proc is None:
            raise RuntimeError('helper not started')
        try:
            data = memoryview((line + '\n').encode('utf-8'))
            while data:
                data = data[proc.stdin.write(data):]
            ready, _, _ = select.select([proc.stdout], [], [], timeout)
        except (OSError, ValueError) as exc:
            raise RuntimeError(f'helper write failed: {exc}') from None
        if not ready:
            self.abort()  # its late ack must not answer the next command
            raise RuntimeError('helper ack timeout')
        ack = proc.stdout.readline().strip()
        if not ack:
            raise RuntimeError('helper exited mid-batch')
        return ack.decode('utf-8', 'replace')

    def cancel(self) -> None:
        clear_held()  # the helper releases every key here: a question, a failed batch, a cancelled one
        if self.running:
            try:
                self.cmd('C')
            except RuntimeError:
                self.abort()

    def abort(self) -> None:
        """Signal-safe: close stdin; the helper releases held input on EOF and exits."""
        clear_held()
        # The unbuffered pipe can be closed by a signal during a write.
        self.aborted = True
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
                self.proc.wait()
        self.proc = None
        if self.generation is not None:
            _helper_record().unlink(missing_ok=True)
            self.generation = None


HELPER = Helper()


def _focus_refusal(window, focused):
    try:
        rows = host.windows()
        row = next((r for r in rows if focused and r['address'] == focused), None)
        if row and not privacy.of(row):
            cls, workspace = row['class'], row['workspace']
            target = next((r for r in rows if r['address'] == window), {})
            baseline = read_state().get('baseline_windows')
            detail = {'address': focused, 'class': cls, 'workspace': workspace,
                      'same_pid': row.get('pid') is not None and row['pid'] == target.get('pid'),
                      'opened_since_grant': None if baseline is None else focused not in baseline}
            return MirrorError('wrong_target', f'focus moved to {cls} ({focused}) -- if it is a dialog '
                               f'of this app, address it with window={focused}; input was NOT sent.',
                               {'focused': detail})
    except _IPC_ERRORS:
        pass
    return MirrorError('wrong_target', 'focus is on another window -- observe again; input was NOT sent.',
                       {'focused': {'withheld': True}})


def _require_focus(window: str, snapshot) -> None:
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
        raise _focus_refusal(window, focused)
    _refuse_new_surfaces(window, snapshot)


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


def _closed_since_grant(generation) -> list | None:
    from . import events  # here, not at the top: events imports control
    return events.RECORDER.closed_layers(generation)


def _closed_surfaces(granted: set, records: list) -> set:
    """The (address, namespace) surfaces of the grant that close events say have gone (#146).

    An event names only the namespace, so each record carries the addresses still
    mapped under it just after. If surfaces are newly missing, they are what closed.
    If none is, one may have closed and be back under its old address, and nothing
    later can say which, so all that were left are gone, as when the addresses could
    not be read. `granted` is every surface of the grant, gone or not: replaying an
    old record against what is left now would read it as ambiguous.
    """
    gone = set()
    for namespace, addresses in records:
        live = {surface for surface in granted - gone if surface[1] == namespace}
        newly = {surface for surface in live if addresses is not None and surface[0] not in addresses}
        gone |= newly or live
    return gone


def _furniture(mapped: list[dict]) -> tuple[set[str], list[str]] | None:
    """The shell's own surfaces: those mapped continuously since control was granted.

    Returns `(still, departed)`: the addresses of the baseline surfaces still mapped,
    and the namespaces of the ones seen to leave (#39). `None` when the grant has no baseline to compare
    against. Presence at the instant of the grant is not enough (#39) -- the
    dialog the person clicked to confirm is itself a surface, and so is any
    notification that happened to be up, and treating either as furniture for
    the life of the grant exempts exactly what the guards exist to refuse.
    Anything that has left is dropped from the baseline for good. Departures
    also come from the MCP server's event record (#97), which can only add to them.
    """
    state = read_state()
    if state.get('baseline_surfaces') is None:
        return None  # granted before this check existed; nothing to compare against
    baseline = {tuple(surface) for surface in state['baseline_surfaces']}
    gone = {tuple(surface) for surface in state.get('baseline_gone') or []}
    # Every level, not just KEYBOARD_LEVEL and above: omarchy-background sits at
    # 0, and dropping it for being below the threshold this refusal uses would
    # make the wallpaper "new" on the first check and refuse everything after.
    present = {(one['address'], str(one.get('namespace') or '')) for one in mapped}
    grant_generation = state.get('grant_generation', state.get('generation'))
    if grant_generation != state.get('generation'):
        from . import events
        if events.RUNNING and not events.caught_up():
            raise MirrorError('wrong_target', 'layer events since handoff are still unknown')
    records = _closed_since_grant(grant_generation)
    closed = baseline if records is None else _closed_surfaces(baseline | gone, records)
    still = (baseline & present) - closed
    departed = state.get('baseline_departed') or []
    if still != baseline:
        departed = _forget_departed(departed, {namespace for _, namespace in baseline - still})
        with locked('control'):
            # Re-read inside the lock: a grant can end between the read above
            # and here, and writing then would resurrect a dead grant's state.
            fresh = _load()
            if _key(fresh) == _key(state) and holds_grant(fresh):
                stored = {tuple(surface) for surface in fresh['baseline_surfaces']}
                gone = {tuple(surface) for surface in fresh.get('baseline_gone') or []} | stored - still
                _write({**fresh, 'baseline_surfaces': sorted(stored & still), 'baseline_gone': sorted(gone),
                        'baseline_departed': departed})
    return {address for address, _ in still}, departed


def _blocked_by(message, surfaces):
    blocking = [{key: row.get(key) for key in ('namespace', 'address', 'interactivity')}
                for row in surfaces]
    return MirrorError('wrong_target', message + ' wait for it to close (`wait --layer <namespace> --absent`), '
                       'or type into it with `--window <its address>`.', {'blocking': blocking})


def _refuse_new_surfaces(window: str, snapshot) -> None:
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
        mapped = host.layers() if snapshot is None else snapshot
    except (RuntimeError, ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError):
        state = read_state()
        if state.get('grant_generation', state.get('generation')) != state.get('generation'):
            raise MirrorError('wrong_target', 'cannot verify mapped layers after handoff') from None
        return  # a failed query is not evidence of a surface; _require_focus already passed
    furniture = _furniture(mapped)
    if furniture is None:
        return
    still, departed = furniture
    new = [one for one in mapped
           if one.get('level', 0) >= KEYBOARD_LEVEL and one['address'] not in still
           and one.get('interactivity') != 0]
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
        raise _blocked_by(f'{"; ".join(parts)}. {may}, so input for window {window} was NOT sent;', new)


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
              and other.get('interactivity') != 0
              and (other['level'] > layer['level']
                   or (other['level'] == layer['level']
                       and (furniture is None
                            or other['address'] not in furniture[0])))]
    if rivals:
        names = ', '.join(f'{r["namespace"] or "?"} ({r["address"]})' for r in rivals)
        raise _blocked_by(f'another surface is open at the same level or above: {names}; '
                          'cannot tell which has the keyboard, so input was NOT sent;', rivals)
    return focused


def _require_target(window: str, *, pointer_layers=None, keyboard=True) -> dict | None:
    """Verify a layer target, or require window focus for keyboard input.

    Pointer callers supply the layer snapshot used for their window hit-test.
    """
    snapshot = host.layer_keyboard() if keyboard else None
    layers = snapshot if pointer_layers is None else pointer_layers
    if layers is None:
        try:
            layers = host.layers()
        except (RuntimeError, ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError):
            layers = []
    for layer in layers:
        if layer['address'] == window:
            focused = _require_layer(layer, layers)
            return dict(layer, focused_window=focused)
    if pointer_layers is None:
        _require_focus(window, snapshot)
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


HIGHLIGHT_DISTANCE_SQ = 8 * 8
HIGHLIGHT_BOX = 24
HIGHLIGHT_TTL = 0.6
HIGHLIGHT_PAUSE = 0.12


def _highlight_enabled() -> bool:
    return read_observation_policy().get('highlight', True) is not False


def _highlight_box(point, hit_window, surface) -> list[int]:
    if hit_window is not None:
        at, size = hit_window.get('at'), hit_window.get('size')
        if (isinstance(at, list) and isinstance(size, list) and len(at) == 2 and len(size) == 2
                and all(type(v) is int for v in (*at, *size)) and size[0] > 0 and size[1] > 0):
            return [at[0], at[1], size[0], size[1]]
    if surface is not None:
        rect = surface.get('rect')
        if isinstance(rect, list) and len(rect) == 4 and all(type(v) is int for v in rect) and rect[2] > 0 and rect[3] > 0:
            return list(rect)
    x, y = point
    half = HIGHLIGHT_BOX // 2
    return [x - half, y - half, HIGHLIGHT_BOX, HIGHLIGHT_BOX]


_IPC_ERRORS = (OSError, RuntimeError, ValueError, KeyError, TypeError, subprocess.SubprocessError)


def _pointer_query(query, *args):
    try:
        return query(*args)
    except _IPC_ERRORS as exc:
        raise MirrorError('unavailable', 'could not check the pointer target') from exc


def _recheck_line(line, window, layout, target, buttons, generation, cancel, release, prior_surface, mark_address=None):
    if cancel:
        cancel.check()
    pointer = line.startswith(('M ', 'B ', 'S '))
    surface = hit = hit_window = point = box = None
    closed = False
    layers = _pointer_query(host.layers) if pointer and window and prior_surface is None else None
    if window is not None:
        try:
            surface = _require_target(window, pointer_layers=layers, keyboard=not pointer)
        except MirrorError as exc:
            if release and exc.code == 'wrong_target':
                try:
                    closed = _target_gone(window)
                except Exception:
                    pass  # A failed lookup never permits a release.
            if not closed:
                raise
    if layout is not None and _live_pointer_layout() != layout:
        raise MirrorError('stale_frame', 'desktop layout changed during the batch')
    if pointer:
        moving = line.startswith('M ')
        x, y = map(int, line[2:].split()) if moving else _pointer_query(host.cursor_position)
        point = (x, y)
    if pointer and (surface is None or target):
        if (moving and not buttons) or (not moving and (line.startswith('S ') or line.endswith(' 1'))):
            _frame_target(target, x, y)
        if surface is None and not closed:
            rows = _pointer_query(host.windows)
            if layers is None:
                layers = _pointer_query(host.layers)
            address, reason = _pointer_query(host.window_at, x, y, rows, layers)
            private = [w for w in rows if privacy.of(w)]
            if (any(w['address'] == address for w in private)
                    or (window is None and private and privacy.covering(
                        (x, y, 1, 1), private, _pointer_query(host.visible_workspaces)))):
                raise MirrorError('sensitive', 'pointer hit a private window')
            hit = {'address': address, 'reason': reason}
            if mark_address and address != mark_address:
                raise MirrorError('stale_frame', 'mark no longer targets its window')
            if window is not None and address != window:
                closed = release and _pointer_query(_target_gone, window)
                if not closed:
                    target_row = next((w for w in rows if w.get('address') == window), None)
                    # Only a hint: a private or pinned target, or an unreadable workspace list, keeps the plain miss.
                    hidden = False
                    if target_row is not None and not privacy.of(target_row) and not target_row.get('pinned'):
                        try:
                            hidden = target_row.get('workspace') not in _pointer_query(host.visible_workspaces)
                        except MirrorError:
                            hidden = False
                    if hidden:
                        raise MirrorError(
                            'wrong_target',
                            f'window {window} is on a hidden workspace; bring it up with `window focus {window}`',
                            {'reason': 'hidden'},
                        )
                    reason = 'other_window' if address is not None else reason
                    raise MirrorError('wrong_target', f'pointer does not hit {window}: {reason}', {'reason': reason})
            hit_window = next((w for w in rows if w.get('address') == address), None)
    if point is not None:
        box = _highlight_box(point, hit_window, surface)
    if cancel:
        cancel.check()
    require_agent(generation, refresh=True)
    return surface, hit, closed, point, box


def run_batch(lines: list[str], generation: int, helper: Helper = HELPER,
              window: str | None = None, owners: list[int] | None = None,
              frame: dict | None = None, *, cancel=None, mark_targets=None, held=None) -> dict:
    """Run encoded input; recheck ownership and focus before every line, release on any failure.

    `held` is what the caller assumed is held down when it judged these lines
    (#144). If the helper that will deliver them holds something else -- it
    had to be started again -- nothing is sent and `held_changed` is raised.

    `window` follows `helper` rather than preceding it because callers already
    pass the helper positionally. `owners` (from `encode(..., with_owners=True)`)
    lets a refusal say how far the batch got in actions, not just in lines.
    """
    surface = None
    delivered = 0
    pressed, action, closed = set(), None, False
    buttons = set()
    clicked = False
    last_hit = None
    last_point = None
    try:
        require_agent(generation)
        if cancel:
            cancel.check()
        pointer = any(line.startswith(('M ', 'B ', 'S ')) for line in lines)
        layout = _live_pointer_layout() if pointer else None
        target = frame.get('_target') if pointer and frame else None
        if layout is not None and frame and frame.get('_layout') != layout:
            raise MirrorError('stale_frame', 'desktop layout changed; take a fresh screenshot')
        box = host.layout_box(layout[1]) if layout is not None else None
        if layout is not None:
            for line in lines:
                if line.startswith('M '):
                    x, y = map(int, line[2:].split())
                    if not _on_output(x, y, layout[1]):
                        raise MirrorError('invalid', 'pointer point is outside all active outputs')
        if box is None:
            helper.start()
        else:
            helper.start(box)
        helper.bind(generation)
        if held is not None and held_keys(generation) != set(held):
            raise MirrorError('held_changed', 'the input helper was restarted and released the keys held '
                                              'from an earlier batch; nothing was sent')
        ox, oy = box[:2] if box else helper.origin
        for line in lines:
            require_agent(generation)
            if line.startswith('W '):
                ms = int(line[2:])
                if ms < 0 or ms > 2000:
                    raise MirrorError('invalid', 'pause ms must be 0–2000')
                deadline = time.monotonic() + ms / 1000.0
                while True:
                    if cancel:
                        cancel.check()
                    if getattr(helper, 'aborted', False) or not helper.running:
                        code = 'stale_generation' if _load().get('generation') != generation else 'unavailable'
                        raise MirrorError(code, 'helper aborted during pause')
                    require_agent(generation)
                    left = deadline - time.monotonic()
                    if left <= 0:
                        break
                    slice_s = min(0.05, left)
                    if cancel:
                        cancel.wait(slice_s)
                    else:
                        time.sleep(slice_s)
                delivered += 1
                continue
            owner = owners[delivered] if owners and delivered < len(owners) else None
            if owner != action:
                pressed, action = set(), owner
            head, _, edge = line.rpartition(' ')
            release = owners is not None and edge == '0' and head in pressed
            if clicked and window and line.startswith(('K ', 'P ', 'T ')):
                deadline = time.monotonic() + 0.5
                focused = None
                while (remaining := deadline - time.monotonic()) > 0:
                    try:
                        focused = host.focused_address(timeout=remaining)
                    except subprocess.TimeoutExpired:
                        focused = None
                    except _IPC_ERRORS as exc:
                        raise MirrorError('unavailable', 'could not check the focused window') from exc
                    if focused == window and time.monotonic() <= deadline:
                        break
                    if cancel:
                        cancel.check()
                    require_agent(generation)
                    time.sleep(min(0.025, max(0, deadline - time.monotonic())))
                else:
                    raise _focus_refusal(window, focused if focused != window else None)
                clicked = False
            prior_surface = surface
            mark_address = (mark_targets or {}).get(owner)
            surface, hit, gone, point, highlight_box = _recheck_line(
                line, window, layout, target, buttons, generation, cancel, release, prior_surface,
                mark_address)
            if (point is not None and not gone
                    and (last_point is None
                         or (point[0] - last_point[0]) ** 2 + (point[1] - last_point[1]) ** 2 > HIGHLIGHT_DISTANCE_SQ)):
                last_point = point
                if _highlight_enabled():
                    atomic_write_json(root() / 'target.json', {
                        'generation': generation,
                        'box': highlight_box,
                        'until': now() + HIGHLIGHT_TTL,
                    })
                    if cancel:
                        cancel.wait(HIGHLIGHT_PAUSE)
                    else:
                        time.sleep(HIGHLIGHT_PAUSE)
                    highlighted_hit = hit
                    surface, hit, gone, checked_point, _ = _recheck_line(
                        line, window, layout, target, buttons, generation, cancel, release, prior_surface,
                        mark_address)
                    if window is None and not mark_address and (
                            hit['address'] != highlighted_hit['address'] or checked_point != point):
                        raise MirrorError('wrong_target', 'target changed during the highlight')
            closed |= gone
            if hit:
                last_hit = hit
            if line.startswith('M '):
                x, y = map(int, line[2:].split())
                line = f'M {x - ox} {y - oy}'
            if line.startswith('B ') and edge == '1' and surface is None:
                clicked = True
            try:
                ack = helper.cmd(line)
            except RuntimeError as exc:
                code = 'stale_generation' if _load().get('generation') != generation else 'unavailable'
                raise MirrorError(code, str(exc)) from None
            if ack != 'OK':
                raise MirrorError('unavailable', f'helper {ack[:80]!r}')
            if line[:2] in ('K ', 'B '):
                head, _, edge = line.rpartition(' ')
                (pressed.add if edge == '1' else pressed.discard)(head)
                if line.startswith('B '):
                    (buttons.add if edge == '1' else buttons.discard)(head)
            delivered += 1
    except (Exception, KeyboardInterrupt) as exc:
        helper.cancel()
        if isinstance(exc, MirrorError):
            if delivered and exc.code == 'not_owner' and _load().get('generation') != generation:
                exc = MirrorError('stale_generation', 'control changed during the batch')
            raise _partial(exc, delivered, lines, owners) from None
        raise
    addressed = window or (last_hit or {}).get('address')
    if addressed:
        note_preview(addressed, generation)
    result = {'ok': True, 'acked': len(lines), 'generation': generation}
    if window is None and last_hit:
        result['hit'] = last_hit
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
            where = f'surface {surface["namespace"]} ({window})'
            if surface.get('focused_window'):
                where += (f'; window {surface["focused_window"]} still holds focus, so if that '
                          'surface does not take the keyboard these keys landed in that window')
        else:
            where = window if last_hit else f'{window}, which still had focus'
        result['note'] = (f'delivered to {where}. Application acceptance and task '
                          'completion are NOT verified -- observe before reporting the outcome.')
    return result


# -- capture -----------------------------------------------------------------

def capture_budget(deadline, default=10):
    if deadline is None:
        return default
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError('capture deadline expired')
    return min(default, remaining)


def _window_capture(window, *, deadline=None):
    def budget():
        return {'timeout': capture_budget(deadline)} if deadline is not None else {}

    wins = host.windows(**budget())
    win = next((w for w in wins if w.get('address') == window), None)
    stable = str(win.get('stableId', '')) if win else ''
    if not win or not re.fullmatch('[0-9a-f]+', stable):
        raise MirrorError('invalid', f'no window {window!r} with a usable stableId')
    category = privacy.of(win)
    if category:
        raise MirrorError('sensitive', f'window is {category}; not captured')
    (x, y), (width, height) = win['at'], win['size']
    name = next((m['name'] for m in host.monitors(**budget()) if m.get('id') == win.get('monitor')), None)
    visible = host.visible_workspaces(**budget())
    on_screen = str(win.get('workspace')) in visible
    covered = bool(privacy.covering((x, y, width, height),
                                    [w for w in wins if w['address'] != window], visible))
    note = ('workspace is not visible; this is a view, not a target for input' if not on_screen else
            'another window overlaps this one; this is a view, not a target for input' if covered else
            'window is visible and clear')
    return {'stable_id': stable, 'window': window, 'region': [x, y, width, height], 'output': name,
            'visible': on_screen, 'view_only': not on_screen or covered, 'note': note}


def _marked_capture(ppm, rect, window, mode, excluded=()):
    from . import a11y, image, ocr

    pixels = image.read_ppm(ppm)
    pw, ph = struct.unpack('>II', pixels[:8])
    x, y, w, h = rect
    try:
        marks = a11y.interactive_in(rect, time.monotonic() + 5, window=window)
    except MirrorError as exc:
        if mode != 'ocr' or exc.code != 'unavailable':
            raise
        marks = []
    def allowed(box):
        return not any(privacy.overlaps(box, mask) for mask in excluded)

    marks = [mark for mark in marks if allowed(mark['box'])]
    if mode == 'ocr' and len(marks) < 200:
        rows = host.windows()
        covered = {m['address'] for m in marks}
        candidates = {row['address'] for row in privacy.covering(rect, rows, host.visible_workspaces())
                      if not privacy.of(row) and (window is None or row['address'] == window)} - covered
        if candidates:
            engine = ocr._tesseract()
            result = subprocess.run([engine[0], 'stdin', '-', *engine[1:], '--psm', '11', 'tsv'],
                                    input=ppm, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30)
            if result.returncode:
                raise MirrorError('unavailable', 'tesseract failed to read the capture')
            layers = host.layers() if window is None else []
            for line in ocr.parse(result.stdout.decode('utf-8', 'replace'), (0, 0), scale=1):
                px, py, bw, bh = line['box']
                box = [x + round(px*w/pw), y + round(py*h/ph), max(1, round(bw*w/pw)), max(1, round(bh*h/ph))]
                address = window
                if address is None:
                    address, _ = host.window_at(box[0]+box[2]//2, box[1]+box[3]//2, rows, layers)
                if address in candidates and allowed(box):
                    marks.append(dict(box=box, address=address, role='text', name=line['text'][:80]))
    marks.sort(key=lambda m: (m['box'][1], m['box'][0]))
    indexed = {f'e{i}': mark for i, mark in enumerate(marks[:200], 1)}
    for key, mark in indexed.items():
        left, top, bw, bh = mark['box']
        dx, dy = max(0, round((left-x)*pw/w)), max(0, round((top-y)*ph/h))
        right, bottom = min(pw, round((left+bw-x)*pw/w)), min(ph, round((top+bh-y)*ph/h))
        pixels = image.outline(pixels, [dx, dy, max(1, right-dx), max(1, bottom-dy)])
        pixels = image.label(pixels, dx, dy, key)
    return pixels, indexed


CAPTURE_TIMINGS: ContextVar[list[float] | None] = ContextVar('capture_timings', default=None)
# One wait probe (capture plus comparison), so the frame-reuse gate can divide by a probe, not a whole wait.
PROBE_TIMINGS: ContextVar[list[float] | None] = ContextVar('probe_timings', default=None)
THROUGH_PNG_TIMINGS: ContextVar[list[float] | None] = ContextVar('through_png_timings', default=None)


class _ReadLimitError(MirrorError):
    def __init__(self, code: str, detail: str, head: bytes):
        super().__init__(code, detail)
        self.head = head


def _in_process_factor(width: int, height: int, max_size: int | None) -> int | None:
    if max_size is None:
        return None
    longest = max(width, height)
    if max_size >= longest:
        return None
    # Exact multiples only: rounding a 1.5x request up to 2x lost resolution OCR needs (#150).
    factor, rest = divmod(longest, max_size)
    if rest or factor not in (2, 3, 4):
        return None
    if width < factor or height < factor or width > 16384 or height > 16384:
        return None
    monitors = host.monitors()
    if not monitors or any(type(m.get('scale')) is bool or m.get('scale') != 1 for m in monitors):
        return None
    return factor


def _ppm_dimensions(data: bytes) -> tuple[int, int] | None:
    if not data.startswith(b'P6'):
        return None
    pos, length = 2, len(data)
    tokens: list[int] = []
    while len(tokens) < 3:
        while pos < length and data[pos] in b' \t\r\n':
            pos += 1
        if pos < length and data[pos] == ord('#'):
            end = data.find(b'\n', pos)
            if end < 0:
                return None
            pos = end + 1
            continue
        start = pos
        while pos < length and data[pos] not in b' \t\r\n#':
            pos += 1
        if pos == start:
            return None
        try:
            tokens.append(int(data[start:pos]))
        except ValueError:
            return None
    if pos >= length or data[pos] not in b' \t\r\n':
        return None
    w, h, maxval = tokens
    return (w, h) if w > 0 and h > 0 and maxval == 255 else None


def _crop_ppm(data: bytes, crop_w: int, crop_h: int) -> bytes:
    from . import mask

    width, height, _maxval, offset = mask.parse_ppm(data)
    if crop_w == width and crop_h == height:
        return data
    src_stride = width * 3
    dst_stride = crop_w * 3
    mv = memoryview(data)[offset:]
    if crop_w == width:
        pixels = bytes(mv[:crop_h * src_stride])
    else:
        out = bytearray(crop_h * dst_stride)
        mv_out = memoryview(out)
        for y in range(crop_h):
            src = y * src_stride
            dst = y * dst_stride
            mv_out[dst:dst + dst_stride] = mv[src:src + dst_stride]
        pixels = bytes(out)
    return f'P6\n{crop_w} {crop_h}\n255\n'.encode('ascii') + pixels


def _capture_unscaled_ppm(raw_options, expected_size, *, timeout=5.0, deadline=None,
                          timeout_error=('unavailable', 'grim capture timed out')):
    from . import mask

    guard.check('grim raw capture', 'control._capture_unscaled_ppm')
    expected_w, expected_h = expected_size
    limit = expected_w * expected_h * 3 + 64
    process = _capture_timed([*raw_options, '-t', 'ppm', '-'], stream=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        ppm = _read_ppm(process, limit=limit, timeout=timeout, deadline=deadline, timeout_error=timeout_error)
    except _ReadLimitError as exc:
        dims = _ppm_dimensions(exc.head)
        if dims is not None and dims != expected_size:
            return None
        raise
    try:
        got_w, got_h, _, _ = mask.parse_ppm(ppm)
    except ValueError as exc:
        raise MirrorError('unavailable', f'grim returned an invalid PPM: {exc}') from None
    if (got_w, got_h) != expected_size:
        return None
    return ppm


class _TimedCapture:
    def __init__(self, process, timings, started):
        self.process = process
        self.timings = timings
        self.started = started

    def __getattr__(self, name):
        return getattr(self.process, name)

    def _finish(self):
        if self.started is not None:
            self.timings.append((time.perf_counter() - self.started) * 1000)
            self.started = None

    def communicate(self, *args, **kwargs):
        result = self.process.communicate(*args, **kwargs)
        self._finish()
        return result

    def wait(self, *args, **kwargs):
        result = self.process.wait(*args, **kwargs)
        self._finish()
        return result


def _capture_timed(argv, *, stream=False, **run_kwargs):
    argv = ['grim', *argv]
    timings = CAPTURE_TIMINGS.get()
    if stream:
        if timings is None:
            return subprocess.Popen(argv, **run_kwargs)
        started = time.perf_counter()
        return _TimedCapture(subprocess.Popen(argv, **run_kwargs), timings, started)
    if timings is None:
        return subprocess.run(argv, **run_kwargs)
    started = time.perf_counter()
    try:
        return subprocess.run(argv, **run_kwargs)
    finally:
        timings.append((time.perf_counter() - started) * 1000)


def screenshot(dest: Path, output: str | None = None, region=None, max_size=None, window=None,
               track_layout: bool = False, capture_watch=None, marks=None, mask_private=True) -> dict:
    """Capture global layout pixels with grim, or one window; return frame metadata.

    `capture_watch()` starts watching for windows that open during the capture and
    returns a check that raises if one was private (mcp.watch_capture).
    """
    if marks is not None and marks is not True and marks != 'ocr':
        raise ValueError('marks must be true or ocr')
    extra, target = {}, []
    check_opened = capture_watch() if capture_watch else None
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
    # Before grim and again after: every agent-visible frame comes through here,
    # including the one mcp.py base64s. ocr.read captures with its own grim and
    # makes these same checks; change both together. The code is its own, so an agent can tell a
    # refusal that will never succeed from a capture that merely failed.
    from . import events

    area = [x, y, width, height]
    state = read_state()
    recorder = events.RECORDER
    capture_socket = events.SOCKET
    snapshot = recorder.snapshot()

    def check_area():
        rows = host.windows()
        visible = host.visible_workspaces()
        private = [row for row in rows if privacy.of(row) and
                   (row.get('pinned') or row.get('workspace') is None or str(row['workspace']) in visible)]
        if not private:
            return [], rows, visible
        # A missing cursor makes every intersecting box refuse without a desktop probe.
        if privacy.maskable(area, private, None, None) == []:
            return [], rows, visible
        if not (mask_private and events.RUNNING and events.held(state) and events.caught_up()):
            raise MirrorError('sensitive', 'a private window is visible or its geometry is unknown')
        boxes = privacy.maskable(area, private, host.focused_address(), host.cursor_position())
        if isinstance(boxes, str):
            raise MirrorError('sensitive', boxes)
        return boxes, rows, visible

    boxes, rows, visible = check_area() if window is None else ([], None, None)
    padded = [[u-2, v-2, w+4, h+4] for u, v, w, h in boxes]
    options = list(target) if target else ['-g', f'{x},{y} {width}x{height}']
    scale = 1.0
    if max_size is not None:
        if type(max_size) is not int or not 320 <= max_size <= 3840:
            raise ValueError('max_size must be 320–3840')
        scale = min(4.0 if region is not None and max(width, height) <= 960 else 1.0, max_size / max(width, height))
        options += ['-s', str(scale)]
    factor = _in_process_factor(width, height, max_size)
    dest.parent.mkdir(parents=True, exist_ok=True)
    from . import mask
    password, pw_status = mask.password_boxes(area, windows=rows, visible=visible, window=window)
    def footprints_in_area(current):
        return [box for box in mask.preview_footprints(current) if privacy.overlaps(area, box)]

    footprints = footprints_in_area(state) if window is None else []
    buffered = bool(marks or boxes or password or footprints)
    host.check_display()
    through_png_timings = THROUGH_PNG_TIMINGS.get()
    through_png_started = time.perf_counter() if through_png_timings is not None else None
    ppm = None
    crop_w, crop_h = width, height
    # One masked-capture budget covers the raw attempt and any fallback (#150).
    masked_start = time.monotonic()
    if factor is not None:
        crop_w = (width // factor) * factor
        crop_h = (height // factor) * factor
        raw_options = list(target) if target else ['-g', f'{x},{y} {crop_w}x{crop_h}']
        expected_size = (width, height) if window is not None else (crop_w, crop_h)
        timeout = .4 if boxes else 5.0
        timeout_error = (('sensitive', 'masked capture took too long') if boxes
                         else ('unavailable', 'grim capture timed out'))
        ppm = _capture_unscaled_ppm(raw_options, expected_size, timeout=timeout,
                                    deadline=masked_start + .4 if boxes else None,
                                    timeout_error=timeout_error)
        if ppm is not None and boxes and time.monotonic() - masked_start > .4:
            raise MirrorError('sensitive', 'masked capture took too long')
        if ppm is None:
            factor = None
            crop_w, crop_h = width, height
    if factor is None:
        if boxes:
            start = masked_start
            if time.monotonic() - start > .4:
                raise MirrorError('sensitive', 'masked capture took too long')
            process = _grim_stdout(options=options)
            try:
                ppm, _ = process.communicate(timeout=max(0, start + .4 - time.monotonic()))
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
                raise MirrorError('sensitive', 'masked capture took too long') from None
            if time.monotonic() - start > .4:
                raise MirrorError('sensitive', 'masked capture took too long')
            if process.returncode:
                raise MirrorError('unavailable', 'grim capture failed')
        else:
            sink = ['-t', 'ppm', '-'] if buffered else ['-']
            result = _capture_timed([*options, *sink], capture_output=True, text=False, timeout=30,
                                    stdin=subprocess.DEVNULL)
            if result.returncode:
                raise MirrorError('unavailable', f'grim failed: {result.stderr.strip()[:300]}')
            ppm = result.stdout

    def check_capture():
        if window is None:
            if check_area()[0] != boxes:
                raise MirrorError('sensitive', 'private windows changed during capture')
            if boxes:
                if not events.caught_up():
                    raise MirrorError('sensitive', 'capture events are still pending')
                got = recorder.since(snapshot[0], events.SIZE)
                # openlayer carries only a namespace. A transient layer has no recoverable box.
                unsafe = {'openwindow', 'closewindow', 'movewindow', 'changefloatingmode', 'fullscreen',
                          'activewindow', 'workspace', 'focusedmon', 'monitoradded', 'monitorremoved',
                          'openlayer', 'gap'}
                current = read_state()
                if (not events.held(current) or current.get('generation') != state.get('generation')
                        # A quiet grant has no recorder generation until its first event.
                        or capture_socket is None or events.SOCKET is not capture_socket
                        or recorder.snapshot()[1] != snapshot[1] or got['dropped']
                        or any(e['event'].removesuffix('v2') in unsafe for e in got['events'])):
                    raise MirrorError('sensitive', 'desktop changed during masked capture')
        else:
            after = _window_capture(window)
        if check_opened:
            check_opened(window is not None)
        if track_layout and (window is not None and after != prepared or _live_pointer_layout() != layout):
            raise MirrorError('stale_frame', 'desktop layout or window changed during capture')

    check_capture()
    capture_area = [x, y, crop_w, crop_h] if factor is not None else area
    password_after, pw_status = mask.after_capture(capture_area, password, pw_status, window=window)
    if password_after and not buffered:
        raise MirrorError('sensitive', 'a password field appeared during capture')
    if window is None:
        after = footprints_in_area(read_state())
        if after and not buffered:
            raise MirrorError('sensitive', 'the preview became visible during capture')
        footprints += after
    excluded = padded + password_after + footprints
    if boxes:
        extra['masked'] = [{'class': '<withheld>', 'box': box} for box in boxes]
    if factor is not None:
        if window is not None:
            ppm = _crop_ppm(ppm, crop_w, crop_h)
        if excluded:
            ppm = mask.paint_ppm(ppm, excluded, capture_area, block=factor)
        img = image.downscale(image.read_ppm(ppm, max_side=16384), factor)
        if marks:
            sw, sh = struct.unpack('>II', img[:8])
            scaled_ppm = f'P6\n{sw} {sh}\n255\n'.encode() + img[8:]
            pixels, extra['marks'] = _marked_capture(scaled_ppm, capture_area, window, marks, excluded)
            pw, ph = struct.unpack('>II', pixels[:8])
            scaled_ppm = f'P6\n{pw} {ph}\n255\n'.encode() + pixels[8:]
            if excluded:
                scaled_ppm = mask.paint_ppm(scaled_ppm, excluded, capture_area, block=1)
            check_capture()
            img = image.read_ppm(scaled_ppm)
        png_bytes = image.to_png(img, level=1)
        scale = 1 / factor
    else:
        if excluded:
            ppm = mask.paint_ppm(ppm, excluded, capture_area)
        if marks:
            pixels, extra['marks'] = _marked_capture(ppm, capture_area, window, marks, excluded)
            pw, ph = struct.unpack('>II', pixels[:8])
            ppm = f'P6\n{pw} {ph}\n255\n'.encode() + pixels[8:]
            if excluded:
                ppm = mask.paint_ppm(ppm, excluded, capture_area)
            check_capture()
        png_bytes = image.to_png(image.read_ppm(ppm), level=1) if buffered else ppm
    if through_png_started is not None:
        through_png_timings.append((time.perf_counter() - through_png_started) * 1000)
    dest.write_bytes(png_bytes)
    if track_layout:
        extra['_layout'] = layout
        if window is not None:
            extra['_target'] = prepared
    with dest.open('rb') as png:
        image_width, image_height = struct.unpack('>II', png.read(24)[16:24])
    if window is not None and holds_grant(state):
        note_preview(window, state['generation'])
    return {'path': str(dest), 'generation': state.get('generation', 0), 'owner': state.get('owner', 'off'),
            'width': image_width, 'height': image_height, 'region': capture_area,
            'output': name, 'scale': scale, 'password_fields': pw_status, **extra}


def _grim_stdout(stable=None, scale=None, *, options=None):
    guard.check('grim stdout capture', 'control._grim_stdout')
    host.check_display()
    if options is None:
        options = ['-T', stable, '-s', str(scale)]
    return _capture_timed([*options, '-t', 'ppm', '-'], stream=True,
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)


def _read_ppm(process, *, limit=8 * 1024 * 1024, timeout=5.0, deadline=None,
              timeout_error=('unavailable', 'grim capture timed out')):
    if deadline is None:
        deadline = time.monotonic() + timeout
    data = bytearray()
    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([process.stdout], [], [], remaining)[0]:
                raise MirrorError(*timeout_error)
            chunk = os.read(process.stdout.fileno(), min(65536, limit + 1 - len(data)))
            if not chunk:
                break
            data.extend(chunk)
            if len(data) > limit:
                raise _ReadLimitError('unavailable', f'grim capture exceeds {limit} bytes', bytes(data[:128]))
        try:
            code = process.wait(timeout=max(0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired as exc:
            raise MirrorError(*timeout_error) from exc
        if code:
            raise MirrorError('unavailable', 'grim capture failed')
        return bytes(data)
    finally:
        process.stdout.close()
        if process.poll() is None:
            process.kill()
            process.wait()


def comparison_capture(window: str, max_size: int = 1280) -> tuple[dict, bytes, bytes]:
    if not window or type(window) is not str:
        raise ValueError('compare needs a nonempty window')
    if type(max_size) is not int or not 320 <= max_size <= 1280:
        raise ValueError('comparison max_size must be 320–1280')
    layout = _live_pointer_layout()
    before = _window_capture(window)
    rect = tuple(before['region'])
    x, y, width, height = rect
    scale = min(1.0, max_size / max(width, height))
    factor = _in_process_factor(width, height, max_size)
    from . import mask
    boxes, pw_status = mask.password_boxes(rect, window=window)
    through_png_timings = THROUGH_PNG_TIMINGS.get()
    if factor is not None:
        host.check_display()
    through_png_started = time.perf_counter() if through_png_timings is not None else None
    if factor is not None:
        ppm = _capture_unscaled_ppm(['-T', before['stable_id']], (width, height))
        if ppm is None:
            factor = None
            ppm = _read_ppm(_grim_stdout(before['stable_id'], scale))
    else:
        ppm = _read_ppm(_grim_stdout(before['stable_id'], scale))
    after = _window_capture(window)
    if after != before or _live_pointer_layout() != layout:
        raise MirrorError('unavailable', 'window changed during capture')
    try:
        if factor is not None:
            crop_w = (width // factor) * factor
            crop_h = (height // factor) * factor
            capture_rect = (x, y, crop_w, crop_h)
            ppm = _crop_ppm(ppm, crop_w, crop_h)
            boxes, pw_status = mask.after_capture(capture_rect, boxes, pw_status, window=window)
            if boxes:
                ppm = mask.paint_ppm(ppm, boxes, capture_rect, block=factor)
            img = image.downscale(image.read_ppm(ppm, max_side=16384), factor)
            scale = 1 / factor
        else:
            capture_rect = rect
            boxes, pw_status = mask.after_capture(rect, boxes, pw_status, window=window)
            img = image.read_ppm(mask.paint_ppm(ppm, boxes, rect) if boxes else ppm)
    except ValueError as exc:
        raise MirrorError('unavailable', f'grim returned an invalid PPM: {exc}') from None
    image_width, image_height = struct.unpack('>II', img[:8])
    if not 0 < image_width <= max_size or not 0 < image_height <= max_size:
        raise MirrorError('unavailable', 'grim returned invalid PPM dimensions')
    png = image.to_png(img, level=1)
    if through_png_started is not None:
        through_png_timings.append((time.perf_counter() - through_png_started) * 1000)
    return {**before, 'region': list(capture_rect), '_target': before, '_layout': layout,
            'width': image_width, 'height': image_height, 'scale': scale,
            'password_fields': pw_status}, png, img
