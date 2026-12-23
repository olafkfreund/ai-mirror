"""Content-free AT-SPI notifications for the subscribing parent process."""
from collections import deque
from dataclasses import dataclass
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import threading
import time

from . import a11y, control, events, guard, privacy


KINDS = {**{'object:state-changed:' + state: 'state:' + state
            for state in ('checked', 'pressed', 'expanded', 'selected')},
         'object:state-changed:focused': 'focus', 'object:text-changed:insert': 'text',
         'object:text-changed:delete': 'text', 'object:property-change:accessible-name': 'name',
         'window:create': 'window:create', 'window:activate': 'window:activate'}


def _event_line(Atspi, event, pid, epoch):
    kind = KINDS[event.type]
    source = node = event.source
    app = source.get_application()
    if app is None or source == app:
        return None
    parts = []
    for _ in range(32):
        role_id = node.get_role()
        role = Atspi.Role.get_name(role_id)
        if not role or role in ('unknown', 'invalid'):
            return None
        password = role_id == Atspi.Role.PASSWORD_TEXT or a11y._is_password(role)
        if not parts:
            source_role, source_password = role, password
        elif password:
            return None
        index = node.get_index_in_parent()
        if index < 0:
            return None
        parts.append(str(index))
        parent = node.get_parent()
        if parent == app:
            if role not in ('frame', 'window', 'dialog', 'alert', 'file chooser'):
                return None
            break
        if parent is None:
            return None
        node = parent
    else:
        return None
    # Not get_name(): it gives '' for a name it could not read, and here also a cached one. This raises (#172).
    if privacy.kind(a11y._direct(app, 'Name'), a11y._direct(node, 'Name')):
        return None
    row = dict(kind=kind, pid=pid, epoch=epoch)
    if source_password:
        return row
    # GTK applications can report no parent. a11y node IDs use the registry's desktop order.
    desktop = Atspi.get_desktop(0)
    index = next((i for i in range(desktop.get_child_count())
                  if desktop.get_child_at_index(i) == app), None)
    if index is None:
        return None
    row.update(t=int(time.monotonic() * 1000), window=f'{index}.{parts[-1]}',
               element=[pid, '.'.join([str(index), *reversed(parts)]), source_role])
    if event.type.startswith('object:state-changed:'):
        row['detail'] = int(event.detail1)
    return row


def main(Atspi=None, GLib=None):
    try:
        if Atspi is None:
            import gi
            gi.require_version('Atspi', '2.0')
            from gi.repository import Atspi, GLib
        available = Atspi.init() == 0
    except Exception:
        available = False
    if not available:
        try:
            print('{"unavailable": true}', flush=True)
        except BrokenPipeError:
            pass
        return

    watched, counts = {}, {}
    registered = []
    dropped = 0

    def write(line):
        try:
            print(line, flush=True)
        except BrokenPipeError:
            Atspi.event_quit()

    def report():
        nonlocal dropped
        counts.clear()
        if dropped:
            write(json.dumps({'dropped': dropped}))
            dropped = 0
        return True

    def event_received(event, *_):
        nonlocal dropped
        try:
            pid = event.source.get_process_id()
            if pid not in watched:
                return
            if counts.get(pid, 0) >= 200:
                dropped += 1
                return
            counts[pid] = counts.get(pid, 0) + 1
            row = _event_line(Atspi, event, pid, watched[pid])
        except Exception:
            return  # A disappearing accessible cannot establish a safe identity.
        if row is not None:
            write(json.dumps(row))

    listener = Atspi.EventListener.new(event_received, None)

    def deregister():
        while registered:
            listener.deregister(registered.pop())

    pending = b''

    def read_commands(fd, condition):
        nonlocal pending
        try:
            chunk = os.read(fd, 4096)
            if not chunk:
                Atspi.event_quit()
                return False
            *lines, pending = (pending + chunk).split(b'\n')
            for line in lines:
                match line.split():
                    case [b'watch', raw_pid, raw_epoch]:
                        pid, epoch = int(raw_pid), int(raw_epoch)
                        if not watched:
                            for name in KINDS:
                                if not listener.register(name):
                                    Atspi.event_quit()
                                    return False
                                registered.append(name)
                        watched[pid] = epoch
                        write(f'ready {epoch}')
                    case [b'unwatch', raw_pid]:
                        watched.pop(int(raw_pid), None)
                    case [b'off']:
                        watched.clear()
                if not watched:
                    deregister()
        except Exception:
            Atspi.event_quit()
            return False
        return True

    fd = sys.stdin.fileno()
    GLib.io_add_watch(fd, GLib.PRIORITY_DEFAULT, GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR,
                      read_commands)
    GLib.timeout_add(1000, report)
    try:
        Atspi.event_main()
    finally:
        deregister()


@dataclass
class _Watch:
    epoch: int
    users: int = 1
    ready: bool = False


