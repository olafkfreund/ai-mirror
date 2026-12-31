"""Parent recorder exercised with two anonymous pipes in place of AT-SPI."""
import json
import os
import select
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

from test_events import Base, ME, state
from ai_mirror import atspi_events as ae, control, guard


class Parent(Base):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(control, 'SERVER', ME))
        self.enterContext(patch.dict(os.environ, AI_MIRROR_ATSPI='1'))
        self.rec = ae.Recorder()
        self.enterContext(patch.object(ae, 'RECORDER', self.rec))

    def launch(self):
        def pipe():
            r, w = os.pipe()
            return (self.enterContext(os.fdopen(r, 'rb', buffering=0)),
                    self.enterContext(os.fdopen(w, 'wb', buffering=0)))
        self.commands, stdin = pipe()
        stdout, self.lines = pipe()
        proc = SimpleNamespace(stdin=stdin, stdout=stdout, wait=lambda: 0)
        with patch.object(ae, '_spawn', return_value=proc):
            ae.start()
        self.addCleanup(self.rec.thread.join, 2)
        self.addCleanup(self.lines.close)
        self.addCleanup(self.rec.close)

    def command(self):
        self.assertTrue(select.select([self.commands], [], [], 1.5)[0])
        return self.commands.readline().decode().split()

    def send(self, row):
        self.lines.write((json.dumps(row) + '\n').encode())

    def watch(self):
        commands = []
        def ack():
            fields = self.command()
            commands.append(fields)
            self.lines.write(f'ready {fields[-1]}\n'.encode())
        child = threading.Thread(target=ack)
        child.start()
        cursor = self.rec.subscribe(7, 1)
        child.join(1)
        self.assertIsNotNone(cursor)
        self.assertEqual(commands[0][:2], ['watch', '7'])
        return cursor, int(commands[0][-1])

    def test_revocation_and_regrant(self):
        self.launch()
        self.assertIsNone(self.rec.subscribe(7))
        control._write(state())
        cur, epoch = self.watch()
        row = dict(kind='focus', pid=7, epoch=epoch)
        self.send(row)
        self.assertEqual(self.rec.first_match(cur, [lambda r: True], time.monotonic()+1), row)
        waiter = threading.Thread(target=self.rec.first_match,
                                  args=(cur, [lambda r: False], time.monotonic()+5))
        waiter.start()
        before = time.monotonic()
        control._write(state('off', generation=2))
        self.assertEqual(self.command(), ['off'])
        waiter.join(max(0, 1.5 - (time.monotonic()-before)))
        self.assertFalse(waiter.is_alive())
        self.assertFalse(self.rec.ring)
        control._write(state(generation=3))
        cur, new = self.watch()
        self.assertNotEqual(new, epoch)
        for invalid in (row, dict(row, epoch=new, pid=8)):
            self.send(invalid)
        self.send(dict(row, epoch=new))
        self.assertEqual(self.rec.first_match(cur, [lambda r: True], time.monotonic()+1)['epoch'], new)
        self.assertEqual(len(self.rec.ring), 1)
        control.set_observation_policy('paused')
        self.send(dict(row, epoch=new))
        self.assertEqual(self.command(), ['off'])
        self.assertFalse(self.rec.ring)

    def test_late_release_after_new_grant(self):
        self.launch()
        control._write(state())
        subscribed, revoked = threading.Event(), threading.Event()
        self.addCleanup(revoked.set)

        def request():
            if self.rec.subscribe(7, 1) is not None:
                subscribed.set()
                revoked.wait()
                self.rec.release(7)

        old = threading.Thread(target=request)
        old.start()
        epoch = self.command()[-1]
        self.lines.write(f'ready {epoch}\n'.encode())
        self.assertTrue(subscribed.wait(1))
        control._write(state(generation=2))
        self.assertEqual(self.command(), ['off'])
        cursor, epoch = self.watch()
        revoked.set()
        old.join(1)
        self.send(dict(pid=7, epoch=epoch, kind='focus'))
        self.assertIsNotNone(self.rec.first_match(cursor, [lambda r: True], time.monotonic() + 1))
        self.rec.release(7)
        self.assertEqual(self.command(), ['unwatch', '7'])

    def test_bound_and_release(self):
        self.launch()
        control._write(state())
        cur, epoch = self.watch()
        for i in range(1030):
            self.send(dict(pid=7, epoch=epoch, kind='focus', t=i))
        self.assertIsNotNone(self.rec.first_match(cur, [lambda r: r['t']==1029], time.monotonic()+3))
        self.assertEqual(len(self.rec.ring), 1024)
        self.rec.release(7)
        self.assertEqual(self.command(), ['unwatch', '7'])

    def test_wake_on_subscribed_pid(self):
        self.launch()
        control._write(state())
        def child():
            epoch = int(self.command()[-1])
            self.lines.write(f'ready {epoch}\n'.encode())
            self.send(dict(pid=7, epoch=epoch, kind='focus'))
        writer = threading.Thread(target=child)
        writer.start()
        cursor = self.rec.subscribe(7, 2)
        before = time.monotonic()
        after = self.rec.wait_event(cursor, 2)
        self.assertLess(time.monotonic() - before, 1)
        self.assertGreater(after[2], cursor[2])
        # The cursor moved past the event, so the next wait sleeps its interval.
        before = time.monotonic()
        self.assertEqual(self.rec.wait_event(after, 0.3), after)
        self.assertGreaterEqual(time.monotonic() - before, 0.29)
        writer.join(1)
        self.rec.release(7)
        self.assertEqual(self.command(), ['unwatch', '7'])

    def test_timeout_and_eof(self):
        self.launch()
        control._write(state())
        self.assertIsNone(self.rec.subscribe(7, .01))
        self.assertEqual(self.command()[:2], ['watch', '7'])
        self.assertEqual(self.command(), ['unwatch', '7'])
        self.lines.close()
        self.rec.thread.join(1)
        self.assertFalse(self.rec.available)

    def test_unavailable(self):
        self.launch()
        self.send(dict(unavailable=True))
        self.rec.thread.join(1)
        self.assertFalse(self.rec.available)

    def test_broken_command_pipe(self):
        self.launch()
        control._write(state())
        self.commands.close()
        self.assertIsNone(self.rec.subscribe(7))
        self.assertFalse(self.rec.available)

    def test_guard_and_opt_out(self):
        with self.assertRaises(guard.Blocked):
            ae.start()
        with patch.dict(os.environ, AI_MIRROR_ATSPI='0'):
            ae.start()
        self.assertFalse(self.rec.available)
