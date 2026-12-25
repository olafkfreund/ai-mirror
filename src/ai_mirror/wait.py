"""Bounded confirmation that a prerequisite holds, before acting on it.

`input` reports that a keystroke was delivered, not that anything resulted from
it. A caller that assumes otherwise sends its next action into whatever happens
to have focus -- which is how a stray Return once queued a package removal into
a user's NixOS configuration.

This polls Hyprland's own state rather than subscribing to its event socket.
Every prerequisite here is already a state query costing about 10 ms, and a
prerequisite that *already holds* produces no event at all, so an event-shaped
design would wait out the whole timeout on the commonest case.

Three results, and keeping them apart is the point:

  confirmed      the prerequisite held
  not_confirmed  it did not hold before the deadline -- NOT that the action
                 failed. It may yet land. Retrying on this can toggle shut a
                 panel that had just opened.
  unavailable    the state could not be read at all, which is a different fact
                 from having looked and found nothing.
"""
from __future__ import annotations

import contextlib
import json
import math
import time

DEFAULT_TIMEOUT = 3.0
MAX_TIMEOUT = 30.0
INTERVAL = 0.05
EVENT_WAIT = 0.5
CAUGHT_UP_CAP = 0.25


def _ask(request: str, budget: float):
    """One hyprctl query, bounded by what is left of the caller's deadline."""
    from . import host
    return json.loads(host.ctl(request, '-j', timeout=budget))


def _layers(value: str, budget: float) -> bool:
    """Layer surfaces nest under monitor -> levels -> [{namespace}].

    A monitor entry without `levels`, or a layer without `namespace`, means the
    response is not the shape this understands. Treating that as "the layer is
    absent" would report confident absence from a reply we failed to parse, so
    it raises and becomes `unavailable` instead.
    """
    data = _ask('layers', budget)
    if not isinstance(data, dict) or not data:
        raise ValueError('layers: unexpected shape')
    found = False
    for monitor in data.values():
        levels = monitor['levels']
        for level in levels.values():
            for layer in level:
                found = found or layer['namespace'] == value
    return found


# A look that says neither yes nor no, because something private was not looked into. It confirms nothing,
# with or without `absent`, and is the same whatever was asked for (#182).
WITHHELD = object()


def _held(probe, absent: bool):
    """`probe` as poll's check -> (check, whether any look was WITHHELD).

    Any, not the last: that one gets only the time left, and can be cut off before it reaches what is private."""
    seen = [False]

    def check(budget):
        got = probe(budget)
        seen[0] = seen[0] or got is WITHHELD
        return got is not WITHHELD and bool(got) is not absent

    return check, lambda: seen[0]


def _observed(check, can_observe):
    """End a running wait when observation is paused, on a hit and on a miss alike."""
    if can_observe is None:
        return check

    def allowed():
        from .control import MirrorError
        if not can_observe():
            raise MirrorError('observation_denied', 'desktop observation is restricted')

    def checked(budget):
        allowed()
        got = check(budget)
        allowed()
        return got

    return checked


def _clients(budget: float) -> list[dict]:
    from . import host
    return host.rows(_ask('clients', budget), unmapped=True)


def _window_class(value: str, budget: float) -> bool:
    return any(c['class'] == value for c in _clients(budget))


def _window_title(value: str, budget: float):
    """Substring, because titles carry unread counts and document names. It
    matches any window anywhere, including one on another workspace. A private
    title is never compared: without a match elsewhere the answer is WITHHELD."""
    rows = _clients(budget)
    if any(value in c['title'] for c in rows if not c['private']):
        return True
    return WITHHELD if any(c['private'] for c in rows) else False


def _workspace(value, budget: float) -> bool:
    """The focused monitor's active workspace, compared as text so 8 and "8"
    agree. Workspace names and `special:` overlays are out of scope: this
    answers "is that id active", not "is it visible"."""
    active = _ask('activeworkspace', budget)
    return str(active['id']) == str(value)


def _monitor(value: str, budget: float) -> bool:
    from . import host
    return any(m['name'] == value and m['focused'] for m in host.monitors(timeout=budget))


