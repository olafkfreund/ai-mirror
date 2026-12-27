"""#30: a result a caller cannot check must not be wrong in the reassuring direction."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from ai_mirror.control import MirrorError

from test_invariants import Base, FakeHelper, grant


class Details(unittest.TestCase):
    """MirrorError carries the facts its message states in prose."""

    def test_details_are_kept(self):
        error = MirrorError('wrong_target', 'partial', {'delivered': 9, 'of': 14})
        self.assertEqual(error.details, {'delivered': 9, 'of': 14})

    def test_two_argument_calls_still_work(self):
        error = MirrorError('unavailable', 'no helper')
        self.assertEqual(error.details, {})
        self.assertEqual(str(error), 'unavailable: no helper')


if __name__ == '__main__':
    unittest.main()


class Surfaces(unittest.TestCase):
    """Both surfaces hand the details on; neither hides them in the sentence."""

    def test_cli_renders_details(self):
        import io, json, contextlib
        from unittest.mock import patch
        from ai_mirror import cli
        boom = MirrorError('wrong_target', 'partial: 9 of 14', {'delivered': 9, 'of': 14})
        out = io.StringIO()
        with patch.object(cli.api, 'run', side_effect=boom), contextlib.redirect_stdout(out):
            cli.main(['status'])
        error = json.loads(out.getvalue())['error']
        self.assertEqual(error['code'], 'wrong_target')
        self.assertEqual((error['delivered'], error['of']), (9, 14))

    def test_mcp_renders_details(self):
        import json
        from unittest.mock import patch
        from ai_mirror import mcp
        boom = MirrorError('wrong_target', 'partial: 9 of 14', {'delivered': 9, 'of': 14})
        with patch.object(mcp.api, 'run', side_effect=boom):
            result = mcp.call_tool('status', {})
        self.assertTrue(result['isError'])
        payload = json.loads(result['content'][0]['text'])
        self.assertEqual((payload['delivered'], payload['of']), (9, 14))


class LineOwners(unittest.TestCase):
    """encode can say which action emitted each line, so a partial delivery counts in actions."""

    def test_every_line_has_an_owner_in_order(self):
        from ai_mirror.input import encode
        actions = [{'type': 'type', 'text': 'hi'},
                   {'type': 'key', 'keys': ['CTRL', 'A']},
                   {'type': 'click', 'x': 1, 'y': 2, 'modifiers': ['SHIFT']}]
        lines, owners = encode(actions, with_owners=True)
        self.assertEqual(len(lines), len(owners))
        self.assertEqual(owners, sorted(owners))
        self.assertEqual(set(owners), {0, 1, 2})
        # the modifier's press and release both belong to the action that asked for it
        self.assertEqual(owners[-1], 2)

    def test_default_call_is_unchanged(self):
        from ai_mirror.input import encode
        self.assertIsInstance(encode([{'type': 'click', 'x': 1, 'y': 2}]), list)


class PartialDelivery(Base):
    """#30: a refusal partway through a batch must not claim nothing was sent."""

    def _run(self, fail_before_line):
        """Deliver a batch whose focus check starts refusing before line N."""
        from unittest.mock import patch
        from ai_mirror import control
        from ai_mirror.input import encode
        generation = grant()['generation']
        lines, owners = encode([{'type': 'type', 'text': 'AB'},
                                {'type': 'key', 'keys': ['Return']},
                                {'type': 'key', 'keys': ['CTRL', 'd']}], with_owners=True)
        helper = FakeHelper()
        calls = {'n': 0}

        def focus():
            calls['n'] += 1
            return 'WINDOW' if calls['n'] <= fail_before_line else 'OTHER'

        with patch.object(control.host, 'focused_address', side_effect=focus), \
             patch.object(control.host, 'windows', return_value=[]), \
             patch.object(control.host, 'layers', return_value=[]):
            with self.assertRaises(control.MirrorError) as caught:
                control.run_batch(lines, generation, helper, window='WINDOW', owners=owners)
        return caught.exception, lines, helper

    def test_nothing_delivered_reports_only_the_focus_refusal(self):
        error, lines, helper = self._run(fail_before_line=0)
        self.assertIn('focus is on another window -- observe again; input was NOT sent', str(error))
        self.assertEqual(error.details, {'focused': {'withheld': True}})
        self.assertEqual([line for line in helper.sent if line != 'C'], [])

    def test_a_delivered_prefix_is_reported(self):
        error, lines, helper = self._run(fail_before_line=2)
        sent = [line for line in helper.sent if line != 'C']
        self.assertEqual(len(sent), 2)
        self.assertNotIn('input was NOT sent', str(error))
        self.assertIn('partial: 2 of %d lines delivered' % len(lines), str(error))
        self.assertEqual(error.details['delivered'], 2)
        self.assertEqual(error.details['of'], len(lines))

    def test_the_count_is_in_actions_too(self):
        error, lines, _ = self._run(fail_before_line=2)
        self.assertEqual(error.details['actions_total'], 3)
        self.assertEqual(error.details['actions_completed'], 2)
        self.assertIn('actions', str(error))


