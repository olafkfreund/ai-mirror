"""`point` marks one control for the human: no input, no grant, and a miss that says nothing (#143)."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace
from unittest.mock import Mock, patch

from test_invariants import grant
from test_observation_policy import MCPFixtures
from test_shell_state import block, done
from ai_mirror import a11y, api, cli, control, host, mcp, ocr

REAL_READ = ocr.read
MISS = {'found': False}
NODE = {'id': '0.1.2', 'role': 'push button', 'name': 'Save', 'bounds': [100, 200, 80, 30], 'window': '0x1'}
LINE = {'text': 'Save file', 'box': [300, 400, 90, 20], 'conf': 90, 'score': 1.2}
EDITOR = {'address': '0x1', 'class': 'editor', 'title': 'notes.txt', 'workspace': '1', 'at': [0, 0], 'size': [800, 600]}
VAULT = {'address': '0x2', 'class': 'org.keepassxc.KeePassXC', 'title': 'Passwords', 'workspace': '1',
         'at': [0, 0], 'size': [2560, 1440]}
# One tesseract word row reading "Save", so a capture that was not dropped would match.
TSV = 'header\n5\t1\t1\t1\t1\t1\t20\t20\t80\t40\t95\tSave\n'


class Point(MCPFixtures):
    def setUp(self):
        super().setUp()
        self.stub_pointer_scene()
        self.enterContext(patch.object(host, 'ctl', side_effect=AssertionError('unexpected Hyprland call')))
        self.find = self.enterContext(patch.object(a11y, 'find', return_value={'nodes': [dict(NODE)]}))
        self.read = self.enterContext(patch.object(ocr, 'read', return_value={'lines': [dict(LINE)]}))
        self.file = control.root() / 'point.json'
        host.windows.return_value = [EDITOR]

    def point(self, **kwargs):
        return api.run('point', {'name': 'Save', **kwargs.pop('args', {})}, by='agent', **kwargs)

    def assert_silent_miss(self, reply):
        self.assertEqual(reply, MISS)
        self.assertFalse(self.file.exists())

    def real_ocr(self):
        """The real read and its real capture guard; only tesseract and grim are absent."""
        self.find.return_value = {'nodes': []}
        self.read.side_effect = REAL_READ
        self.enterContext(patch.object(ocr, '_tesseract', return_value=['tesseract']))
        return self.enterContext(patch.object(ocr, '_recognise', return_value=(TSV, 'none')))

    def test_a_position_that_may_be_wrong_says_so(self):
        self.find.return_value = {'nodes': [dict(NODE, bounds_approximate=True)]}
        self.assertIs(self.point()['bounds_approximate'], True)
        self.find.return_value = {'nodes': []}      # found by OCR, on the pixels themselves
        self.assertNotIn('bounds_approximate', self.point())

    def test_an_accessible_control_is_marked_without_a_grant(self):
        self.assertEqual(control.read_state()['owner'], 'off')
        before = control.now()
        reply = self.point(args={'role': 'push button', 'app': 'editor'})
        self.assertEqual({k: v for k, v in reply.items() if k != 'until'},
                         {'found': True, 'box': NODE['bounds'], 'label': 'Agent: Save', 'source': 'a11y'})
        self.assertAlmostEqual(reply['until'], before + 4, delta=1)
        self.assertEqual(json.loads(self.file.read_text()),
                         {'box': NODE['bounds'], 'label': 'Agent: Save', 'until': reply['until']})
        self.assertEqual(self.find.call_args.args, ('Save', 'push button', 'editor', 1))
        self.assertIs(self.find.call_args.kwargs['enable'], False)
        self.read.assert_not_called()
        self.assertEqual(control.read_state()['owner'], 'off')

    def test_the_label_is_the_controls_own_text_cut_to_sixty(self):
        self.find.return_value = {'nodes': [{**NODE, 'name': 'S' * 90}]}
        self.assertEqual(self.point()['label'], 'Agent: ' + 'S' * 60)

    def test_a_node_without_a_screen_position_falls_back_to_ocr(self):
        unplaced = {k: v for k, v in NODE.items() if k != 'bounds'}
        for node in ({**NODE, 'bounds_space': 'toolkit'}, unplaced):
            with self.subTest(node=node):
                self.find.return_value = {'nodes': [node]}
                reply = self.point()
                self.assertEqual((reply['source'], reply['box'], reply['label']),
                                 ('ocr', LINE['box'], 'Agent: Save file'))
                self.assertEqual(self.read.call_args.args, ([0, 0, 2560, 1440], 'Save', 1))

    def test_a_miss_on_both_says_only_that(self):
        self.find.return_value = {'nodes': [], 'note': 'no match'}
        self.read.return_value = {'lines': [], 'password_fields': 'hidden'}
        self.assert_silent_miss(self.point())

    def test_a_withheld_window_looks_like_a_miss(self):
        self.find.return_value = {'nodes': [], 'withheld': 1, 'note': '1 window(s) were not looked at'}
        self.read.return_value = {'lines': []}
        self.assert_silent_miss(self.point())

    def test_a_private_window_over_the_box_looks_like_a_miss(self):
        host.windows.return_value = [EDITOR, VAULT]
        for nodes in ([], [dict(NODE)]):
            with self.subTest(nodes=nodes):
                self.find.return_value = {'nodes': nodes}
                self.assert_silent_miss(self.point())

    def test_a_withheld_password_node_is_a_miss_without_ocr(self):
        self.find.return_value = {'nodes': [{**NODE, 'role': 'password text', 'withheld': 'password'}]}
        self.assert_silent_miss(self.point())
        self.read.assert_not_called()

    def test_ocr_whose_password_mask_was_not_checked_is_a_miss(self):
        self.find.return_value = {'nodes': []}
        self.read.return_value = {'lines': [dict(LINE)], 'password_fields': 'not_checked'}
        self.assert_silent_miss(self.point())
        self.read.return_value = {'lines': [dict(LINE)], 'password_fields': 'none'}
        self.assertTrue(self.point()['found'])

    def test_a_control_on_a_hidden_workspace_is_not_ringed_over_the_shown_one(self):
        host.windows.return_value = [{**EDITOR, 'workspace': '7'}]
        self.read.return_value = {'lines': []}
        self.assert_silent_miss(self.point())
        self.read.assert_called_once()      # it falls back to what is on screen

    def test_the_real_capture_guard_refusal_looks_like_a_miss(self):
        recognise = self.real_ocr()
        host.windows.return_value = [VAULT]
        self.assert_silent_miss(self.point())
        recognise.assert_not_called()

    def test_a_private_window_opened_during_the_capture_looks_like_a_miss(self):
        recognise = self.real_ocr()
        self.assertEqual(self.point()['box'], [10, 10, 40, 20])  # the same capture, left undisturbed, matches
        self.file.unlink()

        def opened(window_only):
            raise control.MirrorError('sensitive', 'a private window opened during the capture')

        self.assert_silent_miss(self.point(args={'_capture_watch': lambda: opened}))
        self.assertEqual(recognise.call_count, 2)

    def test_other_errors_still_raise(self):
        self.find.return_value = {'nodes': []}
        self.read.side_effect = control.MirrorError('unavailable', 'ocr needs tesseract on PATH')
        with self.assertRaises(control.MirrorError) as ctx:
            self.point()
        self.assertEqual(ctx.exception.code, 'unavailable')
        self.find.side_effect = control.MirrorError('sensitive', 'not from the OCR path')
        with self.assertRaisesRegex(control.MirrorError, 'not from the OCR path'):
            self.point()

    def test_a_name_is_required(self):
        for name in (None, '', '  ', 7):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'name'):
                self.point(args={'name': name})
        self.find.assert_not_called()

    def test_a_policy_withdrawn_during_the_lookup_draws_nothing(self):
        allowed = [True]

        def lookup(*args, **kwargs):
            allowed[0] = False
            return {'nodes': [dict(NODE)]}

        self.find.side_effect = lookup
        with self.assertRaises(control.MirrorError) as ctx:
            self.point(can_observe=lambda: allowed[0])
        self.assertEqual(ctx.exception.code, 'observation_denied')
        self.assertFalse(self.file.exists())

    def test_mcp_withdrawn_policy_draws_nothing(self):
        def lookup(*args, **kwargs):
            control.set_observation_policy('paused')
            return {'nodes': [dict(NODE)]}

        self.find.side_effect = lookup
        self.assertEqual(self.result('point', {'name': 'Save'}, error=True)['code'], 'observation_denied')
        self.find.assert_called_once()
        self.assertFalse(self.file.exists())

    def test_mcp_passes_the_capture_watcher_and_the_observation_check(self):
        with patch.object(api, 'run', wraps=api.run) as run:
            self.assertTrue(self.result('point', {'name': 'Save'})['found'])
        self.assertIs(run.call_args.args[1]['_capture_watch'], mcp.watch_capture)
        self.assertTrue(run.call_args.kwargs['can_observe']())

    def test_a_withheld_policy_refuses_before_any_read(self):
        control.set_observation_policy('grant-only')
        self.assertEqual(self.result('point', {'name': 'Save'}, error=True)['code'], 'observation_denied')
        self.find.assert_not_called()
        self.read.assert_not_called()
        self.assertFalse(self.file.exists())

    def test_highlight_off_answers_without_drawing(self):
        control.set_observation_policy(None, highlight=False)
        self.assertTrue(self.point()['found'])
        self.assertFalse(self.file.exists())

    def test_a_held_grant_is_left_alone(self):
        state = grant()
        self.assertTrue(self.point()['found'])
        after = control.read_state()
        self.assertEqual((after['owner'], after['generation']), ('agent', state['generation']))

    def test_the_cli_reaches_the_tool(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(['point', '--name', 'Save', '--role', 'push button']), 0, out.getvalue())
        self.assertTrue(json.loads(out.getvalue())['found'])
        self.assertEqual(self.find.call_args.args, ('Save', 'push button', None, 1))

    def test_it_is_a_read_with_no_generation_and_no_label_argument(self):
        self.assertIn('point', api.OBSERVING)
        self.assertNotIn('point', api.MUTATING)
        self.assertIn('point', mcp.OBSERVATION_READS)
        schema = mcp.SPECS['point']['inputSchema']
        self.assertEqual(set(schema['properties']), {'name', 'role', 'app'})
        self.assertEqual(schema['required'], ['name'])


class PointLookup(MCPFixtures):
    def test_the_lookup_never_writes_to_the_accessibility_bus(self):
        # Stubbed below find: a stubbed find would hide the write its walk can make.
        self.stub_pointer_scene()
        desktop = SimpleNamespace(get_child_count=lambda: 0)
        atspi = SimpleNamespace(set_timeout=lambda *args: None, get_desktop=lambda index: desktop)
        with patch.object(a11y, '_atspi', return_value=atspi), \
                patch.object(ocr, 'read', return_value={'lines': []}), \
                patch.object(a11y, '_walk', wraps=a11y._walk) as walk, \
                patch.object(a11y, '_busctl', Mock(side_effect=AssertionError('bus reached'))) as bus:
            self.assertEqual(api.run('point', {'name': 'Save'}, by='agent'), MISS)
            bus.assert_not_called()
            self.assertIs(walk.call_args.kwargs['enable'], False)
            with self.assertRaisesRegex(AssertionError, 'bus reached'):
                a11y.find('Save')  # the default still enables, for a11y_find and wait


class PointDoctor(MCPFixtures):
    def test_doctor_says_whether_the_running_overlay_draws_points(self):
        launcher = Path(__file__).resolve().parents[1] / 'bin' / 'ai-mirror'
        listing = done(block('selected', 42, 'wayland/wayland-1'))
        session = {**os.environ, host.SIG: 'selected'}
        for kinds, status in ((done('grant playback ask\n'), 'unsupported'),
                              (done('grant playback ask point\n'), 'supported'),
                              (done('', code=1), 'unknown')):
            with self.subTest(status=status), patch.dict(os.environ, session), \
                    patch.object(subprocess, 'run', side_effect=[listing, done(f'{launcher}\n'), listing, kinds]):
                helper = api._doctor_confirmation_helper('wayland-1')
                self.assertEqual(helper.get('point'), status, helper)
                if status == 'unsupported':
                    self.assertEqual(helper['ask'], 'supported')
                    self.assertIn('Restart the Omarchy shell', helper['point_reason'])