def _layout(value: str, budget: float) -> bool:
    """Every keyboard, and never vacuously true for none of them.

    Conservative on purpose: this cannot tell which device a future keystroke
    will travel through, and ai-mirror's own virtual keyboard starts on a US
    keymap regardless of what the physical ones report. On a host with mixed
    layouts this will refuse rather than guess.
    """
    boards = _ask('devices', budget)['keyboards']
    return bool(boards) and all(k['active_keymap'] == value for k in boards)


OWNERS = frozenset({'agent', 'off', 'pending', 'handoff'})


def _owner(value: str, budget: float) -> bool:
    if value not in OWNERS:
        raise ValueError('owner must be agent, off, pending or handoff')
    from . import control
    return control.read_state().get('owner', 'off') == value


PREDICATES = {
    'layer': _layers,
    'window_class': _window_class,
    'window_title': _window_title,
    'workspace': _workspace,
    'monitor': _monitor,
    'layout': _layout,
    'owner': _owner,
}
EVENT_PREDICATES = frozenset(PREDICATES) - {'owner'}


def _focus(budget: float):
    """Address of the focused window, None when nothing is focused ({})."""
    return _ask('activewindow', budget).get('address')


def _title_of(address: str, budget: float):
    """That window's title, None if there is no such window.

    Raw, also for a private window: it is only compared with itself and never returned."""
    data = _ask('clients', budget)
    if not isinstance(data, list):
        raise ValueError('clients: unexpected shape')
    return next((c['title'] for c in data if c['address'] == address), None)


def confirmation(spec, *, cancel=None, can_observe=None) -> tuple:
    """Validate an `input` confirm spec -> (name, timeout, before, finish).

    `before(budget)` reads the state ahead of the send; it may raise.
    `finish(b0)` runs after the send and returns the `confirm` result dict.
    `b0` is the before value, or the exception `before` raised -- a failed
    read must not stop the send, but it must not pass for evidence either.

    A prerequisite that already held proves nothing about the keystroke, so
    those report `held_before` without polling. The change kinds compare with
    the before value and can never have held before.
    """
    kinds = sorted(PREDICATES) + ['focus_changed', 'title_changed']
    if not isinstance(spec, dict):
        raise ValueError('confirm must be an object')
    named = [k for k in kinds if spec.get(k) not in (None, '')]
    if len(named) != 1:
        raise ValueError(
            'confirm takes exactly one of ' + ', '.join(kinds)
            + (f'; got {named}' if named else '; got none'))
    unknown = sorted(set(spec) - set(kinds) - {'absent', 'timeout'})
    if unknown:
        raise ValueError(f'confirm: unknown keys {unknown}')
    if 'absent' in spec and not isinstance(spec['absent'], bool):
        raise ValueError('absent must be true or false')
    if isinstance(spec.get('timeout'), bool):
        raise ValueError('timeout must be a number')
    name, value = named[0], spec[named[0]]
    if name in PREDICATES and (isinstance(value, bool) or not isinstance(value, (str, int))):
        raise ValueError(f'{name} must be a string')  # int only for workspace ids
    if name == 'owner' and value not in OWNERS:
        raise ValueError('owner must be agent, off, pending or handoff')
    timeout = _timeout(spec.get('timeout'))

    if name in PREDICATES:
        before, withheld = _held(lambda budget: PREDICATES[name](value, budget), bool(spec.get('absent')))

        def changed(b0):
            return b0, before
    else:
        withheld = lambda: False
        if spec.get('absent') is not None:
            raise ValueError(f'absent does not apply to {name}')
        if name == 'focus_changed':
            if value is not True:
                raise ValueError('focus_changed must be true')
            before = _focus

            def changed(b0):
                return False, lambda budget: _focus(budget) != b0
        else:
            if not isinstance(value, str):
                raise ValueError('title_changed takes a window address')

            def before(budget):
                # No such window: "gone" afterwards would mean nothing, so
                # this is unavailable rather than a timeout.
                title = _title_of(value, budget)
                if title is None:
                    raise LookupError(f'no window {value}')
                return title

            def changed(b0):
                return False, lambda budget: _title_of(value, budget) != b0

    def finish(b0, *, wake=None, spent: float = 0.0) -> dict:
        """`spent`: seconds already used by the caller's wake-up setup, taken out of the timeout."""
        if isinstance(b0, Exception):
            return {'result': 'unavailable', 'polls': 0, 'predicate': name,
                    'reason': f'{type(b0).__name__}: {b0}'.strip()[:200],
                    'waited_ms': 0}
        held_before, check = changed(b0)
        if held_before:
            return {'result': 'not_confirmed', 'polls': 0, 'predicate': name,
                    'waited_ms': 0, 'held_before': True}
        from .control import MirrorError
        unknown_before = bool(spec.get('absent')) and withheld()     # so "gone" may have been true all along
        started = time.monotonic()
        try:
            result = poll(_observed(check, None if name == 'owner' else can_observe),
                          max(0.0, timeout - spent), cancel=cancel, wake=wake)
        except MirrorError as exc:
            if exc.code != 'observation_denied':
                raise
            # The keys were already sent, so their acknowledgement must not be lost.
            result = {'result': 'unavailable', 'polls': 0, 'reason': f'MirrorError: {exc}',
                      'waited_ms': round((time.monotonic() - started) * 1000)}
        if 'waited_ms' in result:
            result['waited_ms'] += int(spent * 1000)
        if unknown_before and result['result'] == 'confirmed' or result['result'] == 'not_confirmed' and withheld():
            result['withheld'] = True
        return {'result': result.pop('result'), 'polls': result.pop('polls'),
                'predicate': name, **result}

    return name, timeout, before, finish


