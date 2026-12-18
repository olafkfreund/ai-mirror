"""What happened on the desktop between calls (#95): Hyprland's socket2 lines,
kept in memory while this server's agent holds control, and only then."""
from __future__ import annotations

import fcntl
import json
import os
import select
import socket
import struct
import subprocess
import termios
import threading
import time
from collections import deque

from . import control, host, privacy

CAP = 300
SIZE = 512
# event -> (fields in its data, index of the class, index of the title)
TITLED = {'activewindow': (2, 0, 1), 'openwindow': (4, 2, 3)}

RUNNING = False
CONNECTED = False  # an empty list from a reader that cannot connect would read as "nothing happened"
SOCKET = None  # the reader's connection, for caught_up()
BUSY = False  # events were taken off SOCKET and are not all recorded yet


def parse(line: str) -> tuple[str, str] | None:
    name, sep, data = line.rstrip('\r\n').partition('>>')
    # Not capped here: a private-browsing marker sits at the end of a long title,
    # so redact sees the whole line and add() caps what is stored.
    return (name, data) if sep else None


def _addr(a: str) -> str:
    return a[2:] if a.startswith('0x') else a


def _withhold(name: str, data: str, classes: dict) -> tuple[str, bool | None]:
    """The data fit to store, and whether a title was withheld from it.

    The verdict is None when there was no title to judge. Titles contain commas, hence maxsplit.
    """
    if name == 'screencastv2':
        parts = data.split(',', 2)  # state, owner (0 monitor, 1 window), name
        return (f'{parts[0]},1,<withheld>', True) if len(parts) == 3 and parts[1] == '1' else (data, None)
    if name == 'windowtitlev2':
        addr, _, title = data.partition(',')
        if _addr(addr) not in classes:
            return f'{addr},<withheld: unknown window>', True
        found = privacy.kind(classes[_addr(addr)], title)
        return f'{addr},<withheld: {found}>' if found else data, bool(found)
    if name not in TITLED:
        return data, None
    n, ci, ti = TITLED[name]
    parts = data.split(',', n - 1)
    if len(parts) < n:
        return data, None
    found = privacy.kind(parts[ci], parts[ti])
    if found:
        parts[ti] = f'<withheld: {found}>'
    return ','.join(parts), bool(found)


def redact(name: str, data: str, classes: dict) -> str:
    return _withhold(name, data, classes)[0]


def held(state: dict) -> bool:
    return control.holds_grant(state, mcp=True)


class Recorder:
    def __init__(self):
        self.lock = threading.Lock()
        self._cond = threading.Condition(self.lock)
        self.ring: deque = deque(maxlen=SIZE)
        self.seq = 0
        self.epoch = 0
        self.generation = None  # None = not recording
        self.classes: dict = {}
        self.base = 0  # seq when this grant's recording started
        # (namespace, mapped_under) per layer close this grant; not in the ring, so overflow cannot lose one
        self.closed: list = []
        self.layer_generation = None
        self.layers_lost = False

    def add(self, name: str, data: str, policy=None, private: bool | None = None) -> None:
        current = control.read_observation_policy()
        if current['mode'] == 'paused' or policy is not None and current != policy:
            return
        with self._cond:
            self.seq += 1
            entry = {'seq': self.seq, 'ms': int(time.time() * 1000), 'event': name, 'data': data[:CAP]}
            if private is not None:
                entry['private'] = private  # the cap can cut the withheld marker out of data
            self.ring.append(entry)
            self._cond.notify_all()

    def gap(self, reason: str) -> None:
        with self.lock:
            self.layers_lost = True
        self.add('gap', reason)
        with self._cond:
            self._cond.notify_all()

    def cursor(self) -> int:
        return self.seq

    def snapshot(self) -> tuple[int, int]:
        with self.lock:
            return (self.seq, self.epoch)

    def wait_for(self, snap: tuple[int, int], timeout: float) -> bool:
        with self._cond:
            return self._cond.wait_for(lambda: (self.seq, self.epoch) != snap, timeout=max(0.0, timeout))

    def clear(self, generation, layer_generation=None) -> None:
        with self._cond:
            self.ring.clear()
            self.classes = {}
            layer_generation = generation if layer_generation is None else layer_generation
            if self.layer_generation != layer_generation:
                self.closed = []
                self.layers_lost = False
                self.layer_generation = layer_generation
            self.generation = generation
            self.base = self.seq
            self.epoch += 1
            self._cond.notify_all()

    def closed_layers(self, generation) -> list | None:
        with self.lock:
            if generation is None or generation != self.layer_generation:
                return []
            return None if self.layers_lost else list(self.closed)

    def since(self, cursor: int, limit: int) -> dict:
        with self.lock:
            # A cursor from before this grant means "from its start", not a loss;
            # one past seq is from another server life, so it cannot be trusted.
            start = max(cursor, self.base)
            oldest = self.ring[0]['seq'] if self.ring else self.seq + 1
            got = [dict(e) for e in self.ring if e['seq'] > start][:limit]
            return {'events': got, 'next': got[-1]['seq'] if got else self.seq,
                    'dropped': cursor > self.seq or start < oldest - 1}