class Recorder:
    def __init__(self):
        self.cond = threading.Condition()
        self.ring = deque(maxlen=1024)
        self.watched = {}
        self.leases = threading.local()
        self.epoch = self.seq = 0
        self.grant = self.proc = self.thread = None
        self.available = False

    def close(self):
        with self.cond:
            self.available = False
            self.watched.clear()
            self.ring.clear()
            self.cond.notify_all()
            if self.proc:
                self.proc.stdin.close()

    def _send(self, line):
        try:
            os.write(self.proc.stdin.fileno(), (line + '\n').encode())
        except OSError:
            self.close()

    def _sync(self):
        state = control._load()
        grant = None
        if events.held(state):
            policy = control.read_observation_policy()
            if policy['mode'] != 'paused':
                grant = (state['generation'], policy)
        if self.grant != grant:
            if self.grant is not None:
                self.watched.clear()
                self.ring.clear()
                self.epoch += 1
                self._send('off')
                self.cond.notify_all()
            self.grant = grant
        return self.available and grant is not None

    def _line(self, line):
        with self.cond:
            allowed = self._sync()
            if line.startswith(b'ready '):
                for watch in self.watched.values():
                    if watch.epoch == int(line[6:]):
                        watch.ready = True
                        self.cond.notify_all()
                return
            row = json.loads(line)
            if row.get('unavailable') is True:
                self.close()
                return
            watch = self.watched.get(row.get('pid'))
            if allowed and watch and watch.ready and row.get('epoch') == watch.epoch:
                self.seq += 1
                self.ring.append((self.seq, row))
                self.cond.notify_all()

    def _read(self):
        pending = b''
        try:
            while self.available:
                if select.select([self.proc.stdout], [], [], 0.5)[0]:
                    chunk = os.read(self.proc.stdout.fileno(), 8192)
                    if not chunk:
                        break
                    *lines, pending = (pending + chunk).split(b'\n')
                    for line in lines:
                        if not self.available:
                            return
                        self._line(line)
                with self.cond:
                    if self.available:
                        self._sync()
        except Exception:
            pass  # A failed listener disables confirmation for this server.
        finally:
            self.close()
            self.proc.stdout.close()
            self.proc.wait()

    def subscribe(self, pid, timeout=0.2):
        """Return a ready cursor. The subscribing request thread releases it in finally."""
        with self.cond:
            if type(pid) is not int or pid <= 0 or not self.available or not self._sync():
                return None
            watch = self.watched.get(pid)
            seq = self.seq
            if watch:
                watch.users += 1
            else:
                self.epoch += 1
                watch = self.watched[pid] = _Watch(self.epoch)
                self._send(f'watch {pid} {watch.epoch}')
            self.cond.wait_for(lambda: watch.ready or self.watched.get(pid) is not watch, timeout)
            if watch.ready and self.available and self._sync() and self.watched.get(pid) is watch:
                # A late release from a revoked request must not unwatch its successor.
                leases = vars(self.leases).setdefault(pid, [])
                leases.append(watch)
                return pid, watch.epoch, seq
            self._release(pid, watch)
            return None

    def _release(self, pid, watch):
        if self.watched.get(pid) is watch:
            watch.users -= 1
            if not watch.users:
                del self.watched[pid]
                self._send(f'unwatch {pid}')
                self.cond.notify_all()

    def release(self, pid):
        with self.cond:
            leases = vars(self.leases).get(pid)
            if leases:
                self._release(pid, leases.pop())
                if not leases:
                    del vars(self.leases)[pid]

    def first_match(self, cursor, matchers, deadline):
        """Return the highest-ranked matching subsequent row, up to a monotonic deadline."""
        pid, epoch, seq = cursor
        with self.cond:
            while self.available and self._sync():
                watch = self.watched.get(pid)
                if not watch or watch.epoch != epoch:
                    break
                rows = [row for n, row in self.ring if n > seq and row['epoch'] == epoch]
                for match in matchers:
                    for row in rows:
                        if match(row):
                            return row
                seq = self.seq
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self.cond.wait(remaining)
        return None

    def current(self, cursor):
        """Whether this cursor's subscription still stands under a held grant and policy."""
        pid, epoch, _ = cursor
        with self.cond:
            if not (self.available and self._sync()):
                return False
            watch = self.watched.get(pid)
            return bool(watch and watch.epoch == epoch)

    def wait_event(self, cursor, interval, cancel=None):
        """Block up to `interval` for a row after `cursor`; return the cursor past what arrived.

        The caller holds one subscription for its whole wait. A revoked or lost
        subscription sleeps out the interval, which is plain polling.
        """
        pid, epoch, seq = cursor
        deadline = time.monotonic() + interval
        with self.cond:
            while self.available and self._sync():
                watch = self.watched.get(pid)
                if not watch or watch.epoch != epoch:
                    break
                if any(n > seq for n, row in self.ring if row['epoch'] == epoch):
                    return pid, epoch, self.seq
                remaining = deadline - time.monotonic()
                if remaining <= 0 or (cancel is not None and cancel.is_set()):
                    return cursor
                # A cancel is an Event, not a notify on this condition: look again every 50 ms.
                self.cond.wait(remaining if cancel is None else min(remaining, .05))
        rest = max(0, deadline - time.monotonic())
        cancel.wait(rest) if cancel is not None else time.sleep(rest)
        return cursor


RECORDER = Recorder()


def _spawn():
    guard.check('AT-SPI event listener', 'atspi_events._spawn')
    return subprocess.Popen([sys.executable, '-m', 'ai_mirror.atspi_events'],
                            env=dict(os.environ, PYTHONPATH=os.pathsep.join(filter(None, (
                                str(Path(__file__).resolve().parents[1]), os.environ.get('PYTHONPATH'))))),
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)


def start():
    rec = RECORDER
    if os.environ.get('AI_MIRROR_ATSPI') == '0' or rec.proc is not None:
        return
    try:
        rec.proc = _spawn()
        os.set_blocking(rec.proc.stdin.fileno(), False)
    except OSError:
        rec.close()
        return
    rec.available = True
    rec.thread = threading.Thread(target=rec._read, name='ai-mirror-atspi', daemon=True)
    rec.thread.start()


if __name__ == '__main__':
    main()
