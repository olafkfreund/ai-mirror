"""Read one bounded PCM sample from a verified PipeWire playback monitor or microphone."""
from contextlib import ExitStack
import io
import json
import os
import select
import subprocess
import time
import wave

from . import guard
from .control import MirrorError

RATE = 16000
LINK_TIMEOUT = 2
POLL = 0.05
MAX_EVENT = 8192
MAX_OBJECTS = 4096
KINDS = {'N': 4, 'P': 4, 'L': 5, 'C': 2, 'M': 0}
# Default metadata key, required media class, and the name errors use.
SOURCES = {'playback': ('default.audio.sink', 'Audio/Sink', 'output sink'),
           'microphone': ('default.audio.source', 'Audio/Source', 'input source')}


def unavailable(reason):
    return MirrorError('unavailable', reason)


def _spawn(argv, *, observer=False):
    guard.check('playback._spawn', 'playback._spawn')
    return subprocess.Popen(argv, stdin=subprocess.PIPE if observer else subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL if observer else subprocess.PIPE,
                            bufsize=0, close_fds=True)


def _stop(process, observer=False):
    deadline = time.monotonic() + 1
    try:
        if process.poll() is None:
            if observer:
                process.stdin.close()
            else:
                process.terminate()
            try:
                process.wait(timeout=0.25)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=max(0, deadline - time.monotonic()))
    finally:
        process.stdout.close()
        if observer:
            process.stdin.close()
        else:
            process.stderr.close()


def _unsigned(value):
    if not value.isascii() or not value.isdecimal() or len(value) > 20:
        raise ValueError('invalid PipeWire number')
    return int(value)


def _string(value):
    return None if value == '-' else bytes.fromhex(value).decode('utf-8')


