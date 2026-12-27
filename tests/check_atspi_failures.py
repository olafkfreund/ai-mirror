"""ai-mirror against the real libatspi and applications that stall or answer wrongly (#172).

Run by check_atspi_failures.sh on a private D-Bus. Every scene runs in its own process, because libatspi
keeps its state per process.
"""
import gc
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch

SECRET, PAY = 'hunter2', 'Pay now'
PASSWORD = {'role': 'password text', 'name': 'Account', 'text': SECRET, 'children': [{'role': 'panel', 'name': PAY}]}
BANK = {'role': 'button', 'name': PAY}


def app(*content, title='Mail', name='Mail', fail=None, frame_fail=None, toolkit=('gtk', '3.24.52')):
    return {'role': 'application', 'name': name, 'fail': fail or {}, 'toolkit': toolkit,
            'children': [{'role': 'frame', 'name': title, 'fail': frame_fail or {}, 'children': list(content)}]}


GOOD = app({'role': 'button', 'name': 'Refresh'}, {'role': 'button', 'name': ''}, name='Notes', title='')
PARTS = ('mute', 'error', 'type', 'rest')


def look(scene_pid):
    """What an agent would get. Runs in the child, with the fake registry as the only desktop."""
    from ai_mirror import a11y, host, mask
    from ai_mirror.control import MirrorError
    window = {'address': '0xa', 'pid': scene_pid, 'title': 'Mail', 'class': 'mail', 'workspace': '1',
              'at': [0, 0], 'size': [100, 100], 'private': None}
    out = {}
    with patch.object(host, 'windows', lambda *a, **k: [window]), \
            patch.object(host, 'visible_workspaces', lambda *a, **k: {'1'}), \
            patch.object(mask, '_a11y_enabled', lambda *_: True), patch.object(mask, 'MAX_SECONDS', 4):
        what = sys.argv[3]
        if what == 'tree':
            out = a11y.tree(enable=False)
        elif what == 'deep-tree':
            out = a11y.tree(depth=mask.MAX_DEPTH, enable=False)
        elif what == 'find':
            out = a11y.find(role='button', enable=False)
        elif what == 'mask':
            boxes, status = mask.password_boxes((0, 0, 100, 100))
            out = {'status': status, 'boxes': boxes}
        elif what == 'toolkit':
            out = {'toolkit': [a11y.toolkit(acc) for _, acc, level, *_ in a11y._walk(None, 0, enable=False)]}
        elif what == 'same':
            # act() compares these: with an object of its own per look, every action would be refused as stale.
            first, other = a11y.resolve('0.0.0')[0], a11y.resolve('0.0.1')[0]
            gc.collect()
            out = {'same': all(a11y.resolve('0.0.0')[0] == first for _ in range(3)), 'other': first == other}
        else:
            try:
                a11y.resolve('0.0.0')
                out = {'code': None}
            except MirrorError as exc:
                out = {'code': exc.code}
    print(json.dumps(out))


