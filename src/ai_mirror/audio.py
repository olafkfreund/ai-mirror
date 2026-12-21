"""Consent and visibility for one short desktop playback sample."""
from __future__ import annotations

import json
import os
import secrets
import subprocess
import time
from contextlib import contextmanager

from . import control, host
from .control import MirrorError

CONSENT_TIMEOUT = 15
INDICATOR_TIMEOUT = 2


def _path():
    return control.root() / 'audio.json'


def _load():
    try:
        value = json.loads(_path().read_text())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _matches(request, state):
    return (state.get('owner') == 'agent' and request.get('generation') == state.get('generation')
            and request.get('holder') == state.get('held_by')
            and request.get('instance') == state.get('instance') == os.environ.get(host.SIG)
            and control._ended(state) is None)


def _check_cancel(cancel):
    if cancel:
        cancel.check()


def _wait(cancel):
    (cancel.wait if cancel else time.sleep)(0.05)


def _overlay_mapped(pid):
    try:
        rows = json.loads(host.ctl('layers', '-j', timeout=0.5))
        return any(layer.get('namespace') == 'omarchy-ai-mirror-frame' and layer.get('pid') == pid
                   for monitor in rows.values() for layer in monitor['levels'].get('2', [])
                   if layer.get('w', 0) > 0 and layer.get('h', 0) > 0)
    except (AttributeError, KeyError, OSError, RuntimeError, TypeError, ValueError, subprocess.SubprocessError):
        return False


def pending():
    """A playback question the person has not answered yet. Call under locked('control')."""
    request = _load()
    deadline = request.get('deadline')
    return (request.get('phase') == 'pending' and type(deadline) in (int, float)
            and control.monotonic() < deadline)


def ui(action, request_id, source='playback'):
    """Private CLI entry point used by the real overlay's command process.

    The overlay names the source it showed; an overlay older than the microphone
    names none, so it can approve and show playback only (fails closed, #141)."""
    pid = os.getppid()
    overlay = {'pid': pid, 'start': control.proc_start(pid)}
    if not overlay['start']:
        raise MirrorError('unavailable', 'audio overlay process is unavailable')
    if action == 'visible' and not _overlay_mapped(pid):
        raise MirrorError('unavailable', 'audio indicator is not mapped')
    with control.locked('control'):
        request = _load()
        if request.get('id') != request_id or not _matches(request, control._load()):
            raise MirrorError('not_owner', 'audio request no longer belongs to the active grant')
        if action != 'deny' and request.get('source', 'playback') != source:
            raise MirrorError('bad_request', 'the overlay did not show this audio source; update the overlay')
        if action in ('confirm', 'deny'):
            if request.get('phase') != 'pending' or control.monotonic() >= request['deadline']:
                raise MirrorError('bad_request', 'audio request expired')
            request.update(phase='approved' if action == 'confirm' else 'denied', overlay=overlay)
        elif action == 'visible':
            if request.get('phase') != 'approved' or request.get('overlay') != overlay:
                raise MirrorError('bad_request', 'audio indicator is not associated with this request')
            request['visible_at'] = control.monotonic()
        else:
            raise ValueError('unknown audio UI action')
        control.atomic_write_json(_path(), request)
    return {'ok': True}


def require_visible(request_id, generation, cancel=None):
    _check_cancel(cancel)
    control.require_agent(generation)
    current = _load()
    if (current.get('id') != request_id or current.get('phase') != 'approved'
            or not control._holder_running(current.get('overlay'))
            or control.monotonic() - current.get('visible_at', 0) >= INDICATOR_TIMEOUT):
        raise MirrorError('unavailable', 'desktop playback indicator was lost')


SOURCES = {'playback': 'desktop playback capture', 'microphone': 'microphone recording'}


@contextmanager
def consent(seconds, generation, cancel=None, source='playback'):
    if type(seconds) is not int or not 1 <= seconds <= 5:
        raise ValueError('seconds must be an integer from 1 through 5')
    if type(generation) is not int:
        raise ValueError('generation is required')
    if source not in SOURCES:
        raise ValueError('source must be playback or microphone')
    what = SOURCES[source]
    _check_cancel(cancel)
    if control.SERVER is None:
        raise MirrorError('not_owner', 'audio needs an MCP-owned grant')
    # Held virtual input must not carry into the human prompt.
    control.require_agent(generation)
    control.HELPER.cancel()
    request_id = secrets.token_hex(12)
    with control.locked('control'):
        state = control._load()
        control._require_locked(state, generation)
        _check_cancel(cancel)
        from . import ask          # (here, not at the top: ask imports this module)
        if ask.taken():            # one dialog, so one question at a time (#144)
            raise MirrorError('busy', 'another question is waiting for the person at the keyboard; try again')
        deadline = control.monotonic() + CONSENT_TIMEOUT
        request = {'id': request_id, 'generation': generation, 'instance': state['instance'],
                   'holder': state['held_by'], 'seconds': seconds, 'source': source, 'phase': 'pending',
                   'expires': time.time() + CONSENT_TIMEOUT, 'deadline': deadline}
        control.atomic_write_json(_path(), request)
    try:
        while control.monotonic() < deadline:
            _check_cancel(cancel)
            control.require_agent(generation)
            current = _load()
            if current.get('id') != request_id or current.get('phase') == 'denied':
                raise MirrorError('not_owner', f'{what} was denied')
            if current.get('phase') == 'approved' and 'visible_at' in current:
                require_visible(request_id, generation, cancel)
                yield request_id
                return
            _wait(cancel)
        raise MirrorError('not_owner', f'{what} confirmation expired')
    finally:
        with control.locked('control'):
            if _load().get('id') == request_id:
                _path().unlink(missing_ok=True)