def seed() -> dict:
    # hyprctl directly, not host.windows(): its retry calls host.resolve(), whose
    # on_switch stops HELPER and writes state from this thread.
    try:
        out = subprocess.run(['hyprctl', 'clients', '-j'], capture_output=True, text=True, timeout=2).stdout
        return {_addr(w['address']): w.get('class', '') for w in json.loads(out)}
    except Exception:
        return {}


def mapped_under(namespace: str) -> frozenset | None:
    """Addresses of the layers mapped under this namespace now, or None if that cannot be read."""
    # hyprctl directly, as in seed().
    try:
        out = subprocess.run(['hyprctl', 'layers', '-j'], capture_output=True, text=True, timeout=1).stdout
        return frozenset(layer['address'] for monitor in json.loads(out).values()
                         for layers in monitor['levels'].values() for layer in layers
                         if layer['namespace'] == namespace)
    except Exception:
        return None


def _layer_generation(state, recording):
    handoff = (state.get('owner') == 'handoff' and control.SERVER is not None
               and state.get('held_by') == control.SERVER and state.get('instance') == os.environ.get(host.SIG))
    if recording or handoff:
        return state.get('grant_generation', state.get('generation'))


def _sync(rec, state, recording):
    generation = state.get('generation') if recording else None
    # Layer continuity follows the original grant even while the public event ring is off.
    layers = _layer_generation(state, recording)
    if rec.generation != generation or rec.layer_generation != layers:
        rec.clear(generation, layers)
        if recording:
            rec.classes = seed()


def feed(line: str, state: dict, recorder: 'Recorder | None' = None) -> None:
    rec = recorder or RECORDER
    policy = control.read_observation_policy()
    recording = held(state)
    _sync(rec, state, recording)
    if not recording and rec.layer_generation is None:
        return
    parsed = parse(line)
    if not parsed:
        return
    name, data = parsed
    if not recording and (name != 'closelayer' or not any(
            namespace == data for _, namespace in state.get('baseline_surfaces') or [])):
        return
    if name == 'closelayer':
        mapped = mapped_under(data)  # outside the lock: it can take a second
        with rec.lock:
            rec.closed.append((data, mapped))
    if not recording:
        return
    if name == 'openwindow':
        parts = data.split(',', 3)
        if len(parts) == 4:
            rec.classes[_addr(parts[0])] = parts[2]
    elif name == 'closewindow':
        rec.classes.pop(_addr(data), None)
    safe, private = _withhold(name, data, rec.classes)
    rec.add(name, safe, policy, private)


RECORDER = Recorder()


def _path() -> str:
    runtime = os.environ.get('XDG_RUNTIME_DIR') or f'/run/user/{os.getuid()}'  # as control does
    return f'{runtime}/hypr/{os.environ.get(host.SIG, "")}/.socket2.sock'


def pump(sock, recorder: Recorder) -> None:
    """Feed lines until EOF. The timeout lets a revoked grant clear the ring while idle."""
    global BUSY
    buf = b''
    while True:
        if not select.select([sock], [], [], 1)[0]:
            state = control._load()
            if not held(state):
                _sync(recorder, state, False)
            continue
        BUSY = True  # before recv: caught_up() must never see the bytes in neither place
        chunk = sock.recv(4096)
        if not chunk:
            return
        buf += chunk
        *lines, buf = buf.split(b'\n')
        for line in lines:
            feed(line.decode('utf-8', 'replace'), control._load(), recorder)
        BUSY = bool(buf)  # half an event is still an unread one


def caught_up(timeout: float = 0.25) -> bool:
    """Whether the reader has recorded everything Hyprland has sent, waiting up to `timeout` for it.

    Residual: this sees only what has reached our socket. An event Hyprland has not
    written yet -- its client queue was full, say -- is invisible here.
    """
    deadline = time.monotonic() + timeout
    while True:
        try:
            unread, = struct.unpack('i', fcntl.ioctl(SOCKET.fileno(), termios.FIONREAD, bytes(4)))
        except (AttributeError, OSError, ValueError):
            return False  # not connected, or closed just now
        if not unread and not BUSY:  # in this order: pump sets BUSY before it takes bytes off
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.005)


def _connect():
    sock = socket.socket(socket.AF_UNIX)
    try:
        sock.connect(_path())
    except BaseException:
        sock.close()
        raise
    return sock


def _session(recorder: Recorder, connect=_connect) -> None:
    global CONNECTED, SOCKET, BUSY
    sock = connect()
    try:
        state = control._load()
        layers = _layer_generation(state, held(state))
        if layers is not None:
            with recorder.lock:
                recorder.layer_generation = layers
                recorder.layers_lost = True
        SOCKET, BUSY, CONNECTED = sock, False, True
        pump(sock, recorder)
    finally:
        SOCKET, BUSY, CONNECTED = None, False, False
        sock.close()
        if recorder.generation is not None:
            recorder.gap('Hyprland event socket lost')
        else:
            with recorder.lock:
                recorder.layers_lost = True


def _loop() -> None:
    while True:
        try:
            _session(RECORDER)
        except Exception:
            pass
        # No host.resolve() here: its on_switch stops HELPER and writes state, which
        # belongs to the main thread. A restart revokes the grant, and the main
        # thread's next hyprctl call repoints the environment this reads.
        time.sleep(1)


def start() -> None:
    global RUNNING
    if RUNNING:
        return
    RUNNING = True
    threading.Thread(target=_loop, daemon=True, name='ai-mirror-events').start()