class Codes(Base):
    """#31: "you aimed at the wrong thing" and "you lost control" are different answers."""

    def test_a_focus_mismatch_is_wrong_target(self):
        from unittest.mock import patch
        from ai_mirror import control
        with patch.object(control.host, 'focused_address', return_value='OTHER'), \
             patch.object(control.host, 'layers', return_value=[]):
            with self.assertRaises(control.MirrorError) as caught:
                control._require_target('WINDOW')
        self.assertEqual(caught.exception.code, 'wrong_target')

    def test_a_moved_generation_is_still_stale_generation(self):
        from ai_mirror import control
        granted = grant()
        with self.assertRaises(control.MirrorError) as caught:
            control.require_agent(granted['generation'] + 1)
        self.assertEqual(caught.exception.code, 'stale_generation')


class Baseline(Base):
    """#29: surfaces mapped since the grant are in the way; the furniture is not."""

    def _type_with(self, at_grant, now_mapped):
        from unittest.mock import patch
        from ai_mirror import control
        with patch.object(control.host, 'layers', return_value=at_grant):
            generation = grant()['generation']
        helper = FakeHelper()
        with patch.object(control.host, 'layers', return_value=now_mapped), \
             patch.object(control.host, 'focused_address', return_value='WINDOW'):
            return helper, control.run_batch(['T hi'], generation, helper, window='WINDOW')

    def test_an_unreadable_baseline_does_not_refuse_everything(self):
        # "We could not look" must not become "everything is suspicious", which
        # would refuse all typing for the life of the grant.
        from unittest.mock import patch
        from ai_mirror import control
        with patch.object(control.host, 'layers', side_effect=RuntimeError('no compositor')):
            generation = grant()['generation']
        self.assertNotIn('baseline_surfaces', control.read_state())
        helper = FakeHelper()
        with patch.object(control.host, 'layers', return_value=[{'address': '0x1', 'namespace': 'panel',
                                                                'level': 3, 'monitor': 'eDP-1'}]), \
             patch.object(control.host, 'focused_address', return_value='WINDOW'):
            control.run_batch(['T hi'], generation, helper, window='WINDOW')
        self.assertEqual(helper.sent, ['T hi'])

    def test_a_surface_below_the_keyboard_levels_is_not_in_the_way(self):
        bar = {'address': '0xbar', 'namespace': 'omarchy-bar', 'level': 2, 'monitor': 'eDP-1'}
        wallpaper = {'address': '0xwall', 'namespace': 'new-wallpaper', 'level': 0, 'monitor': 'eDP-1'}
        helper, _ = self._type_with([bar], [bar, wallpaper])
        self.assertEqual(helper.sent, ['T hi'])


class Doctor(Base):
    """#32: the check that exists for "nothing works" must not pass when nothing works."""

    def setUp(self):
        super().setUp()
        from unittest.mock import patch
        from ai_mirror import api
        self.enterContext(patch.object(api, '_doctor_confirmation_helper', return_value={}))

    def test_an_unreachable_compositor_fails(self):
        import os
        from unittest.mock import patch
        from ai_mirror import api
        with patch.object(api.host, 'diagnostic_session',
                          side_effect=RuntimeError('Hyprland: HYPRLAND_INSTANCE_SIGNATURE not set!')), \
             patch.object(api, '_doctor_capabilities', return_value={}), \
             patch.dict(os.environ, {'HYPRLAND_INSTANCE_SIGNATURE': '', 'WAYLAND_DISPLAY': ''}):
            report = api.doctor()
        self.assertFalse(report['ok'])
        self.assertIn('HYPRLAND_INSTANCE_SIGNATURE', ' '.join(report['unset']))
        self.assertIn('no desktop session', report['hint'])

    def test_a_reachable_compositor_passes(self):
        from unittest.mock import patch
        from ai_mirror import api
        with patch.object(api.host, 'diagnostic_session', return_value=({api.host.SIG: 'test_sig'}, 'wayland-1')), \
             patch.object(api, '_doctor_capabilities', return_value={}), \
             patch.object(api.shutil, 'which', return_value='/bin/true'), \
             patch.object(api.control, 'helper_binary', return_value='/bin/true'):
            report = api.doctor()
        self.assertTrue(report['ok'])
        self.assertEqual(report['compositor'], 'reachable')


class Content(unittest.TestCase):
    """#33: content: true must mean there is something to find or act on."""

    def test_anonymous_groupings_are_not_content(self):
        from ai_mirror import a11y
        row = {'id': '11.0.0.0.0', 'role': 'grouping', 'name': '', 'states': ['sensitive']}
        self.assertFalse(a11y._actionable(row, 5))

    def test_a_named_node_is_content(self):
        from ai_mirror import a11y
        self.assertTrue(a11y._actionable({'role': 'push button', 'name': 'Place order'}, 3))

    def test_an_actionable_unnamed_node_is_content(self):
        from ai_mirror import a11y
        self.assertTrue(a11y._actionable({'role': 'entry', 'name': '', 'actions': ['activate']}, 4))

    def test_a_shallow_named_node_is_not_content(self):
        # An application or its frame is not content, however well named.
        from ai_mirror import a11y
        self.assertFalse(a11y._actionable({'role': 'frame', 'name': 'Text Editor'}, 1))

    def test_the_note_distinguishes_empty_from_unusable(self):
        from ai_mirror import a11y
        nothing = a11y._coverage(visited=2, deep=False, truncated=False, actionable=False)
        hollow = a11y._coverage(visited=24, deep=True, truncated=False, actionable=False)
        self.assertIn('no controls under them', nothing['note'])
        self.assertIn('no named or actionable nodes', hollow['note'])
        self.assertFalse(hollow['content'])