def _timeout(value, default: float = DEFAULT_TIMEOUT, cap: float | None = None) -> float:
    """A finite, non-negative deadline, clamped.

    `nan` is the dangerous one: `min(nan, MAX)` is `nan` and nothing is ever
    `>= nan`, so an unvalidated nan would poll for ever. Zero is honoured as
    zero -- one immediate check and an answer -- rather than being swallowed by
    a falsy default, because "look once" is a reasonable thing to ask for.
    """
    if value is None:
        return default
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        raise ValueError(f'timeout must be a number, got {value!r}') from None
    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError(f'timeout must be finite and >= 0, got {value!r}')
    return min(seconds, MAX_TIMEOUT if cap is None else cap)


def _events_eligible(recorder, left: float) -> bool:
    if recorder is None:
        return False
    from . import control, events
    return (events.RUNNING
            and events.held(control._load())
            and events.caught_up(min(CAUGHT_UP_CAP, left)))


READ_INTERVALS = {'element': 0.25, 'text': 0.5, 'settled': INTERVAL}


def _read_probe(name, value, cancel, capture_watch, absent=False):
    from . import a11y, api, image
    from .control import MirrorError

    def invalid(message):
        raise MirrorError('invalid', message)

    if not isinstance(value, dict):
        invalid(f'{name} must be an object')
    if name == 'element':
        if (value.keys() - {'name', 'role', 'app'}
                or any(not isinstance(v, str) or not v.strip() for v in value.values())
                or not (value.get('name') or value.get('role'))):
            invalid('element needs a name or role, with an optional app')
    else:
        key = 'query' if name == 'text' else 'quiet_ms'
        if value.keys() not in ({key, 'region'}, {key, 'window'}):
            invalid(f'{name} needs {key} and exactly one of region or window')
        if 'region' in value:
            region = value['region']
            if (not isinstance(region, list) or len(region) != 4
                    or any(type(v) is not int for v in region) or min(region[2:]) <= 0):
                invalid('region must be [x, y, width, height] with positive dimensions')
        elif not isinstance(value['window'], str) or not value['window'].strip():
            invalid('window must be an address')
        if name == 'text' and (not isinstance(value[key], str) or not value[key].strip()):
            invalid('query must be a non-empty string')
        if name == 'settled' and (type(value[key]) is not int or not 200 <= value[key] <= 3000):
            invalid('quiet_ms must be an integer from 200 to 3000')

    previous, unchanged_since = None, None

    def probe(budget):
        nonlocal previous, unchanged_since
        deadline = time.monotonic() + budget
        if name == 'element':
            found = a11y.look(value, absent=absent, cancel=cancel, deadline=deadline)
            if found['nodes']:
                return True
            withheld = found.get('withheld')
            if (found.get('truncated') or found.get('unreadable') or found.get('content') is False and not withheld) \
                    and not (cancel and cancel.is_set()) and time.monotonic() < deadline:
                raise MirrorError('unavailable', found.get('note') or 'accessibility search was incomplete')
            return WITHHELD if withheld else False

        capture = {key: value[key] for key in ('region', 'window') if key in value}
        capture['_deadline'] = deadline
        if capture_watch is not None:
            capture['_capture_watch'] = lambda: capture_watch(deadline=deadline)
        if name == 'text':
            return bool(api.run('ocr', {**capture, 'find': value['query'], 'limit': 1}, cancel=cancel)['lines'])
        current = api.run('_wait_pixels', capture, cancel=cancel)
        now = time.monotonic()
        fresh = (previous is None or previous['target'] != current['target']
                 or previous['pixels'][:8] != current['pixels'][:8])
        if fresh or image.changed_box(previous['pixels'], current['pixels']) is not None:
            unchanged_since = now
        previous = current
        return now - unchanged_since >= value['quiet_ms'] / 1000

    return probe


