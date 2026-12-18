"""Content-free AT-SPI notifications for the subscribing parent process."""
import json
import os
import sys
import time

from . import a11y, privacy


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
    app_name, title = app.get_name(), node.get_name()
    if app_name is None or title is None or privacy.kind(app_name, title):
        return None
    row = dict(kind=kind, pid=pid, epoch=epoch)
    if source_password:
        return row
    index = app.get_index_in_parent()
    if index < 0:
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


if __name__ == '__main__':
    main()