class Attribution(Base):
    """#34: the person deciding is told who wants their desktop."""

    def test_the_cli_asks_as_an_agent(self):
        import io, json, contextlib
        from ai_mirror import cli
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli.main(['control', 'agent'])
        self.assertEqual(json.loads(out.getvalue())['request']['by'], 'agent')

    def test_turning_control_off_is_still_the_human(self):
        # Super+Shift+Escape runs this, and it is the person pressing it.
        import io, contextlib
        from unittest.mock import patch
        from ai_mirror import cli
        seen = {}
        with patch.object(cli.api, 'run', side_effect=lambda op, args, by='human': seen.update(by=by) or {}), \
             contextlib.redirect_stdout(io.StringIO()):
            cli.main(['control', 'off'])
        self.assertEqual(seen['by'], 'human')


class RegionForms(unittest.TestCase):
    """#35: the CLI accepts the form the MCP tool description hands an agent."""

    def test_both_forms_parse_the_same(self):
        from ai_mirror.cli import region
        self.assertEqual(region('967,38,922,700'), [967, 38, 922, 700])
        self.assertEqual(region('[967,38,922,700]'), [967, 38, 922, 700])
        self.assertEqual(region('[967, 38, 922, 700]'), [967, 38, 922, 700])

    def test_the_error_names_the_expected_form(self):
        import argparse
        from ai_mirror.cli import region
        with self.assertRaises(argparse.ArgumentTypeError) as caught:
            region('967,38,922')
        self.assertIn('x,y,width,height', str(caught.exception))


class SetText(unittest.TestCase):
    """#36: two causes, two messages -- one of them tells the caller what does work."""

    class FakeAccessible:
        def __init__(self, editable):
            self._editable = editable

        def get_editable_text_iface(self):
            return self._editable

        def get_role_name(self):
            return 'entry'

        def get_name(self):
            return 'Customer'

    def _act(self, accessible, text):
        from unittest.mock import patch
        from ai_mirror import a11y
        from ai_mirror.control import MirrorError
        with patch.object(a11y, 'resolve', return_value=(accessible, None)):
            with self.assertRaises(MirrorError) as caught:
                a11y.act('11.0.0', 'set_text', text)
        return caught.exception

    def test_missing_text_says_so(self):
        error = self._act(self.FakeAccessible(editable=object()), None)
        self.assertEqual(str(error), 'unsupported: set_text needs text')

    def test_a_missing_interface_names_the_path_that_works(self):
        error = self._act(self.FakeAccessible(editable=None), 'Ada Lovelace')
        self.assertIn('EditableText', str(error))
        self.assertIn('focus', str(error))
        self.assertIn('input', str(error))

    def test_every_a11y_write_is_guarded(self):
        from unittest.mock import MagicMock, patch
        from ai_mirror import a11y, guard
        guard.arm()
        self.addCleanup(guard.disarm)
        acc = MagicMock()
        acc.get_action_iface().get_n_actions.return_value = 1
        acc.get_action_iface().get_action_name.return_value = 'click'
        with patch.object(a11y, 'resolve', return_value=(acc, None)):
            for action in ('click', 'focus', 'set_text'):
                with self.assertRaises(guard.Blocked):
                    a11y.act('1.0.0', action, 'x')


class ClickSemantics(unittest.TestCase):
    """#65: click names a real default action or refuses; no first-action fallback."""

    def _run(self, names, do_action=True):
        from unittest.mock import MagicMock, patch
        from ai_mirror import a11y
        acc = MagicMock()
        acc.get_action_iface().get_n_actions.return_value = len(names)
        acc.get_action_iface().get_action_name.side_effect = lambda i: names[i]
        write = MagicMock(side_effect=lambda seam, call: call())
        acc.get_action_iface().do_action.return_value = do_action
        with patch.object(a11y, 'resolve', return_value=(acc, None)), patch.object(a11y, '_write', write):
            try:
                return a11y.act('1.0.0', 'click'), write, acc, None
            except MirrorError as exc:
                return None, write, acc, exc

    def test_unknown_action_is_unsupported_and_not_written(self):
        _, write, _, exc = self._run(['showContextMenu'])
        self.assertEqual(exc.code, 'unsupported')
        write.assert_not_called()

    def test_default_click_name_runs(self):
        _, _, acc, exc = self._run(['doDefault'])
        self.assertIsNone(exc)
        acc.get_action_iface().do_action.assert_called_with(0)

    def test_refusal_is_unavailable(self):
        _, _, _, exc = self._run(['press'], do_action=False)
        self.assertEqual(exc.code, 'unavailable')