def until(args: dict | None = None, *, cancel=None, recorder=None, can_observe=None,
          max_timeout=None, min_interval=None, strict=None, wrap=None) -> dict:
    """Wait on one predicate until it holds, or the deadline passes.

    The keyword arguments after can_observe serve the bounded watch (#145); their
    defaults leave `wait` unchanged. `wrap(name, value, probe)` returns the probe to use.
    """
    args = args or {}
    kinds = PREDICATES.keys() | READ_INTERVALS.keys()
    named = [k for k in kinds if args.get(k) not in (None, '')]
    if len(named) != 1:
        raise ValueError(
            'wait takes exactly one of ' + ', '.join(sorted(kinds))
            + (f'; got {sorted(named)}' if named else '; got none'))

    name = named[0]
    value = args[name]
    if name == 'owner' and value not in OWNERS:
        raise ValueError('owner must be agent, off, pending or handoff')
    absent = bool(args.get('absent'))
    timeout = _timeout(args.get('timeout'), cap=max_timeout)

    rec = recorder if recorder is not None else args.get('_recorder')
    if name in READ_INTERVALS:
        from .control import MirrorError
        if absent and name == 'settled':
            raise MirrorError('invalid', 'absent does not apply to settled')
        probe = _read_probe(name, value, cancel, args.get('_capture_watch'), absent)
    else:
        probe = lambda budget: PREDICATES[name](value, budget)
    if name != 'owner':
        probe = _observed(probe, can_observe)
    if wrap is not None:
        probe = wrap(name, value, probe)
    check, withheld = _held(probe, absent)
    # An element wait names no window (role, name, app), so only text can wake on its window's events.
    window = value.get('window') if name == 'text' and isinstance(value, dict) else None
    started = time.monotonic()
    with _atspi_wake(window, cancel=cancel, budget=timeout) as wake:
        setup = time.monotonic() - started
        result = poll(check, max(0.0, timeout - setup), cancel=cancel,
                      recorder=rec if name in EVENT_PREDICATES else None,
                      interval=max(min_interval or 0, READ_INTERVALS.get(name, INTERVAL)),
                      strict=name in READ_INTERVALS if strict is None else strict,
                      wake=wake)
    if 'waited_ms' in result:
        result['waited_ms'] += int(setup * 1000)
    if result['result'] == 'not_confirmed' and withheld():
        result['withheld'] = True
    # `predicate` sits after `polls`, where it always has.
    return {'result': result.pop('result'), 'polls': result.pop('polls'),
            'predicate': name, **result}


def _window_pid(window: str | None, budget: float = 1) -> int | None:
    from . import atspi_events
    # Without a listener there is nothing to wake on, so skip the window query.
    if not window or not atspi_events.RECORDER.available:
        return None
    try:
        from . import host
        for w in host.windows(timeout=budget):
            if w.get('address') == window:
                pid = w.get('pid')
                return pid if type(pid) is int and pid > 0 else None
    except Exception:
        return None
    return None


