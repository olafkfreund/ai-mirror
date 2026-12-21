"""Say one short text aloud with local piper TTS, for as long as the grant lasts."""
from __future__ import annotations

import json
import math
import os
import secrets
import select
import subprocess
import time
import unicodedata
from collections import deque
from contextlib import contextmanager
from pathlib import Path

from . import control, guard
from .control import MirrorError

MAX_TEXT = 300
MAX_PCM_SECONDS = 30
SYNTHESIS_TIMEOUT = 8
PLAYBACK_GRACE = 2
TOTAL_TIMEOUT = 40      # also the claim's lifetime, so a crash blocks nobody for longer
RATE_LIMIT, RATE_WINDOW = 10, 60
POLL = 0.05
CHUNK = 64 * 1024

_recent = deque(maxlen=RATE_LIMIT)   # claim times in this process; touched only under the control lock


def _unavailable(reason):
    return MirrorError('unavailable', reason)


def _path():
    return control.root() / 'speech.json'


def _load():
    try:
        value = json.loads(_path().read_text())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _config():
    piper, voice = os.environ.get('AI_MIRROR_PIPER'), os.environ.get('AI_MIRROR_PIPER_VOICE')
    if os.environ.get('AI_MIRROR_SPEECH') != '1' or not piper or not voice:
        raise _unavailable('speech is not enabled on this host')
    try:
        rate = json.loads(Path(f'{voice}.json').read_text())['audio']['sample_rate']
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise _unavailable('the voice has no readable sample rate') from exc
    if type(rate) is not int or rate <= 0:
        raise _unavailable('the voice has no readable sample rate')
    return piper, voice, rate


def _claim(state, generation):
    """Take the host's single speech slot; returns the claim id and its monotonic start."""
    with control.locked('control'):
        started, wall = control.monotonic(), time.time()
        current = _load()
        # Admission uses the monotonic deadline: a wall-clock step must not let a second player in.
        deadline = current.get('deadline')
        if type(deadline) in (int, float) and started < deadline and control._holder_running(current):
            raise MirrorError('busy', f'speech in progress; try again in {math.ceil(deadline - started)} s')
        if len(_recent) == RATE_LIMIT and started - _recent[0] < RATE_WINDOW:
            wait = math.ceil(RATE_WINDOW - (started - _recent[0]))
            raise MirrorError('busy', f'at most {RATE_LIMIT} utterances a minute; try again in {wait} s')
        claim = secrets.token_hex(12)
        control.atomic_write_json(_path(), {
            'id': claim, 'pid': os.getpid(), 'start': control.proc_start(os.getpid()),
            'generation': generation, 'instance': state['instance'], 'holder': state['held_by'],
            'expires': wall + TOTAL_TIMEOUT, 'deadline': started + TOTAL_TIMEOUT, 'phase': 'synthesizing'})
        _recent.append(started)
    return claim, started


def _playing(claim):
    """The overlay's badge is for sound, not for a synthesizer that may never produce any."""
    with control.locked('control'):
        current = _load()
        if current.get('id') == claim:
            control.atomic_write_json(_path(), {**current, 'phase': 'playing'})


def _release(claim):
    with control.locked('control'):
        if _load().get('id') == claim:
            _path().unlink(missing_ok=True)


def _spawn(argv):
    guard.check('speech._spawn', 'speech._spawn')
    process = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, bufsize=0, close_fds=True)
    os.set_blocking(process.stdin.fileno(), False)
    os.set_blocking(process.stdout.fileno(), False)
    return process


def _stop(process):
    try:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=0.25)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=1)
    finally:
        process.stdin.close()
        process.stdout.close()


class _Lost(Exception):
    """The grant looks gone; stop the child before the real gate runs its slow revocation cleanup."""


def _check(generation, cancel):
    if cancel is not None:
        cancel.check()
    state = control._load()     # a plain read: require_agent restores accessibility before it raises
    deadline = state.get('idle_deadline')
    if (state.get('owner') != 'agent' or state.get('generation') != generation
            or type(deadline) in (int, float) and control.monotonic() >= deadline):
        raise _Lost
    control.require_agent(generation)


