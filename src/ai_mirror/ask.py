"""One yes-or-no question to the person at the keyboard before a risky action (#144)."""
from __future__ import annotations

import json
import os
import secrets
import time

from . import audio, control
from .audio import _check_cancel, _matches, _wait
from .control import MirrorError

TIMEOUT = 30
NAME_LIMIT = 80


def _path():
    return control.root() / 'ask.json'


def _load():
    try:
        value = json.loads(_path().read_text())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def taken() -> bool:
    """Whether the one answer slot is in use. Call under locked('control').

    The slot stays taken until its own waiter has read the answer, whatever the
    phase. A file past its deadline, or one that cannot be read, is stale: its
    waiter is gone or about to refuse, so it is removed here and does not block.
    """
    if not _path().exists():
        return False
    deadline = _load().get('deadline')
    if type(deadline) in (int, float) and control.monotonic() < deadline:
        return True
    _path().unlink(missing_ok=True)      # (the lock is held, so the file read is the file removed)
    return False


def _audit(event, request, fields):
    # Never the name and never the reason: both can carry what is on screen.
    control.audit(event, request=request['id'], generation=request['generation'],
                  rule=request['rule'], role=request['role'], **fields)


def ui(action, request_id, via=None, key=None, mods=None):
    """Private CLI entry point used by the dialog. Sets the phase; only the waiter deletes."""
    if action not in ('confirm', 'deny'):
        raise ValueError('unknown ask UI action')
    if via not in ('dialog-key', 'dialog-click'):
        raise ValueError('via must be dialog-key or dialog-click')
    if (key is not None or mods is not None) and via != 'dialog-key':
        raise ValueError('key and mods go with via=dialog-key')
    if any(x is not None and (type(x) is not int or x < 0) for x in (key, mods)):
        raise ValueError('key and mods must be non-negative integers')
    with control.locked('control'):
        request = _load()
        if request.get('id') != request_id or not _matches(request, control._load()):
            raise MirrorError('not_owner', 'this question no longer belongs to the active grant')
        if request.get('phase') != 'pending' or control.monotonic() >= request['deadline']:
            raise MirrorError('bad_request', 'this question expired or was already answered')
        request['phase'] = 'approved' if action == 'confirm' else 'denied'
        control.atomic_write_json(_path(), request)
    _audit('ask-confirmed' if action == 'confirm' else 'ask-denied', request,
           control._answer_fields(request, via, key, mods))
    return {'ok': True}


def action(what, generation, cancel=None, *, unattended=False):
    """Ask the owner; return on yes, raise `declined` on no or no answer. The grant is kept.

    An unattended server has nobody to ask: it refuses at once and shows no dialog.
    """
    if type(generation) is not int:
        raise ValueError('generation is required')
    if not isinstance(what, dict) or any(type(what.get(k)) is not str for k in ('rule', 'role', 'name', 'reason')):
        raise ValueError('an ask needs rule, role, name and reason as text')
    _check_cancel(cancel)
    # Held virtual input must not carry into the human prompt.
    control.require_agent(generation)
    control.HELPER.cancel()
    if unattended:
        refused = {'id': secrets.token_hex(12), 'generation': generation, 'by': 'agent',
                   'rule': what['rule'], 'role': what['role']}
        _audit('ask-denied', refused, control._answer_fields(refused, 'unattended'))
        raise MirrorError('declined', 'this needs a yes from the person at the keyboard, and an unattended '
                                      'session has nobody to ask; it was not done and the grant is kept')
    request_id = secrets.token_hex(12)
    # The lock covers the read-check-write only, never the wait.
    with control.locked('control'):
        state = control._load()
        control._require_locked(state, generation)
        _check_cancel(cancel)
        if taken() or audio.pending():
            raise MirrorError('busy', 'another question is waiting for the person at the keyboard; try again')
        deadline = control.monotonic() + TIMEOUT
        request = {'id': request_id, 'generation': generation, 'instance': state['instance'],
                   'holder': state['held_by'], 'by': 'agent', 'rule': what['rule'], 'role': what['role'],
                   'name': what['name'][:NAME_LIMIT], 'reason': what['reason'], 'phase': 'pending',
                   'expires': time.time() + TIMEOUT, 'deadline': deadline}
        control.atomic_write_json(_path(), request)
    _audit('ask', request, {'by': 'agent', 'pid': os.getpid()})
    answer = None
    try:
        while control.monotonic() < deadline:
            _check_cancel(cancel)
            control.require_agent(generation)        # (no refresh: a wait does not extend the idle limit)
            current = _load()
            if current.get('id') != request_id or current.get('phase') != 'pending':
                break
            _wait(cancel)
    finally:
        with control.locked('control'):
            current = _load()
            if current.get('id') == request_id:
                answer = current.get('phase')
                _path().unlink(missing_ok=True)
    if answer == 'approved':
        return
    if answer != 'denied':
        _audit('ask-denied', request, control._answer_fields(request, 'timeout'))
    raise MirrorError('declined', 'the person at the keyboard did not allow this; the grant is kept'
                      if answer == 'denied' else
                      'nobody answered in time, so this was not done; the grant is kept')
