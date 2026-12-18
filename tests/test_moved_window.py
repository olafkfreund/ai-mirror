from unittest.mock import patch

from test_invariants import Base, FakeHelper, control, grant, host


class MovedWindowTest(Base):
    def setUp(self):
        super().setUp()
        self.win_out1 = dict(address='0xaa', workspace='1', monitor=0, at=[0, 0], size=[50, 50])
        self.win_out2 = dict(address='0xaa', workspace='1', monitor=1, at=[100, 0], size=[50, 50])
        self.gen = grant()['generation']
        self.helper = FakeHelper()
        for name, value in [
            ('visible_workspaces', {'1'}),
            ('monitors', [
                dict(id=0, name='A', x=0, y=0, w=100, h=100),
                dict(id=1, name='B', x=100, y=0, w=100, h=100),
            ]),
            ('layers', []),
        ]:
            stub = patch.object(host, name, return_value=value)
            stub.start()
            self.addCleanup(stub.stop)

    def test_moved_window_within_batch(self):
        # First click (M 10 10, B 272 1, B 272 0) sees win_out1; then window moves to output 2.
        with patch.object(host, 'windows', side_effect=lambda: [self.win_out1] if len(self.helper.sent) < 3 else [self.win_out2]), \
             patch.object(host, 'cursor_position', side_effect=lambda: (10, 10) if len(self.helper.sent) < 3 else (110, 10)):
            with self.assertRaises(control.MirrorError) as err:
                control.run_batch(
                    ['M 10 10', 'B 272 1', 'B 272 0',
                     'M 110 10', 'B 272 1', 'B 272 0',
                     'M 10 10', 'B 272 1', 'B 272 0'],
                    self.gen, self.helper, window='0xaa',
                )
        self.assertEqual(err.exception.code, 'wrong_target')
        self.assertEqual(err.exception.details['reason'], 'no_window')
        self.assertEqual(
            self.helper.sent,
            ['M 10 10', 'B 272 1', 'B 272 0', 'M 110 10', 'B 272 1', 'B 272 0', 'C'],
        )

    def test_hidden_workspace_refusal(self):
        hidden_win = dict(self.win_out1, workspace='2')
        with patch.object(host, 'windows', return_value=[hidden_win]):
            with self.assertRaises(control.MirrorError) as err:
                control.run_batch(['M 10 10'], self.gen, self.helper, window='0xaa')
        self.assertEqual(err.exception.code, 'wrong_target')
        self.assertEqual(err.exception.details['reason'], 'hidden')
        self.assertEqual(
            str(err.exception),
            'wrong_target: window 0xaa is on a hidden workspace; bring it up with `window focus 0xaa`',
        )
        self.assertEqual(self.helper.sent, ['C'])

    def test_ordinary_miss_keeps_current_message(self):
        with patch.object(host, 'windows', return_value=[self.win_out1]):
            with self.assertRaises(control.MirrorError) as err:
                control.run_batch(['M 80 80'], self.gen, self.helper, window='0xaa')
        self.assertEqual(err.exception.code, 'wrong_target')
        self.assertEqual(err.exception.details['reason'], 'no_window')
        self.assertEqual(str(err.exception), 'wrong_target: pointer does not hit 0xaa: no_window')
        self.assertEqual(self.helper.sent, ['C'])

    def _miss(self, row, **stubs):
        with patch.object(host, 'windows', return_value=[row]):
            for name, value in stubs.items():
                self.enterContext(patch.object(host, name, **value))
            with self.assertRaises(control.MirrorError) as err:
                control.run_batch(['M 80 80'], self.gen, self.helper, window='0xaa')
        return err.exception

    def test_private_hidden_target_reads_like_an_absent_one(self):
        # The hint would confirm that a private window exists and where; it must look like any miss.
        private = self._miss(dict(self.win_out1, workspace='2', private='password'))
        absent = self._miss(dict(self.win_out1, address='0xbb'))
        self.assertEqual((private.code, str(private), private.details),
                         (absent.code, str(absent), absent.details))
        self.assertNotIn('hidden', str(private))

    def test_pinned_target_keeps_the_plain_miss(self):
        error = self._miss(dict(self.win_out1, workspace='2', pinned=True))
        self.assertEqual(error.details['reason'], 'no_window')

    def test_unreadable_workspaces_keep_wrong_target(self):
        calls = []

        def visible():
            calls.append(1)
            if len(calls) > 1:  # the hit test reads it first; the hint's own read fails
                raise TimeoutError('slow')
            return {'1'}
        error = self._miss(dict(self.win_out1, workspace='2'), visible_workspaces={'side_effect': visible})
        self.assertEqual(error.code, 'wrong_target')
        self.assertEqual(self.helper.sent, ['C'])