def _gate(generation):
    control.require_agent(generation)   # raises with the real reason, then cleans up
    raise MirrorError('not_owner', 'control changed while speaking')


@contextmanager
def _child(argv, generation, cancel):
    try:
        _check(generation, cancel)
    except _Lost:
        _gate(generation)
    process = _spawn(argv)
    try:
        yield process
    except _Lost:
        _stop(process)
        _gate(generation)
    finally:
        _stop(process)


def _turn(generation, cancel, deadline, reader=None, writer=None):
    """One bounded wait; True when the given pipe is ready. Raises once the speech must stop."""
    _check(generation, cancel)
    if control.monotonic() >= deadline:
        raise _unavailable('speech took too long')
    readers = [stream for stream in (reader, cancel) if stream is not None]
    readable, writable, _ = select.select(readers, [writer] if writer else [], [], POLL)
    if cancel is not None:
        cancel.check()
    return reader in readable if reader else bool(writable)


def _synthesize(argv, text, limit, generation, cancel, deadline):
    pcm = bytearray()
    with _child(argv, generation, cancel) as piper:
        # At most 1201 bytes: under PIPE_BUF, so an empty pipe takes it whole.
        os.write(piper.stdin.fileno(), text.encode() + b'\n')
        piper.stdin.close()
        ended = False
        while not ended or piper.poll() is None:
            if not _turn(generation, cancel, deadline, reader=None if ended else piper.stdout):
                continue
            data = os.read(piper.stdout.fileno(), CHUNK)
            ended = not data
            pcm += data
            if len(pcm) > limit:
                raise _unavailable(f'the text takes more than {MAX_PCM_SECONDS} s to say; shorten it')
        if piper.poll() != 0 or not pcm:
            _check(generation, cancel)      # a revoked grant explains a killed child better
            raise _unavailable('the speech synthesizer failed')
    return pcm


def _play(argv, pcm, seconds, generation, cancel, overall):
    with _child(argv, generation, cancel) as player:
        deadline = min(overall, control.monotonic() + seconds + PLAYBACK_GRACE)
        left = memoryview(pcm)
        while left:
            if _turn(generation, cancel, deadline, writer=player.stdin):
                try:
                    left = left[os.write(player.stdin.fileno(), left[:CHUNK]):]
                except BlockingIOError:
                    pass
        player.stdin.close()
        while player.poll() is None:
            _turn(generation, cancel, deadline)
        if player.poll() != 0:
            _check(generation, cancel)
            raise _unavailable('audio playback failed')


def say(text, generation, cancel=None):
    """Speak `text`; returns when playback ends. Losing the grant stops it mid-sentence."""
    # Cs: a lone surrogate from JSON has no UTF-8 form to hand to piper.
    if (not isinstance(text, str) or not 1 <= len(text) <= MAX_TEXT
            or any(unicodedata.category(char) in ('Cc', 'Cs') for char in text)):
        raise ValueError(f'text must be 1 to {MAX_TEXT} characters without control characters')
    if type(generation) is not int:
        raise ValueError('generation is required')
    state = control.require_agent(generation)
    piper, voice, rate = _config()
    claim, started = _claim(state, generation)
    try:
        control.require_agent(generation, refresh=True)   # an admitted utterance is activity; polls below never refresh
        who = {'generation': generation, 'holder': state['held_by']}
        control.audit('speak', text=text, **who)
        outcome = 'failed'
        try:
            pcm = _synthesize([piper, '-m', voice, '--output-raw'], text, rate * 2 * MAX_PCM_SECONDS,
                              generation, cancel, started + SYNTHESIS_TIMEOUT)
            _playing(claim)
            _play(['pw-play', '--raw', '--rate', str(rate), '--format', 's16', '--channels', '1', '-'],
                  pcm, len(pcm) / (rate * 2), generation, cancel, started + TOTAL_TIMEOUT)
            outcome = 'done'
        except OSError as exc:
            raise _unavailable(f'speech failed: {exc}') from exc
        except MirrorError as exc:
            if exc.code != 'unavailable':
                outcome = 'stopped'
            raise
        finally:
            control.audit('speak_end', outcome=outcome, **who)
    finally:
        _release(claim)
    return {'ok': True}