class ReadBack(unittest.TestCase):
    """#65: act() looks again after writing and says what it saw."""

    def _act(self, action, text=None, after_text='x', after_role='entry', **kw):
        from unittest.mock import MagicMock, patch
        from ai_mirror import a11y
        acc = MagicMock()
        acc.get_role_name.return_value = 'entry'
        acc.get_text_iface().get_text.return_value = after_text
        iface = acc.get_action_iface()
        iface.get_n_actions.return_value = 1
        iface.get_action_name.return_value = 'press'
        def write(seam, call):
            acc.get_role_name.return_value = after_role
            return True
        with patch.object(a11y, 'resolve', return_value=(acc, None)), patch.object(a11y, '_write', write):
            return a11y.act('1.0.0', action, text, timeout=0.1, **kw)

    def test_set_text_mismatch_is_not_confirmed_and_truncated(self):
        with self.assertRaises(MirrorError) as c:
            self._act('set_text', 'want', after_text='y' * 500)
        self.assertEqual(c.exception.code, 'not_confirmed')
        self.assertEqual(len(c.exception.details['text']), 120)
        self.assertEqual(c.exception.details['length'], 500)

    def test_read_back_asks_for_an_explicit_end(self):
        from unittest.mock import MagicMock
        from ai_mirror import a11y
        acc = MagicMock()
        acc.get_text_iface().get_character_count.return_value = 3
        acc.get_text_iface().get_text.side_effect = lambda start, end: 'abc' if end == 3 else ''
        self.assertEqual(a11y._full_text(acc), 'abc')

    def test_set_text_match_is_verified(self):
        self.assertIs(self._act('set_text', 'want', after_text='want')['verified'], True)

    def test_different_role_means_no_states_after(self):
        out = self._act('click', after_role='dialog')
        self.assertIsNone(out['states_after'])

    def test_click_is_not_verified_and_carries_a_note(self):
        out = self._act('click')
        self.assertIsNone(out['verified'])
        self.assertIn('note', out)

    def test_focus_is_verified_by_the_focused_state(self):
        from unittest.mock import patch
        from ai_mirror import a11y
        with patch.object(a11y, '_states', lambda acc, node_id, Atspi: ['focused']):
            self.assertIs(self._act('focus')['verified'], True)
        with patch.object(a11y, '_states', lambda acc, node_id, Atspi: []):
            with self.assertRaises(MirrorError) as c:
                self._act('focus')
        self.assertEqual(c.exception.code, 'not_confirmed')

    def test_a_failed_read_back_says_the_action_landed(self):
        from unittest.mock import MagicMock, patch
        from ai_mirror import a11y
        before = MagicMock()
        before.get_role_name.return_value = 'push button'
        before.get_action_iface().get_n_actions.return_value = 1
        before.get_action_iface().get_action_name.return_value = 'press'
        calls = iter([(before, None)])

        def resolve(node_id):
            try:
                return next(calls)
            except StopIteration:
                raise MirrorError('sensitive', 'now inside a password manager') from None
        with patch.object(a11y, 'resolve', resolve), patch.object(a11y, '_write', lambda seam, call: True):
            with self.assertRaises(MirrorError) as c:
                a11y.act('1.0.0', 'click', timeout=0.1)
        self.assertEqual(c.exception.code, 'unavailable')
        self.assertTrue(c.exception.details['delivered'])
        self.assertIn('do not repeat', str(c.exception))

    def test_a_bad_timeout_refuses_before_writing(self):
        from unittest.mock import patch
        from ai_mirror import a11y
        writes = []
        with patch.object(a11y, 'resolve', side_effect=AssertionError('resolved')), \
                patch.object(a11y, '_write', lambda seam, call: writes.append(seam)):
            for bad in (-1, float('nan')):
                with self.assertRaises(ValueError):
                    a11y.act('1.0.0', 'click', timeout=bad)
        self.assertEqual(writes, [])


class Departed(unittest.TestCase):
    """#39: what left the baseline, so a returning surface reads differently from a new one."""

    def test_names_are_added_once(self):
        from ai_mirror.control import _forget_departed
        first = _forget_departed([], {'notification'})
        self.assertEqual(first, ['notification'])
        self.assertEqual(_forget_departed(first, {'notification'}), ['notification'])

    def test_the_list_is_capped(self):
        from ai_mirror.control import _forget_departed, DEPARTED_CAP
        departed = []
        for i in range(DEPARTED_CAP + 10):
            departed = _forget_departed(departed, {f'surface-{i:03d}'})
        self.assertEqual(len(departed), DEPARTED_CAP)
        # the oldest go first, so the most recent are what a message can name
        self.assertIn(f'surface-{DEPARTED_CAP + 9:03d}', departed)
        self.assertNotIn('surface-000', departed)


