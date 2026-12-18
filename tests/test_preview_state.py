import os
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

from test_invariants import Base, grant
import test_window_capture as fixtures
from ai_mirror import api, control, host, mask


class PreviewState(Base):
    def setUp(self):
        super().setUp()
        self.preview_probe.stop()
        self.row = fixtures.win('0xa', workspace='hidden', pid=10)
        self.windows = self.enterContext(patch.object(host, 'windows', return_value=[self.row]))
        self.enterContext(patch.object(host, 'layers', return_value=[]))
        self.enterContext(patch.object(control, 'SERVER', dict(pid=os.getpid(), start=control.proc_start(os.getpid()))))
        self.password = self.enterContext(patch.object(mask, 'password_boxes', return_value=([], 'none')))
        self.state = grant()
        self.gen = self.state['generation']

    def test_verdicts_and_deadline(self):
        for private, status, expected in [(None, 'none', 'none'), (None, 'hidden', 'password'),
                                          (None, 'not_checked', 'unknown'), ('prompt', 'none', 'private')]:
            self.row['private'] = private
            control._write({k: v for k, v in control.read_state().items() if k != 'preview'})
            self.password.return_value = ([(1, 2, 3, 4)] if status == 'hidden' else [], status)
            with patch.object(control, 'now', return_value=2000000000):
                control.note_preview('0xa', self.gen)
            state = control.read_state()
            self.assertEqual(state['idle_deadline'], self.state['idle_deadline'])
            self.assertEqual(state['preview'], dict(address='0xa', title='shell', **{'class': 'foot'},
                                                    mask=expected, vetted_at=2000000000))
        self.password.assert_called_with((100, 50, 800, 600), windows=[self.row], window='0xa', require_window=True)

    def test_racing_off(self):
        entered, release = Event(), Event()
        def blocked():
            entered.set()
            release.wait(3)
            return [self.row]
        self.windows.side_effect = blocked
        with ThreadPoolExecutor(2) as pool:
            future = pool.submit(control.note_preview, '0xa', self.gen)
            self.assertTrue(entered.wait(1))
            try:
                pool.submit(control.set_owner, 'off', 'human').result(1)
            finally:
                release.set()
            future.result()
        self.assertNotIn('preview', control.read_state())

    def test_window_screenshot(self):
        with patch.object(control, 'SERVER', None):
            fixtures.WindowCapture.capture(self, [self.row])
        self.assertNotIn('preview', control.read_state())
        fixtures.WindowCapture.capture(self, [self.row])
        self.assertEqual(control.read_state()['preview']['address'], '0xa')

    def test_endings(self):
        for ending in ('handoff', 'off', 'idle', 'release'):
            control.set_owner('off', 'human')
            state = grant()
            control._write(state | {'preview': {'address': '0xa'}})
            if ending == 'idle':
                with patch.object(control, 'monotonic', return_value=state['idle_deadline']):
                    control.read_state()
            elif ending == 'release':
                control.release_if_held(control.SERVER)
            else:
                control.set_owner(ending, 'agent' if ending == 'handoff' else 'human', reason='paused')
            self.assertNotIn('preview', control.read_state())

    def test_window_and_input(self):
        from test_invariants import FakeHelper
        with patch.object(api, '_window', return_value={'ok': True}):
            api.run('window', dict(address='0xa', generation=self.gen))
        self.assertEqual(control.read_state()['preview']['address'], '0xa')
        self.row['title'] = 'updated'
        control.run_batch(['W 0'], self.gen, FakeHelper(), window='0xa')
        self.assertEqual(control.read_state()['preview']['title'], 'updated')
        self.row['title'] = 'pointer hit'
        hit = {'address': '0xa'}
        with patch.object(control, '_recheck_line', return_value=(None, hit, False, None, None)):
            control.run_batch(['M 1 1'], self.gen, FakeHelper())
        self.assertEqual(control.read_state()['preview']['title'], 'pointer hit')

    def test_accessible_pid(self):
        from ai_mirror import a11y
        node = SimpleNamespace(get_process_id=lambda: 10, get_component_iface=lambda: node,
                               grab_focus=lambda: True)
        with (patch.object(a11y, 'resolve', return_value=(node, None)),
              patch.object(a11y, '_write', side_effect=lambda seam, call: call())):
            args = dict(generation=self.gen, node='0.1', action='focus')
            api.run('a11y_act', args, can_observe=lambda: False)
            preview = control.read_state()['preview']
            self.assertEqual(preview['address'], '0xa')
            self.windows.return_value.append(self.row | {'address': '0xb'})
            api.run('a11y_act', args, can_observe=lambda: False)
            self.assertEqual(control.read_state()['preview'], preview)

    def test_delivered_but_unconfirmed_act_still_previews(self):
        from ai_mirror import a11y
        from ai_mirror.control import MirrorError
        args = dict(generation=self.gen, node='0.1', action='set_text', text='x')
        for code, expected in (('unsupported', False), ('not_confirmed', True)):
            control._write({k: v for k, v in control.read_state().items() if k != 'preview'})

            def act(*_a, on_target_pid, **_k):
                on_target_pid(10)
                raise MirrorError(code, 'fixture', {'delivered': True})

            with patch.object(a11y, 'act', side_effect=act), self.assertRaises(MirrorError):
                api.run('a11y_act', args, can_observe=lambda: False)
            self.assertEqual('preview' in control.read_state(), expected, code)

    def test_same_window_is_revetted_at_most_every_two_seconds(self):
        control.note_preview('0xa', self.gen)
        first = control.read_state()['preview']['vetted_at']
        self.password.reset_mock()
        control.note_preview('0xa', self.gen)
        self.password.assert_not_called()
        self.assertEqual(control.read_state()['preview']['vetted_at'], first)
        self.row['title'] = 'changed'
        control.note_preview('0xa', self.gen)
        self.password.assert_called_once()
        self.assertEqual(control.read_state()['preview']['title'], 'changed')
        self.row['title'] = 'shell'
        with patch.object(control, 'now', return_value=first + 2.5):
            control.note_preview('0xa', self.gen)
        self.assertEqual(control.read_state()['preview']['vetted_at'], first + 2.5)