def run(scene, what):
    fake = subprocess.Popen([sys.executable, str(Path(__file__).with_name('atspi_fake.py')), json.dumps(scene)],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert fake.stdout.readline() == 'ready\n'
        done = subprocess.run([sys.executable, __file__, 'look', str(fake.pid), what], timeout=40, text=True,
                              capture_output=True)
        assert done.returncode == 0, done.stderr[-2000:]
        fake.stdin.close()
        return json.loads(done.stdout), json.loads(fake.stdout.readline())
    finally:
        fake.kill()
        fake.wait()


def listen(how):
    """The numbers of the events reported: 1 and 4 while both names can be read, 2 and 3 while one cannot."""
    here = Path(__file__)
    fake = subprocess.Popen([sys.executable, str(here.with_name('atspi_fake.py')),
                             json.dumps([app({'role': 'button', 'name': 'Refresh'}, title='Window')])],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    listener = subprocess.Popen([sys.executable, str(here), 'listen'], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, text=True)

    # A listener that drops an event must fail the check, not hang it: killed, it ends every read below.
    limit = threading.Timer(20, lambda: (listener.kill(), fake.kill()))
    limit.start()

    def tell(**command):
        fake.stdin.write(json.dumps(command) + '\n')
        fake.stdin.flush()
        assert fake.stdout.readline() == 'done\n'
    try:
        assert fake.stdout.readline() == 'ready\n'
        listener.stdin.write(f'watch {fake.pid} 1\n')
        listener.stdin.flush()
        assert listener.stdout.readline() == 'ready 1\n'
        tell(emit=['Refresh', 1])
        # Reported, so both names are now in libatspi's cache.
        seen = [json.loads(listener.stdout.readline())['detail']]
        for number, name in ((2, 'Window'), (3, 'Mail')):
            tell(fail=[name, 'name', how])
            tell(emit=['Refresh', number])
            # The listener reads the names after the event arrives, so they must stay unreadable until it has.
            time.sleep(1.2)
            tell(fail=[name, 'name', None])
        tell(emit=['Refresh', 4])
        while seen[-1] != 4:
            seen.append(json.loads(listener.stdout.readline())['detail'])
        return seen
    except (ValueError, OSError):       # an end of file instead of an event
        return ['no event in time']
    finally:
        limit.cancel()
        for child in (listener, fake):
            child.kill()
            child.wait()


def hung_bus():
    """A bus that accepts and never answers must not hold a read past its limit; a closed one is replaced."""
    from types import SimpleNamespace
    from ai_mirror import a11y
    acc = SimpleNamespace(app=SimpleNamespace(bus_name='org.a11y.atspi.Registry'),
                          path='/org/a11y/atspi/accessible/root', get_name=lambda: '')
    with tempfile.TemporaryDirectory() as folder, socket.socket(socket.AF_UNIX) as server:
        server.bind(folder + '/bus')
        server.listen()
        with patch.dict(os.environ, AT_SPI_BUS_ADDRESS=f'unix:path={folder}/bus'):
            for limit in (0.15, None):
                token = a11y._walk_budget.set((time.monotonic() + limit, None)) if limit else None
                started = time.monotonic()
                try:
                    assert a11y._title(acc) is None
                except a11y._WalkStopped:
                    assert limit
                finally:
                    if token:
                        a11y._walk_budget.reset(token)
                took = time.monotonic() - started
                assert took < (limit or 0.8) + 0.3, f'a hung bus held a read for {took:.2f} s'
        with patch.dict(os.environ, AT_SPI_BUS_ADDRESS=f'unix:path={folder}/none'):
            assert a11y._title(acc) is None
    fake = subprocess.Popen([sys.executable, str(Path(__file__).with_name('atspi_fake.py')), '[]'],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert fake.stdout.readline() == 'ready\n'
        assert a11y._title(acc) == ''
        a11y._bus.close_sync(None)
        assert a11y._title(acc) == '', 'a closed connection is made again'
    finally:
        fake.kill()
        fake.wait()


def main(part):
    failures = []

    def check(label, ok, seen):
        print('ok  ' if ok else 'FAIL', label, '' if ok else json.dumps(seen)[:400], flush=True)
        if not ok:
            failures.append(label)

    for how in {part} - {'rest'}:
        # O1: no content of a window or application that cannot be named; the other application stays.
        for where in ('fail', 'frame_fail'):
            scene = [app(BANK, title='Revolut - Payments', name='Browser', **{where: {'name': how}}), GOOD]
            for what in ('tree', 'find'):
                seen, calls = run(scene, what)
                text = json.dumps(seen)
                check(f'O1 {how} {where} {what}', PAY not in text and 'Refresh' in text and seen.get('unreadable')
                      and not any(name == PAY for name, _ in calls), seen)
        # O3: and nothing is reached inside it.
        seen, _ = run([app(BANK, title='Revolut - Payments', frame_fail={'name': how})], 'resolve')
        check(f'O3 {how} title', seen['code'] == 'unavailable', seen)
        # O5
        for kind in ('count',) if how == 'type' else ('role', 'state', 'count', 'child'):
            seen, _ = run([app({'role': 'panel', 'name': 'p', 'children': [PASSWORD], 'fail': {kind: how}})], 'mask')
            check(f'O5 {how} {kind}', seen['status'] == 'not_checked', seen)
        seen, _ = run([app(PASSWORD, frame_fail={'name': how})], 'mask')
        check(f'O5 {how} title', seen['status'] == 'not_checked', seen)
    for how in ('mute', 'error', 'once-mute', 'once-error') if part == 'rest' else ():
        # O2: neither the text nor what is below, also when the application recovers at once.
        seen, calls = run([app({**PASSWORD, 'fail': {'role': how}})], 'tree')
        check(f'O2 {how}', SECRET not in json.dumps(seen) and PAY not in json.dumps(seen)
              and ['Account', 'text'] not in calls and ['Account', 'child'] not in calls, seen)
        # O1 with a window that recovers: its real title decides.
        if how.startswith('once'):
            seen, _ = run([app(BANK, title='Revolut - Payments', frame_fail={'name': how})], 'tree')
            check(f'O1 {how} title', PAY not in json.dumps(seen), seen)
    if part == 'rest':
        answers(check)
        toolkits(check)
        deep(check)
    print(f'{part}: {len(failures)} failed')
    raise SystemExit(bool(failures))


def toolkits(check):
    """#176: only a clear answer keeps a window with a password field visible."""
    gtk4, whole = ('GTK', '4.24.1'), [[0, 0, 100, 100]]
    for label, scene, expected in (
            ('GTK 4', app(PASSWORD, toolkit=gtk4), 'gtk4'), ('GTK 3', app(PASSWORD, PASSWORD), 'other'),
            ('Qt', app(PASSWORD, toolkit=('Qt', '6.10')), 'other'),
            ('mute name', app(PASSWORD, toolkit=gtk4, fail={'toolkit': 'mute'}), 'unknown'),
            ('error name', app(PASSWORD, toolkit=('Qt', '6.10'), fail={'toolkit': 'error'}), 'unknown'),
            ('error version', app(PASSWORD, toolkit=gtk4, fail={'version': 'error'}), 'unknown')):
        scene['children'][0]['name'] = 'Window'     # so that a request to the frame would show
        seen, _ = run([scene], 'toolkit')
        check(f'#176 {label}', seen['toolkit'] == [expected], seen)
        # The password field is the first thing that needs the toolkit, and the application is what gets asked.
        seen, calls = run([scene], 'mask')
        asked = [name for name, kind in calls if kind == 'toolkit']
        check(f'#176 {label}, mask', seen['boxes'] == ([] if expected == 'other' else whole)
              and asked == ['Mail'], [seen, asked])


def deep(check):
    """#178: a search that stops at level 64 with something left below it says so, and goes no further."""
    def nested(node, level):
        for _ in range(2, level):       # (the content of a window is at level 2)
            node = {'role': 'panel', 'name': 'p', 'children': [node]}
        return node
    # `not_checked` alone could also be a timeout, so the reads have to show how far the search came.
    edge = [app(nested({'role': 'panel', 'name': 'Edge', 'children': [PASSWORD]}, 64))]
    for what, count in (('mask', True), ('deep-tree', False)):
        seen, calls = run(edge, what)
        reads = [read for name, read in calls if name == 'Edge']
        check(f'#178 level 65, {what}', 'role' in reads and ('count' in reads) == count and 'child' not in reads
              and not any(name == 'Account' for name, _ in calls)
              and (seen.get('status') == 'not_checked' if count else 'unreadable' not in seen), [seen, reads])
    seen, calls = run([app(nested(PASSWORD, 64), toolkit=('GTK', '4.24.1'))], 'mask')
    check('#178 level 64, mask', seen['boxes'] == [[0, 0, 100, 100]] and ['Account', 'role'] in calls, seen)


def answers(check):
    for how in (*PARTS[:3], 'path'):
        seen = listen(how)
        check(f'O7 {how}', seen == [1, 4], seen)
    # O6: an application that answers is as before.
    seen, _ = run([GOOD], 'tree')
    check('O6 tree', 'unreadable' not in seen and [r['role'] for r in seen['nodes']]
          == ['application', 'frame', 'button', 'button'], seen)
    # Qt WebEngine counts a child and then answers that there is none.
    null = [app({'role': 'panel', 'name': 'p', 'children': [BANK], 'fail': {'child': 'null'}})]
    seen, _ = run(null, 'tree')
    check('O6 null child, tree', 'unreadable' not in seen and len(seen['nodes']) == 3, seen)
    seen, _ = run(null, 'mask')
    check('O6 null child, mask', seen['status'] == 'none', seen)
    seen, _ = run([GOOD], 'mask')
    check('O6 mask', seen['status'] == 'none', seen)
    seen, _ = run([GOOD], 'resolve')
    check('O6 resolve', seen['code'] is None, seen)
    seen, _ = run([GOOD], 'same')
    check('#182 one object per control', seen == {'same': True, 'other': False}, seen)
    hung_bus()
    print('ok   a bus that hangs, is missing or was closed', flush=True)


if __name__ == '__main__':
    sys.path.insert(0, os.environ.get('AI_MIRROR_SRC') or str(Path(__file__).resolve().parents[1] / 'src'))
    assert os.environ.get('AI_MIRROR_PRIVATE_BUS') == os.environ.get('AT_SPI_BUS_ADDRESS') \
        == os.environ['DBUS_SESSION_BUS_ADDRESS'], 'run this through check_atspi_failures.sh'
    if sys.argv[1:2] == ['look']:
        look(int(sys.argv[2]))
    elif sys.argv[1:] == ['listen']:
        from ai_mirror import atspi_events
        atspi_events.main()
    else:
        assert sys.argv[1] in PARTS
        main(sys.argv[1])