class Graph:
    def __init__(self, child, source='playback'):
        self.child = child
        self.source = source
        _, self.media_class, self.label = SOURCES[source]
        self.buffer = b''
        self.objects = {}
        self.defaults = {}
        self.barriers = 0
        self.target = None
        self.recorder_name = None
        self.recorder_pid = None
        self.recorder = None
        self.client = None
        self.links = None
        self.finishing = False

    def read(self):
        data = os.read(self.child.stdout.fileno(), 16384)
        if not data:
            raise unavailable('PipeWire observer disconnected')
        lines = (self.buffer + data).split(b'\n')
        self.buffer = lines.pop()
        try:
            for line in lines:
                if not line or len(line) > MAX_EVENT:
                    raise ValueError('oversized event')
                self.event(line.decode('ascii').split(' '))
            if len(self.buffer) > MAX_EVENT:
                raise ValueError('oversized event')
        except (ValueError, KeyError, IndexError) as exc:
            raise unavailable('PipeWire observer lost synchronization') from exc

    def event(self, fields):
        event, *data = fields
        if event == 'B' and not data:
            self.barriers += 1
            return
        if event == 'A' and len(data) == 2:
            kind, identifier = data[0], _unsigned(data[1])
            if kind not in KINDS or identifier in self.objects or len(self.objects) >= MAX_OBJECTS:
                raise ValueError('ambiguous PipeWire object')
            self.objects[identifier] = (kind, None)
            if kind == 'M':
                self.defaults[identifier] = None
        elif event == 'R' and len(data) == 1:
            identifier = _unsigned(data[0])
            kind, old = self.objects.pop(identifier)
            if kind == 'M':
                del self.defaults[identifier]
            if self.recorder_name is not None:
                if self.links is None and kind in ('N', 'P', 'L'):
                    raise unavailable('PipeWire graph changed while verifying the recorder')
                if kind == 'L' and old is None:
                    raise unavailable('PipeWire link disappeared before it could be verified')
                if self.links is not None and not self.finishing and (
                        identifier in (self.recorder, self.client) or identifier in self.links
                        or any(identifier in (link[2], link[4]) for link in self.links.values())):
                    raise unavailable('PipeWire recorder topology changed during capture')
                if self.links is not None and kind == 'P' and any(identifier == link[2] for link in self.links.values()):
                    raise unavailable(f'PipeWire {self.label} port disappeared')
        elif event == 'D' and len(data) == 2:
            identifier = _unsigned(data[0])
            if identifier not in self.defaults:
                raise ValueError('unknown PipeWire default metadata')
            raw = _string(data[1])
            value = json.loads(raw) if raw is not None else {}
            self.defaults[identifier] = value.get('name') if isinstance(value, dict) else None
        elif event in ('N', 'P', 'L', 'C') and len(data) == KINDS[event] + 1:
            identifier = _unsigned(data[0])
            kind, old = self.objects[identifier]
            if kind != event:
                raise ValueError('PipeWire object changed type')
            if event == 'L':
                value = tuple(map(_unsigned, data[1:]))
            elif event == 'P':
                value = (_unsigned(data[1]), _unsigned(_string(data[2]) or '0'), _string(data[3]), data[4])
            else:
                value = (_unsigned(data[1]), *map(_string, data[2:]))
            self.objects[identifier] = (kind, value)
            if self.recorder_name is not None:
                if old is not None and old != value and self.links is not None and (
                        identifier in (self.recorder, self.client) or identifier in self.links
                        or any(identifier in (link[2], link[4]) for link in self.links.values())):
                    raise unavailable(f'PipeWire recorder or {self.label} identity changed')
                if self.links is not None and event == 'L' and self.recorder in (value[1], value[3]):
                    if self.links.get(identifier) != value:
                        raise unavailable('PipeWire recorder link changed during capture')
        else:
            raise ValueError('invalid PipeWire observer event')
        if self.target is not None and self.target_node(self.media_class) != self.target:
            raise unavailable(f'Default PipeWire {self.label} changed')

    def target_node(self, media_class):
        names = list(self.defaults.values())
        if len(names) != 1 or not isinstance(names[0], str) or not names[0]:
            raise unavailable(f'Could not verify the default PipeWire {self.label}')
        nodes = [(identifier, info) for identifier, (kind, info) in self.objects.items()
                 if kind == 'N' and info and info[1] == names[0]]
        if len(nodes) != 1 or not nodes[0][1][0] or nodes[0][1][2] != media_class:
            raise unavailable(f'Default PipeWire {self.label} is not a unique live {media_class}')
        identifier, info = nodes[0]
        return identifier, info[0], info[1]

    def monitor_links(self):
        recorders = [identifier for identifier, (kind, info) in self.objects.items()
                     if kind == 'N' and info and info[1] == self.recorder_name]
        if not recorders:
            return None
        if len(recorders) != 1:
            raise unavailable('PipeWire recorder node is ambiguous')
        recorder = recorders[0]
        serial, _, media_class, client = self.objects[recorder][1]
        if not serial or media_class != 'Stream/Input/Audio' or not client:
            raise unavailable('PipeWire recorder identity could not be verified')
        client = _unsigned(client)
        kind, credentials = self.objects.get(client, (None, None))
        if not credentials:
            return None
        if kind != 'C' or not credentials[0] or credentials[1] != str(self.recorder_pid):
            raise unavailable('PipeWire recorder process identity could not be verified')
        links = {}
        for identifier, (kind, info) in self.objects.items():
            if kind != 'L' or not info:
                continue
            link_serial, source, source_port, dest, dest_port = info
            if recorder not in (source, dest):
                continue
            if not link_serial or dest != recorder or source != self.target[0]:
                raise unavailable(f'Recorder linked to a source other than the approved {self.label}')
            out = self.objects.get(source_port, (None, None))[1]
            inp = self.objects.get(dest_port, (None, None))[1]
            if not out or not inp:
                return None
            _, owner, monitor, direction = out
            # Playback is heard only on a monitor port; a microphone must never be one.
            if (owner != source or direction != 'o' or (monitor == 'true') != (self.source == 'playback')
                    or inp[1] != recorder or inp[3] != 'i'):
                raise unavailable(f'Recorder link is not from the approved {self.label} '
                                  + ('monitor' if self.source == 'playback' else 'capture port'))
            links[identifier] = info
        inputs = {identifier for identifier, (kind, info) in self.objects.items()
                  if kind == 'P' and info and info[1] == recorder and info[3] == 'i'}
        connected = {link[4] for link in links.values()}
        return (recorder, client, links) if inputs and connected == inputs and len(links) == len(inputs) else None

    def wait(self, check, cancel, deadline, *streams):
        check()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise unavailable(f'PipeWire {self.source} capture timed out')
        readers = [self.child.stdout, *streams]
        if cancel:
            readers.append(cancel)
        ready, _, _ = select.select(readers, [], [], min(remaining, POLL))
        check()
        return ready

    def sync(self, check, cancel, deadline):
        before = self.barriers
        if self.child.stdin.write(b'S') != 1:
            raise unavailable('Could not synchronize the PipeWire observer')
        while self.barriers == before:
            if self.child.stdout in self.wait(check, cancel, deadline):
                self.read()
        if self.barriers != before + 1:
            raise unavailable('Unexpected PipeWire observer barrier')


