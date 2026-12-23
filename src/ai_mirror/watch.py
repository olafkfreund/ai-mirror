"""One bounded "tell me when" watch, on a background thread of the MCP server (#145).

It is `wait.until` with a longer limit and a slower poll. It observes only: no grant, no
input, no captures. The overlay and Nixi read its one file, watch.json, so every write is
atomic, a record leaves `watching` once, and the file is never deleted.
"""
from __future__ import annotations

import contextlib
import json
import secrets
import threading

from . import a11y, a11y_probe, control, privacy, wait
from .control import MirrorError

TIMEOUT = 600.0
MAX_TIMEOUT = 1800.0
INTERVAL = 1.0
LABEL_LIMIT = 60
JOIN = 2.0
GRACE = 5.0     # seconds past its deadline a running watch keeps the slot to write its result
THREAD = 'ai-mirror-watch'
# text and settled capture pixels; owner is not something on the screen.
KINDS = (wait.PREDICATES.keys() | wait.READ_INTERVALS.keys()) - {'text', 'settled', 'owner'}

MINE = None     # (id, cancel event, thread) of the last watch this process started


def _path():
    return control.root() / 'watch.json'


def _load() -> dict:
    try:
        value = json.loads(_path().read_text())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_locked(record: dict) -> None:
    """Call under locked('watch')."""
    control.atomic_write_json(_path(), record)


def _free(record: dict) -> bool:
    """Whether a new watch may take the slot. A crashed server leaves `watching` behind; it expires."""
    if record.get('phase') != 'watching':
        return True
    deadline, expires = record.get('deadline'), record.get('expires_at')
    # GRACE lets a live thread write its own result after the deadline before the slot is reused.
    return not (type(deadline) in (int, float) and control.monotonic() < deadline + GRACE
                and type(expires) in (int, float) and control.now() < expires + GRACE)


def _finish(watch_id, result: str, by: str | None = None) -> None:
    """The only terminal write. The first one for an id wins; later ones are dropped."""
    with control.locked('watch'):
        record = _load()
        if record.get('id') != watch_id or record.get('phase') != 'watching':
            return
        record.update(phase='ended', result=result, ended_at=control.now())
        _write_locked(record)
    # Never the label: it can carry window text.
    control.audit('watch-end', kind=record['kind'], result=result,
                  duration=round(record['ended_at'] - record['started_at'], 1),
                  **({'by': by} if by else {}))


def _window_title(value: str, budget: float) -> bool:
    """wait's own title match, without the windows whose titles are private."""
    return any(value in c['title'] for c in wait._clients(budget) if not privacy.of(c))


def _run(record: dict, spec: dict, cancel: threading.Event, can_observe) -> None:
    stopped = None      # why the watch stopped itself, when that is not a cancel

    def allowed() -> bool:
        nonlocal stopped
        if can_observe():
            return True
        stopped = 'observation_denied'
        cancel.set()
        return False

    def gone() -> bool:
        # cancel() and `control off` change only the file, from any process.
        current = _load()
        if current.get('id') != record['id'] or current.get('phase') != 'watching':
            cancel.set()
        return cancel.is_set()

    def wrap(name, value, probe):
        if name == 'window_title':
            probe = lambda budget: _window_title(value, budget)
        elif name == 'element':
            # Never libatspi on this thread: its timeout and state are shared with the main thread (#164).
            probe = lambda budget: a11y_probe.ask(value, budget, gone, absent=spec['absent'])

        def checked(budget):
            # With the event set, poll stops whatever this returns, so `absent` cannot match on it.
            nonlocal stopped
            if gone():
                return False
            if not allowed():
                return False
            if control.now() >= record['expires_at']:
                # The poll's own clock stops while the machine sleeps; the mark on screen does not.
                stopped = 'not_confirmed'
                cancel.set()
                return False
            held = probe(budget)
            # The read can outlast a policy change or a suspend; neither may publish what it saw.
            if not allowed():
                stopped = 'observation_denied'
                cancel.set()
                return False
            if control.now() >= record['expires_at']:
                stopped = 'not_confirmed'
                cancel.set()
                return False
            return held

        return checked

    try:
        result = wait.until(spec, cancel=cancel, can_observe=allowed, max_timeout=MAX_TIMEOUT,
                            min_interval=INTERVAL, strict=True, wrap=wrap)['result']
    except Exception:
        result = 'unavailable'
    # If even this write fails there is nobody to tell: the record goes stale at its deadline.
    with contextlib.suppress(OSError):
        _finish(record['id'], stopped or result)