class ContinuousPresence(Base):
    """#39: exempt while mapped continuously since the grant, not merely present at it."""

    def _grant_with(self, namespaces):
        from unittest.mock import patch
        from ai_mirror import control
        layers = [{'address': f'0x{i}', 'namespace': ns, 'level': 2 if ns != 'omarchy-background' else 0,
                   'monitor': 'eDP-1'} for i, ns in enumerate(namespaces)]
        with patch.object(control.host, 'layers', return_value=layers):
            return grant()['generation']

    def _baseline(self):
        from ai_mirror import control
        return [namespace for _, namespace in control.read_state()['baseline_surfaces']]

    def _check_with(self, namespaces, generation):
        """Run the guard as a window-addressed line would, with these layers mapped."""
        from unittest.mock import patch
        from ai_mirror import control
        layers = [{'address': f'0x{i}', 'namespace': ns, 'level': 2 if ns != 'omarchy-background' else 0,
                   'monitor': 'eDP-1'} for i, ns in enumerate(namespaces)]
        helper = FakeHelper()
        with patch.object(control.host, 'layers', return_value=layers), \
             patch.object(control.host, 'focused_address', return_value='WINDOW'):
            try:
                control.run_batch(['T hi'], generation, helper, window='WINDOW')
                return None
            except control.MirrorError as error:
                return error

    def test_a_surface_that_goes_leaves_the_baseline(self):
        from ai_mirror import control
        generation = self._grant_with(['omarchy-background', 'omarchy-bar', 'omarchy-ai-mirror-confirm'])
        self.assertIn('omarchy-ai-mirror-confirm', self._baseline())
        self.assertIsNone(self._check_with(['omarchy-background', 'omarchy-bar'], generation))
        state = control.read_state()
        self.assertEqual(self._baseline(), ['omarchy-background', 'omarchy-bar'])
        self.assertEqual(state['baseline_departed'], ['omarchy-ai-mirror-confirm'])

    def test_a_level_zero_surface_is_not_dropped(self):
        from ai_mirror import control
        generation = self._grant_with(['omarchy-background', 'omarchy-bar'])
        self.assertIsNone(self._check_with(['omarchy-background', 'omarchy-bar'], generation))
        self.assertEqual(self._baseline(),
                         ['omarchy-background', 'omarchy-bar'])

    def test_an_unchanged_baseline_is_not_rewritten(self):
        from unittest.mock import patch
        from ai_mirror import control
        generation = self._grant_with(['omarchy-background', 'omarchy-bar'])
        with patch.object(control, '_write', wraps=control._write) as write:
            self.assertIsNone(self._check_with(['omarchy-background', 'omarchy-bar'], generation))
        self.assertEqual(write.call_count, 1)  # only the admitted input refresh

    def test_a_surface_that_went_and_came_back_is_refused(self):
        generation = self._grant_with(['omarchy-background', 'omarchy-bar', 'notification'])
        self.assertIsNone(self._check_with(['omarchy-background', 'omarchy-bar'], generation))
        error = self._check_with(['omarchy-background', 'omarchy-bar', 'notification'], generation)
        self.assertIsNotNone(error)
        self.assertEqual(error.code, 'wrong_target')
        self.assertIn('notification', str(error))

    def test_the_two_shapes_read_differently(self):
        generation = self._grant_with(['omarchy-background', 'omarchy-bar', 'notification'])
        self._check_with(['omarchy-background', 'omarchy-bar'], generation)
        came_back = self._check_with(['omarchy-background', 'omarchy-bar', 'notification'], generation)
        self.assertIn('went away and came back', str(came_back))
        brand_new = self._check_with(['omarchy-background', 'omarchy-bar', 'nixi'], generation)
        self.assertIn('opened since control was granted', str(brand_new))
        self.assertNotIn('went away and came back', str(brand_new))

    def _recorder(self, generation, closed):
        from ai_mirror import events
        rec = events.Recorder()
        rec.clear(generation)
        rec.closed.extend((name, None) for name in closed)
        return rec

    def _check_recorded(self, rec, namespaces, generation):
        from unittest.mock import patch
        from ai_mirror import events
        with patch.object(events, 'RECORDER', rec):
            return self._check_with(namespaces, generation)

    def test_a_close_seen_in_events_counts_though_it_is_back(self):
        from ai_mirror import control
        names = ['omarchy-background', 'omarchy-bar', 'omarchy-audio']
        generation = self._grant_with(names)
        error = self._check_recorded(self._recorder(generation, ['omarchy-audio']), names, generation)
        self.assertEqual(error.code, 'wrong_target')
        self.assertIn('went away and came back', str(error))
        state = control.read_state()
        self.assertIn('omarchy-audio', state['baseline_departed'])
        self.assertNotIn('omarchy-audio', self._baseline())

    def test_without_a_recording_the_quick_return_goes_unseen(self):
        from ai_mirror import control, events
        names = ['omarchy-background', 'omarchy-bar', 'omarchy-audio']
        generation = self._grant_with(names)
        self.assertIsNone(self._check_recorded(events.Recorder(), names, generation))
        self.assertIn('omarchy-audio', self._baseline())

    def test_a_recording_of_another_generation_is_ignored(self):
        names = ['omarchy-background', 'omarchy-bar', 'omarchy-audio']
        generation = self._grant_with(names)
        rec = self._recorder(generation + 1, ['omarchy-audio'])
        self.assertIsNone(self._check_recorded(rec, names, generation))

    def test_a_close_seen_in_events_and_still_gone_is_only_departed(self):
        from ai_mirror import control
        generation = self._grant_with(['omarchy-background', 'omarchy-bar', 'omarchy-audio'])
        rec = self._recorder(generation, ['omarchy-audio'])
        self.assertIsNone(self._check_recorded(rec, ['omarchy-background', 'omarchy-bar'], generation))
        state = control.read_state()
        self.assertEqual(self._baseline(), ['omarchy-background', 'omarchy-bar'])
        self.assertEqual(state['baseline_departed'], ['omarchy-audio'])

    def test_closed_since_grant_without_a_generation_is_empty(self):
        from ai_mirror import control
        self.assertEqual(control._closed_since_grant(None), [])