@contextlib.contextmanager
def _atspi_wake(window: str | None, *, cancel=None, budget: float = 1.2):
    # Setup comes out of the caller's timeout: at most a quarter of it, never over 1.2 s.
    budget = max(0.0, min(1.2, budget / 4))
    pid = _window_pid(window, budget * 5 / 6) if budget else None
    if pid is None:
        yield None
        return
    from . import atspi_events
    cursor = atspi_events.RECORDER.subscribe(pid, timeout=budget / 6)
    if cursor is None:
        yield None
        return

    def wake(interval: float):
        nonlocal cursor
        cursor = atspi_events.RECORDER.wait_event(cursor, interval, cancel)

    try:
        yield wake
    finally:
        atspi_events.RECORDER.release(pid)


def poll(check, timeout: float, *, cancel=None, recorder=None, interval=INTERVAL, strict=False, wake=None) -> dict:
    """Call `check(budget)` until it is true, or the deadline passes."""
    from .control import MirrorError, PROBE_TIMINGS

    started, polls = time.monotonic(), 0
    via = 'poll'

    def elapsed_ms() -> int:
        return round((time.monotonic() - started) * 1000)

    pause = cancel.wait if cancel else time.sleep
    while not (cancel and cancel.is_set()):
        sample_started = time.monotonic()
        left = timeout - (sample_started - started)
        if strict and left <= 0:
            return {'result': 'not_confirmed', 'polls': polls, 'waited_ms': elapsed_ms(), 'via': via}
        snap = recorder.snapshot() if recorder is not None else None
        polls += 1
        probe_started = time.perf_counter()  # the same clock as the capture timings
        try:
            # Each probe gets only what is left of the caller's budget.
            # host.ctl otherwise allows itself ten seconds, so one slow query
            # could blow a 0.1 s deadline by two orders of magnitude.
            try:
                held = check(left if strict else max(left, 0.1))
            finally:
                # Recorded on failure too, so every capture has its probe.
                if (probes := PROBE_TIMINGS.get()) is not None:
                    probes.append((time.perf_counter() - probe_started) * 1000)
        except Exception as exc:
            if isinstance(exc, MirrorError) and exc.code in {
                    'sensitive', 'not_owner', 'stale_generation', 'cancelled', 'observation_denied'}:
                raise
            if cancel and cancel.is_set():
                break
            if strict and timeout - (time.monotonic() - started) <= 0:
                return {'result': 'not_confirmed', 'polls': polls,
                        'waited_ms': elapsed_ms(), 'via': via}
            # "could not look" must not be reported as "looked and it was not
            # there": a caller that conflates them acts on absent evidence.
            return {'result': 'unavailable', 'polls': polls,
                    'reason': f'{type(exc).__name__}: {exc}'.strip()[:200],
                    'waited_ms': elapsed_ms(), 'via': via}
        if cancel and cancel.is_set():
            break
        if held and (not strict or time.monotonic() - started <= timeout):
            return {'result': 'confirmed', 'polls': polls,
                    'waited_ms': elapsed_ms(), 'via': via}
        left = timeout - (time.monotonic() - started)
        if left <= 0:
            return {'result': 'not_confirmed', 'polls': polls,
                    'waited_ms': elapsed_ms(), 'via': via}
        if _events_eligible(recorder, left):
            if cancel and cancel.is_set():
                break
            left = timeout - (time.monotonic() - started)
            if left <= 0:
                return {'result': 'not_confirmed', 'polls': polls,
                        'waited_ms': elapsed_ms(), 'via': via}
            via = 'events'
            recorder.wait_for(snap, min(EVENT_WAIT, left))
        else:
            if cancel and cancel.is_set():
                break
            left = timeout - (time.monotonic() - started)
            if left <= 0:
                return {'result': 'not_confirmed', 'polls': polls,
                        'waited_ms': elapsed_ms(), 'via': via}
            via = 'poll'
            delay = max(0, interval - (time.monotonic() - sample_started)) if strict else interval
            (wake or pause)(min(delay, left))
    return {'result': 'cancelled', 'polls': polls, 'waited_ms': elapsed_ms(), 'via': via}