def _wave(data):
    result = io.BytesIO()
    with wave.open(result, 'wb') as writer:
        writer.setparams((1, 2, RATE, 0, 'NONE', 'not compressed'))
        writer.writeframes(data)
    return result.getvalue()


def capture(seconds, request_id, check, cancel, scope: ExitStack, source='playback'):
    """Return a WAV and a verifier; keep the graph observer owned by the caller."""
    check()
    observer = _spawn([os.environ.get('AI_MIRROR_PLAYBACK_OBSERVER', 'ai-mirror-playback-observer'),
                       SOURCES[source][0]], observer=True)
    scope.callback(_stop, observer, True)
    graph = Graph(observer, source)
    deadline = time.monotonic() + LINK_TIMEOUT
    # Registry globals arrive first, then the bound node and metadata details.
    graph.sync(check, cancel, deadline)
    graph.sync(check, cancel, deadline)
    graph.target = graph.target_node(graph.media_class)
    graph.recorder_name = f'ai-mirror-{source}-{request_id}'
    props = {'node.name': graph.recorder_name, 'node.dont-fallback': True,
             'node.dont-reconnect': True, 'node.dont-move': True}
    if source == 'playback':
        props['stream.capture.sink'] = True
    # pw-record flushes its default stdout buffer after destroying the links.
    argv = ['stdbuf', '-o0', 'pw-record', '--raw', '--rate', str(RATE), '--format', 's16', '--channels', '1',
            '--sample-count', str(seconds * RATE), '--target', str(graph.target[1]),
            '--properties', json.dumps(props), '-']
    with ExitStack() as recorder_scope:
        check()
        recorder = _spawn(argv)
        recorder_scope.callback(_stop, recorder)
        graph.recorder_pid = recorder.pid
        os.set_blocking(recorder.stdout.fileno(), False)
        errors = [recorder.stderr]
        deadline = time.monotonic() + LINK_TIMEOUT
        while (verified := graph.monitor_links()) is None:
            if graph.child.stdout in graph.wait(check, cancel, deadline):
                graph.read()
        graph.recorder, graph.client, graph.links = verified

        # The observer watches from before recorder creation. Read no PCM
        # until the first complete source-to-recorder topology is verified.
        expected = seconds * RATE * 2
        data = bytearray()
        deadline = time.monotonic() + seconds + 1
        while True:
            ready = graph.wait(check, cancel, deadline, recorder.stdout, *errors)
            if errors and recorder.stderr in ready:
                if os.read(recorder.stderr.fileno(), 1):
                    raise unavailable('PipeWire recorder reported an error')
                errors.clear()
            if recorder.stdout in ready:
                while True:
                    try:
                        chunk = os.read(recorder.stdout.fileno(), min(4096, expected - len(data) + 1))
                    except BlockingIOError:
                        chunk = None
                        break
                    if len(data) + len(chunk) > expected:
                        raise unavailable('PipeWire recorder exceeded the PCM byte limit')
                    data.extend(chunk)
                    if not chunk:
                        if len(data) != expected:
                            raise unavailable('PipeWire recorder returned a short sample')
                        break
                graph.finishing = len(data) == expected
                if chunk == b'':
                    break
            if graph.child.stdout in ready:
                graph.read()
        status = recorder.wait(timeout=max(0, min(0.25, deadline - time.monotonic())))
        # PipeWire 1.6.8 does not mark sample-count completion as drained.
        if status not in (0, 1) or os.read(recorder.stderr.fileno(), 1):
            raise unavailable('PipeWire recorder did not complete normally')

    def verify():
        deadline = time.monotonic() + LINK_TIMEOUT
        graph.sync(check, cancel, deadline)
        graph.sync(check, cancel, deadline)
        if observer.poll() is not None or any(kind == 'L' and info is None for kind, info in graph.objects.values()):
            raise unavailable('Could not verify all PipeWire links before delivery')
        if graph.target_node(graph.media_class) != graph.target:
            raise unavailable(f'PipeWire {graph.label} changed before delivery')
        check()

    verify()
    return _wave(data), verify