class ValueRows(unittest.TestCase):
    """#70: a slider or spin button reports its value, and never as nan."""

    NAN = float('nan')

    def _acc(self, iface='unset'):
        from unittest.mock import MagicMock
        acc = MagicMock()
        acc.get_role_name.return_value = 'slider'
        acc.get_name.return_value = 'Volume'
        acc.get_state_set.return_value = None
        acc.get_component_iface.return_value = None
        acc.get_action_iface.return_value = None
        acc.get_text_iface.return_value = None
        acc.get_value_iface.return_value = iface if iface != 'unset' else None
        return acc

    def _value(self, current, lo=0.0, hi=10.0, step=1.0):
        from unittest.mock import MagicMock
        # spec: a guessed method name raises instead of passing on a mock
        v = MagicMock(spec=['get_current_value', 'get_minimum_value', 'get_maximum_value',
                            'get_minimum_increment', 'set_current_value'])
        v.get_current_value.return_value = current
        v.get_minimum_value.return_value = lo
        v.get_maximum_value.return_value = hi
        v.get_minimum_increment.return_value = step
        return v

    def test_value_only_when_the_iface_is_there(self):
        from ai_mirror import a11y
        self.assertNotIn('value', a11y._node(self._acc(), '1.0.0', None))
        row = a11y._node(self._acc(self._value(4.0)), '1.0.0', None)
        self.assertEqual(row['value'], [4.0, 0.0, 10.0, 1.0])

    def test_nan_bound_becomes_none(self):
        from ai_mirror import a11y
        row = a11y._node(self._acc(self._value(4.0, self.NAN, 10.0, self.NAN)), '1.0.0', None)
        self.assertEqual(row['value'], [4.0, None, 10.0, None])

    def test_nan_current_omits_the_field(self):
        from ai_mirror import a11y
        self.assertNotIn('value', a11y._node(self._acc(self._value(self.NAN)), '1.0.0', None))

    def test_states_never_read_the_value(self):
        from ai_mirror import a11y
        acc = self._acc(self._value(4.0))
        a11y._states(acc, '1.0.0', None)
        acc.get_value_iface.assert_not_called()

    def test_value_alone_is_content(self):
        from ai_mirror import a11y
        row = {'role': 'slider', 'name': '', 'value': [4.0, 0.0, 10.0, 1.0]}
        self.assertTrue(a11y._actionable(row, a11y.CONTENT_DEPTH))

    def test_tree_keeps_a_quiet_role_row_with_a_value(self):
        from unittest.mock import patch
        from ai_mirror import a11y
        acc = self._acc(self._value(4.0))
        acc.get_role_name.return_value = 'filler'
        acc.get_name.return_value = ''
        with patch.object(a11y, '_walk', return_value=iter([('1.0.0', acc, 2, None, None, None, 'filler')])), \
                patch.object(a11y.HostVerdict, 'late', return_value={}):
            nodes = a11y.tree()['nodes']
        self.assertEqual([n['id'] for n in nodes], ['1.0.0'])


class SetValue(Base):
    """#70: set_value validates first, writes once, and reads the number back."""

    NAN = float('nan')

    def _acc(self, current=4.0, lo=0.0, hi=10.0, step=1.0):
        from unittest.mock import MagicMock
        acc = MagicMock()
        acc.get_role_name.return_value = 'slider'
        acc.get_state_set.return_value = None
        v = MagicMock(spec=['get_current_value', 'get_minimum_value', 'get_maximum_value',
                            'get_minimum_increment', 'set_current_value'])
        v.get_current_value.return_value = current
        v.get_minimum_value.return_value = lo
        v.get_maximum_value.return_value = hi
        v.get_minimum_increment.return_value = step
        acc.get_value_iface.return_value = v
        return acc

    def _set(self, wanted, read=(), write=True, resolve=None, **kw):
        """`read`: what each probe sees (a number, or None for a stale node)."""
        from unittest.mock import patch
        from ai_mirror import a11y
        before, writes = self._acc(**kw), []
        reads = iter(read)

        def default_resolve(node_id):
            seen = next(reads, read[-1] if read else before.get_value_iface().get_current_value())
            if seen is None:
                raise MirrorError('stale_node', 'gone')
            before.get_value_iface().get_current_value.return_value = seen
            return before, None
        calls = iter([(before, None)])

        def first_then_reads(node_id):
            try:
                return next(calls)
            except StopIteration:
                return (resolve or default_resolve)(node_id)

        def stub_write(seam, call):
            writes.append(seam)
            return bool(call()) and write
        with patch.object(a11y, 'resolve', first_then_reads), patch.object(a11y, '_write', stub_write):
            try:
                return a11y.act('1.0.0', 'set_value', timeout=0.1, value=wanted), writes
            except Exception as exc:
                exc.writes = writes
                raise

    def test_a_bad_value_refuses_before_anything(self):
        from unittest.mock import patch
        from ai_mirror import a11y
        with patch.object(a11y, 'resolve', side_effect=AssertionError('resolved')), \
                patch.object(a11y, '_write', side_effect=AssertionError('written')):
            for bad in (True, self.NAN, '3', None, float('inf')):
                with self.assertRaises(ValueError):
                    a11y.act('1.0.0', 'set_value', value=bad)

    def test_no_value_iface_is_unsupported(self):
        from unittest.mock import patch
        from ai_mirror import a11y
        acc = self._acc()
        acc.get_value_iface.return_value = None
        with patch.object(a11y, 'resolve', return_value=(acc, None)):
            with self.assertRaises(MirrorError) as c:
                a11y.act('1.0.0', 'set_value', value=1)
        self.assertEqual(c.exception.code, 'unsupported')

    def test_out_of_range_is_invalid_and_not_written(self):
        with self.assertRaises(MirrorError) as c:
            self._set(11)
        self.assertEqual(c.exception.code, 'invalid')
        self.assertEqual(c.exception.writes, [])

    def test_degenerate_or_unknown_bounds_are_not_a_range(self):
        for lo, hi in ((0.0, 0.0), (None, None), (self.NAN, 10.0)):
            out, writes = self._set(50, read=[50], lo=lo, hi=hi)
            self.assertTrue(out['verified'])
            self.assertEqual(writes, ['set_current_value'])

    def test_already_set_is_not_written(self):
        out, writes = self._set(4)
        self.assertEqual(writes, [])
        self.assertIs(out['changed'], False)
        self.assertEqual(out['waited_ms'], 0)

    def test_within_a_step_is_still_a_change(self):
        out, writes = self._set(4.4, read=[4.4])
        self.assertEqual(writes, ['set_current_value'])
        self.assertIs(out['changed'], True)

    def test_read_back_matches_is_verified(self):
        out, _ = self._set(5, read=[5.0])
        self.assertIs(out['verified'], True)
        self.assertEqual((out['value_before'], out['value_after']), (4.0, 5.0))

    def test_read_back_mismatch_is_not_confirmed(self):
        with self.assertRaises(MirrorError) as c:
            self._set(5, read=[4.0])
        self.assertEqual(c.exception.code, 'not_confirmed')
        self.assertEqual(c.exception.details, {'value': 4.0, 'wanted': 5, 'delivered': True})

    def test_float32_rounding_is_within_tolerance(self):
        out, _ = self._set(0.7, read=[0.6999999880], step=0.0)
        self.assertTrue(out['verified'])

    def test_a_stale_node_on_the_first_probe_is_not_yet(self):
        out, _ = self._set(5, read=[None, 5.0])
        self.assertTrue(out['verified'])

    def test_nan_read_back_is_not_confirmed_without_nan(self):
        with self.assertRaises(MirrorError) as c:
            self._set(5, read=[self.NAN])
        self.assertEqual(c.exception.code, 'not_confirmed')
        self.assertIsNone(c.exception.details['value'])

    def test_a_failed_read_back_says_it_was_delivered(self):
        def gone(node_id):
            raise MirrorError('sensitive', 'now inside a password manager')
        with self.assertRaises(MirrorError) as c:
            self._set(5, resolve=gone)
        self.assertEqual(c.exception.code, 'unavailable')
        self.assertTrue(c.exception.details['delivered'])

    def test_a_refused_write_is_unavailable(self):
        with self.assertRaises(MirrorError) as c:
            self._set(5, write=False)
        self.assertEqual(c.exception.code, 'unavailable')

    def test_the_guard_blocks_an_unpatched_write(self):
        from unittest.mock import patch
        from ai_mirror import a11y, guard
        with patch.object(a11y, 'resolve', return_value=(self._acc(), None)):
            with self.assertRaises(guard.Blocked):
                a11y.act('1.0.0', 'set_value', value=5)