def _spec(args: dict) -> tuple[str, dict]:
    """Validate a start -> (kind, arguments for wait.until). Reads nothing."""
    named = [k for k in wait.PREDICATES.keys() | wait.READ_INTERVALS.keys() if args.get(k) not in (None, '')]
    if len(named) != 1 or named[0] not in KINDS:
        raise MirrorError('invalid', 'watch takes exactly one of ' + ', '.join(sorted(KINDS))
                          + (f'; got {sorted(named)}' if named else '; got none'))
    kind = named[0]
    if kind == 'element':
        wait._read_probe(kind, args[kind], None, None, None)    # raises on a bad element; probes nothing
    try:
        timeout = wait._timeout(args.get('timeout'), TIMEOUT, MAX_TIMEOUT)
    except ValueError as exc:
        raise MirrorError('invalid', str(exc)) from None
    return kind, {kind: args[kind], 'absent': bool(args.get('absent')), 'timeout': timeout}


def start(args: dict, *, can_observe) -> dict:
    """Start the one watch and return at once; `busy` while another one runs."""
    global MINE
    kind, spec = _spec(args)
    value, timeout = spec[kind], spec['timeout']
    label = ' '.join(value.values()) if isinstance(value, dict) else str(value)
    cancel = threading.Event()
    busy = MirrorError('busy', 'another watch is running; cancel it or wait for it to end')
    if kind == 'element' and can_observe():
        if not _free(_load()):
            raise busy      # before switching anything on; checked again under the lock
        # Here, not in the watch thread: it can take seconds, and exit restores what it switched on.
        a11y.ensure_enabled()
    with control.locked('watch'):
        previous = _load()
        if not _free(previous):
            raise busy
        last = previous.get('last')
        if previous.get('phase') == 'ended':
            last = {key: previous.get(key) for key in ('id', 'kind', 'result', 'ended_at')}
        elif previous.get('phase') == 'watching':
            # Its server died before writing a result; strict polling means nothing matched in time.
            last = {'id': previous.get('id'), 'kind': previous.get('kind'), 'result': 'not_confirmed',
                    'ended_at': previous.get('expires_at')}
        now = control.now()
        record = {'id': secrets.token_hex(12), 'phase': 'watching', 'kind': kind, 'label': label[:LABEL_LIMIT],
                  'absent': spec['absent'], 'started_at': now, 'expires_at': now + timeout, 'ended_at': None,
                  'deadline': control.monotonic() + timeout, 'result': None, 'last': last}
        thread = threading.Thread(target=_run, args=(record, spec, cancel, can_observe), name=THREAD, daemon=True)
        _write_locked(record)
        MINE = (record['id'], cancel, thread)
    try:
        control.audit('watch-start', kind=kind)
        thread.start()
    except Exception:
        _finish(record['id'], 'unavailable')    # no thread will, and the slot must not stay taken
        raise
    return {'id': record['id'], 'expires_at': record['expires_at'], 'timeout': timeout}


def status() -> dict:
    """The current or last watch, as in the file."""
    return _load() or {'phase': 'none'}


def cancel(by: str) -> dict:
    """End whichever watch is running, in any process. Its thread sees the file at its next poll."""
    with control.locked('watch'):       # so no other watch can take the slot between the read and the write
        _finish(_load().get('id'), 'cancelled', by)
        return status()


def stop_for_exit() -> None:
    """End the watch this process started, and no other."""
    if MINE is None:
        return
    watch_id, stop, thread = MINE
    try:
        _finish(watch_id, 'cancelled')
    finally:
        stop.set()
        if thread.is_alive():
            thread.join(JOIN)
