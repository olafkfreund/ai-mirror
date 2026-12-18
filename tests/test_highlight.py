"""Target highlight before pointer input and its observation policy switch."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from test_invariants import Base, FakeHelper, api, control, grant, host


class TargetHighlight(Base):
    def setUp(self):
        super().setUp()
        self.win = dict(address='0xaa', workspace='1', monitor=0, at=[0, 0], size=[50, 50])
        self.rows = [self.win]
        self.gen = grant()['generation']
        self.helper = FakeHelper()
        for name, value in [('windows', self.rows), ('visible_workspaces', {'1'}),
                            ('monitors', [dict(id=0, name='A', x=0, y=0, w=100, h=100)]),
                            ('layers', []), ('cursor_position', (10, 20))]:
            stub = patch.object(host, name, return_value=value)
            stub.start()
            self.addCleanup(stub.stop)

    def target_path(self):
        return control.root() / 'target.json'

    def test_writes_target_before_pointer_line_and_debounces_within_8px(self):
        events = []

        def on_cmd(line):
            data = json.loads(self.target_path().read_text()) if self.target_path().exists() else None
            events.append(('cmd', line, data))

        def fake_sleep(seconds):
            events.append(('sleep', seconds, self.target_path().exists()))

        self.helper = FakeHelper(on_cmd=on_cmd)
        with patch.object(control, 'now', return_value=1000.0), \
                patch.object(control.time, 'sleep', side_effect=fake_sleep):
            control.run_batch(['M 10 20', 'B 272 1', 'B 272 0', 'M 18 20', 'M 20 20'],
                              self.gen, self.helper, window='0xaa')

        expected = {'generation': self.gen, 'box': [0, 0, 50, 50], 'until': 1000.6}
        self.assertEqual([e[:2] for e in events], [
            ('sleep', 0.12),
            ('cmd', 'M 10 20'),
            ('cmd', 'B 272 1'),
            ('cmd', 'B 272 0'),
            ('cmd', 'M 18 20'),
            ('sleep', 0.12),
            ('cmd', 'M 20 20'),
        ])
        self.assertTrue(events[0][2])
        self.assertEqual(events[1][2], expected)
        self.assertEqual(self.target_path().stat().st_mode & 0o777, 0o600)

    def test_untargeted_change_during_highlight(self):
        for change in ('address', 'point'):
            with self.subTest(change=change):
                self.helper = FakeHelper()
                def move(_seconds):
                    if change == 'address':
                        self.win['address'] = '0xbb'
                    else:
                        host.cursor_position.return_value = (11, 20)
                with patch.object(control.time, 'sleep', side_effect=move):
                    with self.assertRaisesRegex(control.MirrorError, 'target changed during the highlight') as err:
                        control.run_batch(['B 272 1'], self.gen, self.helper)
                self.assertEqual(err.exception.code, 'wrong_target')
                self.assertEqual(self.helper.sent, ['C'])

    def test_layer_button_and_scroll_highlight(self):
        layer = dict(address='0xcc', rect=[0, 0, 50, 50], namespace='panel', level=3)
        for line in ('B 272 1', 'S 0 1'):
            with patch.object(control, '_require_target', return_value=layer), patch.object(control.time, 'sleep') as pause:
                control.run_batch([line], self.gen, self.helper, window='0xcc')
            pause.assert_called_once_with(control.HIGHLIGHT_PAUSE)
            self.assertEqual(json.loads(self.target_path().read_text())['box'], layer['rect'])

    def test_bare_point_uses_24px_square(self):
        self.rows.clear()
        with patch.object(control, 'now', return_value=500.0), \
                patch.object(control.time, 'sleep') as sleep:
            control.run_batch(['M 30 40'], self.gen, self.helper)
        sleep.assert_called_once_with(0.12)
        self.assertEqual(json.loads(self.target_path().read_text()), {
            'generation': self.gen, 'box': [18, 28, 24, 24], 'until': 500.6,
        })

    def test_policy_off_skips_write_and_sleep(self):
        policy = api.run('observation', {'highlight': False})
        self.assertIs(policy['highlight'], False)
        self.assertEqual(policy['mode'], 'normal')
        # Mode changes preserve highlight; non-bool and agent calls are rejected.
        self.assertIs(api.run('observation', {'mode': 'grant-only'})['highlight'], False)
        with self.assertRaises(ValueError):
            api.run('observation', {'highlight': 'no'})
        with self.assertRaisesRegex(control.MirrorError, 'not_owner'):
            api.run('observation', {'highlight': True}, by='agent')

        with patch.object(control.time, 'sleep') as sleep:
            control.run_batch(['M 10 20', 'B 272 1', 'B 272 0'], self.gen, self.helper, window='0xaa')
        self.assertFalse(self.target_path().exists())
        sleep.assert_not_called()
        self.assertEqual(self.helper.sent, ['M 10 20', 'B 272 1', 'B 272 0'])

        self.assertIs(api.run('observation', {'highlight': True})['highlight'], True)
        with patch.object(control.time, 'sleep') as sleep:
            control.run_batch(['M 10 20'], self.gen, self.helper, window='0xaa')
        self.assertTrue(self.target_path().exists())
        sleep.assert_called_once_with(0.12)

    def test_target_changed_during_sleep_sends_nothing_and_releases(self):
        def swap_window(_seconds):
            self.win['address'] = '0xbb'

        with patch.object(control.time, 'sleep', side_effect=swap_window):
            with self.assertRaises(control.MirrorError) as err:
                control.run_batch(['M 10 20', 'B 272 1'], self.gen, self.helper, window='0xaa')
        self.assertEqual(err.exception.code, 'wrong_target')
        self.assertEqual(err.exception.details['reason'], 'other_window')
        self.assertEqual(self.helper.sent, ['C'])

    def test_second_target_changed_during_sleep_releases_without_sending(self):
        sleeps = []

        def swap_on_second(seconds):
            sleeps.append(seconds)
            if len(sleeps) == 2:
                self.win['address'] = '0xbb'

        with patch.object(control.time, 'sleep', side_effect=swap_on_second):
            with self.assertRaises(control.MirrorError) as err:
                control.run_batch(['M 10 20', 'M 30 30', 'B 272 1'], self.gen, self.helper, window='0xaa')
        self.assertEqual(err.exception.code, 'wrong_target')
        self.assertEqual(self.helper.sent, ['M 10 20', 'C'])

    def test_overlay_qml_reads_target_without_new_surface_or_symlinks(self):
        plugin = Path(__file__).resolve().parents[1] / 'plugin'
        self.assertEqual([p for p in plugin.rglob('*') if p.is_symlink()], [])
        qml = (plugin / 'AgentOverlay.qml').read_text()
        self.assertIn('/ai-mirror/target.json', qml)
        self.assertEqual(qml.count('PanelWindow {'), 1)
        self.assertIn('mask: Region {}', qml)
        self.assertIn('modelData.x', qml)
        self.assertIn('modelData.y', qml)
        self.assertIn('Date.now() / 1000', qml)




class HighlightCli(Base):
    def test_observation_highlight_flag_sets_the_policy(self):
        from ai_mirror import cli
        with patch('builtins.print'):
            cli.main(['observation', '--highlight', 'off'])
        self.assertIs(control.read_observation_policy().get('highlight'), False)
        with patch('builtins.print'):
            cli.main(['observation', '--highlight', 'on'])
        self.assertIs(control.read_observation_policy().get('highlight'), True)


if __name__ == '__main__':
    unittest.main()
