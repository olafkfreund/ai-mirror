"""Drive the listener through a fake registry and a local command pipe."""
import io
import json
import os
from pathlib import Path
import random
import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from test_invariants import Base
from ai_mirror import atspi_events as child

SECRET = 'violet-Q9-fixture'
KINDS = {**{'object:state-changed:' + s: 'state:' + s for s in
            ('checked', 'pressed', 'expanded', 'selected')},
         'object:state-changed:focused': 'focus', 'object:text-changed:insert': 'text',
         'object:text-changed:delete': 'text', 'object:property-change:accessible-name': 'name',
         'window:create': 'window:create', 'window:activate': 'window:activate'}


def node(role, parent, index):
    return Mock(**{'get_role.return_value': role, 'get_parent.return_value': parent,
                   'get_name.return_value': SECRET, 'get_index_in_parent.return_value': index,
                   'get_process_id.return_value': 7, 'get_text.return_value': SECRET,
                   'get_description.return_value': SECRET, 'get_current_value.return_value': SECRET})


class Child(Base):
    def setUp(self):
        super().setUp()
        self.app = node('application', None, 1)
        self.frame = node('frame', self.app, 2)
        self.source = node('button', self.frame, 4)
        self.spi, self.glib = Mock(), Mock()
        self.spi.init.return_value = 0
        desktop = self.spi.get_desktop.return_value
        desktop.get_child_count.return_value = 2
        desktop.get_child_at_index.side_effect = [Mock(), self.app].__getitem__
        self.glib.IO_IN, self.glib.IO_HUP, self.glib.IO_ERR = 1, 16, 8
        self.spi.Role.get_name.side_effect = lambda role: role
        self.listener = self.spi.EventListener.new.return_value
        self.listener.register.return_value = True
        self.out = io.StringIO()
        r, w = os.pipe()
        self.r = self.enterContext(os.fdopen(r))
        self.w = self.enterContext(os.fdopen(w, 'wb', buffering=0))
        self.source.get_application.return_value = self.app
        self.frame.get_application.return_value = self.app

    def run_loop(self, script):
        self.spi.event_main.side_effect = script
        with patch.object(sys, 'stdin', self.r), patch.object(sys, 'stdout', self.out):
            child.main(self.spi, self.glib)

    def command(self, data):
        if data:
            self.w.write((data + '\n').encode())
        else:
            self.w.close()
        self.glib.io_add_watch.call_args.args[-1](self.r.fileno(), 1)

    def emit(self, name, source=None):
        event = SimpleNamespace(type=name, source=source or self.source, detail1=1,
                                any_data=SECRET)
        self.spi.EventListener.new.call_args.args[0](event, None)

    def test_kinds_and_content_fuzz(self):
        rng = random.Random(150)
        expected = []
        def script():
            self.command('watch 7 17')
            for name in list(KINDS) + rng.choices(list(KINDS), k=75):
                for acc in (self.source, self.frame, self.app):
                    for field in ('get_name', 'get_text', 'get_description', 'get_current_value'):
                        getattr(acc, field).return_value = SECRET + str(rng.random())
                self.emit(name)
                expected.append(KINDS[name])
            self.command('')
        self.run_loop(script)
        self.assertNotIn(SECRET, self.out.getvalue())
        ready, *lines = self.out.getvalue().splitlines()
        self.assertEqual(ready, 'ready 17')
        self.assertEqual(len(lines), len(expected))
        for line, kind in zip(lines, expected):
            row = json.loads(line)
            self.assertIsInstance(row.pop('t'), int)
            if kind.startswith('state:') or kind == 'focus':
                self.assertEqual(row.pop('detail'), 1)
            self.assertEqual(row, dict(kind=kind, pid=7, epoch=17,
                                       element=[7, '1.2.4', 'button'], window='1.2'))

    def test_application_index_comes_from_desktop(self):
        self.app.get_index_in_parent.return_value = -1

        def script():
            self.command('watch 7 1')
            self.emit('object:state-changed:checked')

        self.run_loop(script)
        ready, *events = self.out.getvalue().splitlines()
        self.assertEqual(ready, 'ready 1')
        self.assertEqual(len(events), 1)
        row = json.loads(events[0])
        self.assertEqual((row['element'], row['window']), ([7, '1.2.4', 'button'], '1.2'))

    def test_privacy_and_depth(self):
        def script():
            self.command('watch 7 8')
            self.source.get_parent.return_value = None
            self.emit('window:create')
            self.source.get_parent.return_value = self.frame
            self.frame.get_role.return_value = 'panel'
            self.emit('window:create')
            self.frame.get_role.return_value = 'frame'
            self.frame.get_name.return_value = 'incognito'
            self.emit('window:create')
            self.frame.get_name.return_value = SECRET
            self.app.get_name.return_value = 'pinentry'
            self.emit('window:create')
            self.app.get_name.return_value = SECRET
            self.source.get_parent.return_value = node('password text', self.frame, 3)
            self.emit('window:create')
            self.source.get_parent.return_value = self.source
            self.source.get_parent.reset_mock()
            self.emit('window:create')
            self.assertLessEqual(self.source.get_parent.call_count, 32)
            self.source.get_parent.return_value = self.frame
            self.source.get_role.return_value = 'password text'
            self.emit('object:text-changed:insert')
        self.run_loop(script)
        ready, line = self.out.getvalue().splitlines()
        self.assertEqual(json.loads(line), dict(kind='text', epoch=8, pid=7))

    def test_a_name_that_cannot_be_read_now_drops_the_event(self):
        # #172: get_name still answers here, as libatspi's cache does after the application has stalled.
        bad = []

        def direct(acc, prop):
            if acc in bad:
                raise RuntimeError('Timeout was reached')
            return acc.get_name()

        def script():
            self.command('watch 7 8')
            for bad[:] in ([self.app], [self.frame]):
                self.emit('window:create')
            bad.clear()
            self.assertEqual(self.out.getvalue(), 'ready 8\n')
            self.frame.get_name.return_value = ''
            self.emit('window:create')
        with patch.object(child.a11y, '_direct', direct, create=True):
            self.run_loop(script)
        self.assertEqual(len(self.out.getvalue().splitlines()), 2, 'a window without a title still reports')

    def test_cap_before_access(self):
        def script():
            self.command('watch 9 1')
            self.emit('window:create')
            self.command('watch 7 2')
            self.assertEqual([c[0] for c in self.source.method_calls], ['get_process_id'])
            for _ in range(200):
                self.emit('window:create')
            self.source.reset_mock()
            for _ in range(5):
                self.emit('window:create')
            self.assertEqual([c[0] for c in self.source.method_calls], ['get_process_id'] * 5)
            self.assertEqual(self.glib.timeout_add.call_args.args[0], 1000)
            self.glib.timeout_add.call_args.args[-1]()
            self.emit('window:create')
        with patch.object(child.time, 'monotonic', return_value=2):
            self.run_loop(script)
        self.assertEqual(len(self.out.getvalue().splitlines()), 204)
        self.assertEqual(json.loads(self.out.getvalue().splitlines()[-2]), {'dropped': 5})

    def test_registration_and_shutdown(self):
        def register(name):
            self.assertEqual(self.out.getvalue(), '')
            return True
        self.listener.register.side_effect = register
        def script():
            self.command('watch 7 1')
            self.command('watch 9 2')
            self.assertEqual({c.args[0] for c in self.listener.register.call_args_list}, set(KINDS))
            self.command('unwatch 7')
            self.listener.deregister.assert_not_called()
            self.command('unwatch 9')
            self.listener.register.side_effect = None
            for stop in ('off', ''):
                self.assertEqual({c.args[0] for c in self.listener.deregister.call_args_list}, set(KINDS))
                self.listener.deregister.reset_mock()
                self.command('watch 7 3')
                self.command(stop)
        self.run_loop(script)
        self.assertEqual(self.listener.deregister.call_count, len(KINDS))
        self.spi.event_quit.assert_called()

    def test_broken_pipe(self):
        self.out = Mock()
        self.out.write.side_effect = BrokenPipeError
        self.run_loop(lambda: self.command('watch 7 1'))
        self.spi.event_quit.assert_called()

    def test_unavailable(self):
        self.spi.init.return_value = 2
        self.run_loop(lambda: self.fail('entered event loop'))
        self.assertEqual(json.loads(self.out.getvalue()), {'unavailable': True})
