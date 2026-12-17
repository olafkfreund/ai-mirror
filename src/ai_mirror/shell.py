"""Read-only Quickshell queries with fixed IPC targets and no call arguments."""
from __future__ import annotations

import json
import os
import re
import subprocess

from . import privacy

READS = {  # field -> (target, function); no arguments, ever
    'panels':        ('shell', 'openPanels'),
    'notifications': ('notifications', 'count'),
    'dnd':           ('notifications', 'isDnd'),
    'meeting':       ('meeting-mode', 'status'),
    'idle':          ('idle', 'status'),
    'locked':        ('lock', 'isLocked'),
    'nightlight':    ('nightlight', 'status'),
    'osd':           ('osd', 'state'),
    'monitors':      ('omarchy.monitor', 'state'),
    'rebuild':       ('nixarchy.rebuild.bar', 'status'),
    'media':         ('media', 'status'),
}
UNAVAILABLE = 'unavailable'
# The keys meeting-mode reported on p620 (2026-11-02); a key added later is dropped, not passed on.
MEETING = ('active', 'forced', 'suppressed', 'reason', 'updated', 'call', 'callDetected',
           'callApp', 'callTitle', 'callSince', 'since', 'pausedMedia')


def _instance(display: str | None = None) -> int | None:
    """The sole Quickshell on the selected display, if one can be identified."""
    run = subprocess.run(['qs', 'list', '--all'], stdin=subprocess.DEVNULL,
                         capture_output=True, text=True, errors='replace', timeout=2)
    diagnostic = display is not None
    if diagnostic and run.returncode:
        return None
    if display is None:
        display = os.environ.get('WAYLAND_DISPLAY', '')
    want = f'wayland/{display}'
    found = []
    for block in re.split(r'(?m)^Instance ', run.stdout)[1:]:
        connection = re.search(r'^\s*Display connection:\s*(\S+)', block, re.M)
        if connection and connection.group(1) == want:
            pid = re.search(r'^\s*Process ID:\s*(\d+)', block, re.M)
            if pid or diagnostic:
                found.append(int(pid.group(1)) if pid else None)
    return found[0] if len(found) == 1 else None


class NoFunction(RuntimeError):
    """The shell answered, and the target has no such function."""


def _call(pid: int, target: str, function: str) -> str:
    run = subprocess.run(['qs', 'ipc', '--pid', str(pid), 'call', target, function],
                         stdin=subprocess.DEVNULL, capture_output=True, text=True, errors='replace', timeout=2)
    if run.returncode != 0 or not run.stdout.strip():
        # Quickshell's own words for a target that lacks the function; anything else is a failed call.
        said = f"{run.stdout} {getattr(run, 'stderr', None) or ''}"
        raise (NoFunction if 'Function not found' in said else RuntimeError)(f'{target} {function} gave no answer')
    return run.stdout


def _overlay(display: str | None, function: str) -> str:
    """One read-only answer from the overlay. RuntimeError: it has no such function."""
    if not isinstance(display, str) or not display:
        raise ValueError('Selected Hyprland instance did not report a Wayland display')
    try:
        pid = _instance(display)
        if pid is None:
            raise ValueError('Expected exactly one identifiable Quickshell instance on the selected display')
        return _call(pid, 'ai-mirror', function).removesuffix('\n')
    except subprocess.TimeoutExpired as exc:
        raise ValueError('Quickshell confirmation helper query timed out') from exc
    except OSError as exc:
        raise ValueError('Could not run Quickshell to query the confirmation helper') from exc


OLD_OVERLAY = 'Restart the Omarchy shell or refresh the standalone overlay, then rerun doctor'


def confirmation_executable(display: str | None) -> str:
    try:
        return _overlay(display, 'confirmationExecutable')
    except RuntimeError as exc:
        raise ValueError(f'Quickshell did not report the confirmation helper. {OLD_OVERLAY}') from exc


def confirmation_kinds(display: str | None) -> list[str]:
    """The request kinds the running overlay can show. An older overlay has no such function: none.

    Only the shell saying so counts as "no such function". A call that failed
    for another reason proves nothing about the overlay, and raises.
    """
    try:
        return _overlay(display, 'confirmationKinds').split()
    except NoFunction:
        return []
    except RuntimeError as exc:
        raise ValueError('Quickshell did not answer the confirmation kinds query') from exc


def _parse(text: str):
    text = text.strip()
    try:
        return json.loads(text)
    except ValueError:
        pass
    if text in ('true', 'on'):
        return True
    if text in ('false', 'off'):
        return False
    return int(text) if text.isdigit() else text


def _media(v):
    if not isinstance(v, dict):
        return UNAVAILABLE
    return {'player': v.get('identity'), 'playing': bool(v.get('playing'))}


def _meeting(v):
    if not isinstance(v, dict):
        return UNAVAILABLE
    kept = {k: v[k] for k in MEETING if k in v}
    found = privacy.kind(str(v.get('callApp') or ''), str(v.get('callTitle') or ''))
    return {**kept, 'callTitle': f'<withheld: {found}>'} if found else kept


REDUCE = {'media': _media, 'meeting': _meeting}


def state() -> dict:
    try:
        pid = _instance()
    except (OSError, subprocess.SubprocessError):
        pid = None
    if pid is None:
        return {**dict.fromkeys(READS, UNAVAILABLE), 'note': 'no Quickshell instance on this display'}
    out, hung = {}, False
    for field, (target, function) in READS.items():
        if hung:  # one timeout means the shell is stuck: 2 s each for the rest would stall the caller
            out[field] = UNAVAILABLE
            continue
        try:
            out[field] = REDUCE.get(field, lambda v: v)(_parse(_call(pid, target, function)))
        except subprocess.TimeoutExpired:
            hung, out[field] = True, UNAVAILABLE
        except Exception:
            out[field] = UNAVAILABLE
    return out
