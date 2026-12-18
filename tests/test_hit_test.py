from unittest.mock import patch

from test_invariants import Base, FakeHelper, control, grant, host


class HitTest(Base):
    def setUp(self):
        super().setUp()
        self.win = dict(address='0xaa', workspace='1', monitor=0, at=[0, 0], size=[50, 50])
        self.rows = [self.win]
        self.gen = grant()['generation']
        self.helper = FakeHelper()
        for name, value in [('windows', self.rows), ('visible_workspaces', {'1'}),
                            ('monitors', [dict(id=0, name='A', x=0, y=0, w=100, h=100)]),
                            ('layers', []), ('cursor_position', (5, 5))]:
            stub = patch.object(host, name, return_value=value)
            stub.start()
            self.addCleanup(stub.stop)

    def test_private_overlap(self):
        self.rows.append(dict(self.win, address='0xbb', private='credential prompt'))
        with self.assertRaises(control.MirrorError) as err:
            self.batch(['M 5 5'], None)
        self.assertEqual(err.exception.code, 'sensitive')
        self.assertEqual(self.helper.sent, ['C'])

    def test_fullscreen_bounds(self):
        self.win['fullscreen'] = True
        self.assertEqual(host.window_at(60, 60, self.rows, []), (None, 'no_window'))

    def test_ipc_failure_after_delivery(self):
        for method in ('windows', 'layers', 'cursor_position', 'focused_address'):
            with self.subTest(method=method):
                self.helper = FakeHelper()
                focus = method == 'focused_address'
                lines = ['B 272 1', 'T hello'] if focus else ['W 0', 'S 0 1']
                with patch.object(host, method, side_effect=OSError('IPC failed')):
                    with self.assertRaises(control.MirrorError) as err:
                        self.batch(lines, '0xaa' if focus else None)
                self.assertEqual(err.exception.code, 'unavailable')
                self.assertEqual(err.exception.details['delivered'], 1)
                self.assertEqual(self.helper.sent, (['B 272 1'] if focus else []) + ['C'])

    def test_stacking(self):
        tiled = self.win
        floating = dict(tiled, address='0xbb', floating=True)
        full = dict(tiled, fullscreen=1)
        pinned = dict(floating, workspace='2', pinned=True)
        layer = dict(namespace='bar', level=2, monitor='A', rect=[0, 0, 30, 30])
        cases = [
            ([tiled], [], '0xaa'), ([tiled, floating], [], '0xbb'),
            ([tiled, pinned], [], '0xbb'), ([floating, pinned], [], 'ambiguous'),
            ([full, floating], [], 'ambiguous'), ([full], [], '0xaa'),
            ([dict(tiled, size=None)], [], 'ambiguous'),
            ([dict(tiled, size=[0, 1])], [], 'ambiguous'),
            ([dict(tiled, workspace='2')], [], 'no_window'),
            ([dict(pinned, monitor=1)], [], 'no_window'),
            ([tiled], [layer], 'covered'), ([tiled], [dict(layer, level=3)], 'covered'),
            ([tiled], [dict(layer, level=1)], '0xaa'),
            ([tiled], [dict(layer, namespace='omarchy-ai-mirror-frame')], '0xaa'),
        ]
        for rows, layers, expected in cases:
            with self.subTest(expected=expected):
                address, reason = host.window_at(5, 5, rows, layers)
                self.assertEqual(address or reason, expected)

    def batch(self, lines, target='0xaa'):
        return control.run_batch(lines, self.gen, self.helper, window=target)

    def test_cursor_moved_before_button(self):
        with patch.object(host, 'cursor_position', return_value=(90, 90)):
            with self.assertRaises(control.MirrorError) as err:
                self.batch(['M 1 1', 'B 272 1'])
        self.assertEqual(err.exception.details['reason'], 'no_window')
        self.assertEqual(self.helper.sent, ['M 1 1', 'C'])

    def test_private_hit(self):
        self.win['private'] = 'credential prompt'
        for target in (None, '0xaa'):
            with self.assertRaises(control.MirrorError) as err:
                self.batch(['S 1 0'], target)
            self.assertEqual(err.exception.code, 'sensitive')
        self.assertEqual(self.helper.sent, ['C', 'C'])

    def test_click_closes_window_on_button_down(self):
        def close_on_down(line):
            if line == 'B 272 1':
                self.rows.clear()

        self.helper.on_cmd = close_on_down
        lines = ['M 5 5', 'B 272 1', 'B 272 0']
        result = control.run_batch(lines, self.gen, self.helper, window='0xaa', owners=[0, 0, 0])
        self.assertEqual(self.helper.sent, lines)
        self.assertTrue(result['ok'])
        self.assertEqual(result['acked'], 3)
        self.assertTrue(result['closed'])
        self.assertIn('the matching key-up was sent after it closed', result['note'])

    def test_click_then_type(self):
        with patch.object(host, 'focused_address', side_effect=['0xbb', '0xaa', '0xaa']):
            self.batch(['B 272 1', 'B 272 0', 'T hello'])
        self.assertEqual(self.helper.sent, ['B 272 1', 'B 272 0', 'T hello'])

    def test_focus_wait_expires(self):
        with patch.object(host, 'focused_address', return_value='0xbb'):
            with self.assertRaises(control.MirrorError) as err:
                self.batch(['B 272 1', 'T hello'])
        self.assertEqual(err.exception.code, 'wrong_target')
        self.assertEqual(self.helper.sent, ['B 272 1', 'C'])

    def test_another_window_refuses_before_motion(self):
        self.win['address'] = '0xbb'
        with self.assertRaises(control.MirrorError) as err:
            self.batch(['M 2 2'])
        self.assertEqual(err.exception.details['reason'], 'other_window')
        self.assertEqual(self.helper.sent, ['C'])

    def test_focus_changed_after_wait(self):
        with patch.object(host, 'focused_address', side_effect=['0xbb', '0xaa', '0xbb']):
            with self.assertRaises(control.MirrorError) as err:
                self.batch(['B 272 1', 'T hello'])
        self.assertEqual(err.exception.code, 'wrong_target')
        self.assertEqual(self.helper.sent, ['B 272 1', 'C'])

    def test_untargeted_reports_hit(self):
        self.assertEqual(self.batch(['M 1 1'], None)['hit']['address'], '0xaa')