class Select(Base):
    """#70: select goes through the nearest container's Selection interface."""

    def _acc(self, role='list item', name='b', selected=False, sel=None):
        from unittest.mock import MagicMock
        acc = MagicMock()
        acc.get_role_name.return_value = role
        acc.get_name.return_value = name
        acc.get_state_set.return_value = None
        acc.get_selection_iface.return_value = sel
        return acc

    def _sel(self, chosen=(), select=True):
        """`chosen`: selected from the start. Otherwise selecting is what selects."""
        from unittest.mock import MagicMock
        sel = MagicMock(spec=['select_child', 'is_child_selected'])
        done = set(chosen)

        def pick(i):
            done.add(i)
            return select
        sel.is_child_selected.side_effect = lambda i: i in done
        sel.select_child.side_effect = pick
        return sel

    def _run(self, node_id='1.0.3.2', nodes=None, expect=None, write=True, states=None, timeout=0.1):
        """`nodes`: id -> accessible, or a callable for later probes; unknown ids are stale."""
        from unittest.mock import patch
        from ai_mirror import a11y
        writes = []

        def resolve(i):
            n = nodes(i) if callable(nodes) else nodes.get(i)
            if n is None:
                raise MirrorError('stale_node', 'gone')
            return n, None

        def stub_write(seam, call):
            writes.append(seam)
            return bool(call()) and write
        with patch.object(a11y, 'resolve', resolve), patch.object(a11y, '_write', stub_write), \
                patch.object(a11y, '_states', lambda acc, i, At: list(states(i, bool(writes)) if states else [])):
            try:
                return a11y.act(node_id, 'select', expect=expect, timeout=timeout), writes
            except Exception as exc:
                exc.writes = writes
                raise

    def test_direct_parent(self):
        sel = self._sel()
        out, writes = self._run(nodes={'1.0.3': self._acc(sel=sel), '1.0.3.2': self._acc()})
        self.assertEqual((out['selected_via'], writes), (1, ['select_child']))
        sel.select_child.assert_called_once_with(2)
        self.assertIs(out['changed'], True)

    def test_grandparent_uses_the_selected_nodes_own_states(self):
        sel = self._sel()
        nodes = {'1.0.3.2': self._acc(), '1.0.3': self._acc(role='list item', name='row'),
                 '1.0': self._acc(sel=sel)}
        out, _ = self._run(nodes=nodes, states=lambda i, wrote: ['focusable'] if i == '1.0.3' else ['editable'])
        self.assertEqual(out['selected_via'], 2)
        self.assertEqual(out['selected'], {'role': 'list item', 'name': 'row'})
        self.assertEqual((out['states_before'], out['states_after']), (['focusable'], ['focusable']))
        sel.select_child.assert_called_once_with(3)

    def test_nothing_within_depth_is_unsupported(self):
        nodes = {i: self._acc() for i in ('1.0.3.2', '1.0.3', '1.0', '1')}
        with self.assertRaises(MirrorError) as c:
            self._run(nodes=nodes)
        self.assertEqual((c.exception.code, c.exception.writes), ('unsupported', []))

    def test_an_id_near_the_application_does_not_run_off_the_path(self):
        with self.assertRaises(MirrorError) as c:
            self._run(node_id='3.0', nodes={'3': self._acc(), '3.0': self._acc()})
        self.assertEqual(c.exception.code, 'unsupported')

    def test_a_shifted_list_is_stale_and_not_written(self):
        sel = self._sel()
        nodes = {'1.0.3': self._acc(sel=sel), '1.0.3.2': self._acc(name='other')}
        with self.assertRaises(MirrorError) as c:
            self._run(nodes=nodes, expect={'name': 'b'})
        self.assertEqual((c.exception.code, c.exception.writes), ('stale_node', []))

    def test_already_selected_is_not_written(self):
        sel = self._sel(chosen=[2])
        out, writes = self._run(nodes={'1.0.3': self._acc(sel=sel), '1.0.3.2': self._acc()},
                                states=lambda i, wrote: ['selected'])
        self.assertEqual((writes, out['changed'], out['waited_ms']), ([], False, 0))

    def test_confirmed_by_is_child_selected(self):
        sel = self._sel()
        out, writes = self._run(nodes={'1.0.3': self._acc(sel=sel), '1.0.3.2': self._acc()})
        self.assertEqual((out['verified'], writes, out['states_after']), (True, ['select_child'], []))

    def test_confirmed_by_the_selected_state(self):
        sel = self._sel()
        sel.is_child_selected.side_effect = lambda i: False
        out, _ = self._run(nodes={'1.0.3': self._acc(sel=sel), '1.0.3.2': self._acc()},
                           states=lambda i, wrote: ['selected'] if wrote else [])
        self.assertEqual((out['changed'], out['states_after']), (True, ['selected']))

    def test_a_stale_container_on_the_first_probe_is_not_yet(self):
        sel = self._sel()
        item = self._acc()
        calls = {'n': 0}

        def nodes(i):
            if i == '1.0.3':
                calls['n'] += 1
                return None if calls['n'] == 2 else self._acc(sel=sel)  # _select, probe 1
            return item
        out, _ = self._run(nodes=nodes, states=lambda i, wrote: ['selected'] if wrote else [])
        self.assertEqual((out['changed'], calls['n']), (True, 3))

    def test_a_vanished_item_is_not_confirmed(self):
        sel = self._sel()
        item = self._acc()
        seen = {'n': 0}

        def nodes(i):
            if i == '1.0.3.2':
                seen['n'] += 1
                return item if seen['n'] <= 2 else None
            return self._acc(sel=sel)
        with self.assertRaises(MirrorError) as c:
            self._run(nodes=nodes)
        self.assertEqual(c.exception.code, 'not_confirmed')

    def test_a_window_that_turned_private_after_the_last_look_gives_no_states(self):
        from unittest.mock import patch
        from ai_mirror import a11y
        sel, polled = self._sel(), []
        item = self._acc()
        sel.is_child_selected.side_effect = lambda i: False
        poll = a11y._poll_readback

        def nodes(i):
            if polled:
                raise MirrorError('sensitive', 'now a private window')
            return self._acc(sel=sel) if i == '1.0.3' else item

        def polling(*args):
            result = poll(*args)
            polled.append(result)
            return result
        with patch.object(a11y, '_poll_readback', polling), self.assertRaises(MirrorError) as c:
            self._run(nodes=nodes, states=lambda i, wrote: ['focused'])
        self.assertEqual((c.exception.code, c.exception.details), ('unavailable', {'delivered': True}))

    def test_a_refused_write_is_unavailable(self):
        sel = self._sel(select=False)
        with self.assertRaises(MirrorError) as c:
            self._run(nodes={'1.0.3': self._acc(sel=sel), '1.0.3.2': self._acc()}, write=False)
        self.assertEqual(c.exception.code, 'unavailable')

    def test_a_failed_read_back_says_it_was_delivered(self):
        sel = self._sel()
        item = self._acc()
        seen = {'n': 0}

        def nodes(i):
            seen['n'] += 1
            if seen['n'] > 3:
                raise MirrorError('sensitive', 'now inside a password manager')
            return self._acc(sel=sel) if i == '1.0.3' else item
        with self.assertRaises(MirrorError) as c:
            self._run(nodes=nodes)
        self.assertEqual(c.exception.code, 'unavailable')
        self.assertTrue(c.exception.details['delivered'])

    def test_the_guard_blocks_an_unpatched_write(self):
        from unittest.mock import patch
        from ai_mirror import a11y, guard
        sel = self._sel()
        nodes = {'1.0.3': self._acc(sel=sel), '1.0.3.2': self._acc()}
        with patch.object(a11y, 'resolve', lambda i: (nodes[i], None)):
            with self.assertRaises(guard.Blocked):
                a11y.act('1.0.3.2', 'select')
