from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from ai_mirror import risk


def field(role='entry', name='Search', multi_line=False, dialog_text=''):
    return dict(role=role, names=[name], multi_line=multi_line, dialog_text=dialog_text)


def key(*keys, kind='key', **kwargs):
    return dict(type=kind, keys=list(keys), **kwargs)


def typed(text):
    return dict(type='type', text=text)


class RiskInput(unittest.TestCase):
    def test_terminal_shortcuts(self):
        for focus in (field('terminal'), field(multi_line=True)):
            for keys in [('CTRL', 'M'), ('CTRL', 'J'), ('CTRL', 'SHIFT', 'ENTER'), ('ALT', 'ENTER')]:
                with self.subTest(role=focus['role'], keys=keys):
                    self.assertTrue(risk.input_reasons([key(*keys)], focus, set(), [])[0])
        self.assertEqual(risk.input_reasons([key('CTRL', 'D')], field('terminal'), set(), [])[0],
                         ['This shortcut can end the shell and close the window.'])

    def test_modified_typing(self):
        reason = 'Typing while a modifier key is held can trigger a shortcut.'
        for held, mods, text, expected in [({'LEFTCTRL'}, [], 'w', [reason]), (set(), ['SUPER'], 'q', [reason]),
                                          ({'LEFTSHIFT'}, [], 'W', [])]:
            with self.subTest(held=held, mods=mods):
                action = dict(typed(text), modifiers=mods)
                self.assertEqual(risk.input_reasons([action], field(), held, ['SUPER + Q'])[0], expected)

    def test_close_shortcut_subsets(self):
        for keys in [('CTRL', 'SHIFT', 'W'), ('CTRL', 'SHIFT', 'Q'), ('CTRL', 'F4'),
                     ('ALT', 'SHIFT', 'F4'), ('SUPER', 'ALT', 'X')]:
            with self.subTest(keys=keys):
                self.assertTrue(risk.input_reasons([key(*keys)], field(), set(), ['SUPER + X'])[0])

    def test_focus_rules(self):
        for action, focus, asks in [
            (typed('a\nb'), field(), True), (typed('secret'), field('password text'), True),
            (key('RETURN'), None, True), (key('SHIFT', 'KPENTER'), field('terminal'), True),
            (key('ENTER'), field('text', multi_line=True), True),
            (key('ENTER'), field('entry', 'Send'), True), (key('ENTER'), field('password text'), True),
            (key('ENTER'), field('push button', 'Send'), True),
            (key('SPACE'), field('push button', 'OK', dialog_text='Delete files?'), True),
            (key('SPACE'), field('push button', 'Cancel', dialog_text='Delete files?'), False),
            (key('DEL'), field('list'), True), (key('DEL'), field('text'), False),
            (key('RIGHTSHIFT', 'DEL'), field(), True), (key('SHIFT', 'ENTER'), field(), False),
            (key('ENTER', modifiers=['SHIFT']), field(), False),
        ]:
            with self.subTest(action=action, focus=focus):
                reasons, _ = risk.input_reasons([action], focus, set(), [])
                self.assertEqual(bool(reasons), asks)

    def test_shortcuts(self):
        for mod, name in [('KEY_CONTROL', 'W'), ('CTRL', 'Q'), ('ALT', 'F4'),
                          ('RIGHTCTRL', 'RETURN'), ('ALT', 'S'), ('WIN', 'X')]:
            with self.subTest(mod=mod, name=name):
                reasons, held = risk.input_reasons([key(name, modifiers=[mod])], field(), set(), ['SUPER + X'])
                self.assertTrue(reasons)
                self.assertFalse(held)

    def test_held_keys(self):
        down = key('RIGHTCTRL', kind='key_down')
        reasons, held = risk.input_reasons([down, key('W')], field(), set(), [])
        self.assertTrue(reasons)
        self.assertEqual(held, {'RIGHTCTRL'})
        self.assertTrue(risk.input_reasons([key('Q')], field(), held, [])[0])
        self.assertEqual(risk.input_reasons([key('RIGHTCTRL', kind='key_up'), key('W')],
                                            field(), held, []), ([], set()))
        self.assertEqual(held, {'RIGHTCTRL'})
        self.assertEqual(risk.input_reasons([key('CTRL')], field(), {'W'}, []), ([], {'W'}))
        self.assertEqual(risk.input_reasons([key('A', modifiers=['CTRL']), key('W')],
                                            field(), {'LEFTCTRL'}, []), ([], set()))
        reasons, _ = risk.input_reasons([key('A', modifiers=['CTRL', 'W'])], field(), set(), [])
        self.assertTrue(reasons)

    def test_focus_changes(self):
        click = dict(type='click', x=0, y=0)
        for first in ([key('TAB')], [click], [dict(type='mouse_down'), dict(type='mouse_up')],
                      [dict(type='drag', x=0, y=0, to_x=1, to_y=1)], [typed('name\t')],
                      [key('A', kind='key_down')]):
            for last in (key('ENTER'), key('DELETE'), typed('secret')):
                with self.subTest(first=first, last=last):
                    self.assertTrue(risk.input_reasons(first + [last], field(), set(), [])[0])
        for actions, asks in [([typed('name\tsecret')], True), ([typed('name\t')], False),
                              ([click], False), ([typed('query'), key('ENTER')], False),
                              ([dict(type='move', x=0, y=0), dict(type='scroll', dy=1), key('ENTER')], False)]:
            with self.subTest(actions=actions):
                self.assertEqual(bool(risk.input_reasons(actions, field(), set(), [])[0]), asks)

    def test_reason_limit_does_not_stop_key_tracking(self):
        actions = [typed('private\nmessage'), key('CTRL', 'Q'), key('ALT', 'S'),
                   key('SHIFT', 'DEL'), key('A', kind='key_down')]
        reasons, held = risk.input_reasons(actions, field('password text'), set(), [])
        self.assertEqual(len(set(reasons)), 3)
        self.assertEqual(len(reasons), 3)
        self.assertNotIn('private', ' '.join(reasons))
        self.assertEqual(held, {'A'})


# -- The gate in front of an input batch (step 7): api level ---------------------------------------

import tempfile                                             # noqa: E402
from unittest.mock import patch                             # noqa: E402

from ai_mirror import a11y, api, ask, control, host, index  # noqa: E402
from ai_mirror.control import MirrorError                   # noqa: E402
from test_invariants import Base, FakeHelper, grant         # noqa: E402
from test_risk_ask import Acc, OTHER, WINDOW, desk          # noqa: E402

CTRL_DOWN, ENTER, CTRL_W, A_DOWN, A_UP = 'K 29 1', 'P 28', 'P 29 17', 'K 30 1', 'K 30 0'


class InputGate(Base):
    """`input`: a risky batch waits for the owner before one line is sent, and a no sends nothing."""

    def setUp(self):
        super().setUp()
        self.generation = grant()['generation']
        self.helper, self.batches, self.asked, self.error = FakeHelper(), [], [], None
        self.focus, self.binds = WINDOW, []
        real = control.run_batch

        def run_batch(lines, generation, **settings):
            self.batches.append(list(lines))
            return real(lines, generation, self.helper, **settings)

        for target, name, replacement in (
                (control, 'run_batch', run_batch),
                (host, 'focused_address', lambda: self.focus),
                (host, 'layers', lambda: []),
                (host, 'windows', lambda *a, **k: [{'address': WINDOW, 'pid': 100, 'class': 'mail', 'title': 'Mail'}])):
            self.enterContext(patch.object(target, name, replacement))
        # create=True: on the parent of this step neither exists, and the cases must fail on behaviour.
        self.enterContext(patch.object(api, '_close_binds', lambda: self.binds, create=True))
        self.enterContext(patch.object(api, 'FOCUS_WAIT', 0.1, create=True))
        self.search = Acc('entry', 'Search', states=('focused',))
        self.body = Acc('entry', 'Body', states=('multi-line',))
        self.to, self.to_twin = Acc('entry', 'To'), Acc('entry', 'To')
        self.secret = Acc('password text', 'Account')
        self.fields = (self.search, self.body, self.to, self.to_twin, self.secret)
        desk(self, *self.fields)

    def focus_on(self, field):
        for other in self.fields:
            other.states.discard('focused')
        if field is not None:
            field.states.add('focused')

    def sent(self):
        return [line for line in self.helper.sent if line != 'C']

    def send(self, actions, reply=None, window=WINDOW, **settings):
        """Send one batch. reply None: it must not ask. Otherwise 'confirm', 'deny' or a function."""
        def answer(_):
            request = ask._load()
            self.asked.append({'sent': self.sent(), 'batches': len(self.batches), 'role': request['role'],
                               'rule': request['rule'], 'reason': request['reason']})
            if reply is None:
                ask.ui('deny', request['id'], via='dialog-click')
            elif callable(reply):
                reply()
                ask.ui('confirm', request['id'], via='dialog-click')
            else:
                ask.ui(reply, request['id'], via='dialog-click')

        args = {'actions': actions, 'generation': self.generation, **({'window': window} if window else {})}
        self.error = None
        with patch.object(ask, '_wait', answer):
            try:
                result = api.run('input', args, by='agent', **settings)
            except MirrorError as exc:
                self.error, result = exc, None
        if reply is None:
            self.assertEqual(self.asked, [], 'this batch must not ask')
        return result

    def code(self):
        return getattr(self.error, 'code', None)

    def test_a_line_break_never_reaches_run_batch_before_the_answer_and_never_on_a_no(self):
        self.send([{'type': 'type', 'text': 'a\nb'}], 'deny')
        self.assertEqual(self.batches, [], '`run_batch` was not called')
        self.assertEqual((self.code(), self.sent()), ('declined', []))
        self.send([{'type': 'type', 'text': 'a\nb'}], 'confirm')
        self.assertEqual([a['batches'] for a in self.asked], [0, 0])
        self.assertEqual(self.sent(), ['T a', ENTER, 'T b'])
        self.assertEqual(control.read_state()['generation'], self.generation)

    def test_handoff_invalidates_pending_risk_answer(self):
        self.enterContext(patch.object(control, 'signal_helpers'))
        control.register_server()
        self.addCleanup(control.unregister_server)
        for resume in (False, True):
            with self.subTest(resume=resume):
                self.generation = grant()['generation']

                def handoff():
                    state = control.set_owner('handoff', 'agent')
                    if resume:
                        control.resume_handoff(state['handoff']['id'])

                self.send([typed('a\nb')], handoff)
                self.assertEqual(self.code(), 'not_owner')
                self.assertEqual((self.batches, self.sent()), ([], []))
                control.set_owner('off', 'human')

    def test_a_query_and_enter_in_a_single_line_field_runs_at_once(self):
        self.send([{'type': 'type', 'text': 'query'}, key('ENTER')])
        self.assertEqual(self.sent(), ['T query', ENTER])
        self.assertFalse(ask._path().exists())

    def test_enter_asks_in_a_multi_line_field_and_with_unknown_focus(self):
        self.focus_on(self.body)
        self.send([key('ENTER')], 'deny')
        self.focus_on(None)
        self.send([key('ENTER')], 'deny')
        self.assertEqual([(a['role'], a['sent']) for a in self.asked], [('entry', []), ('unknown', [])])
        self.assertEqual(self.sent(), [])

    def test_typing_into_a_password_field_asks(self):
        self.focus_on(self.secret)
        self.send([{'type': 'type', 'text': 'hunter2'}], 'deny')
        self.assertEqual((len(self.asked), self.code(), self.sent()), (1, 'declined', []))
        self.assertNotIn('hunter2', ask.__name__ + (control.root() / 'audit.jsonl').read_text())

    def test_a_tab_inside_one_type_action_asks_before_any_line(self):
        self.send([{'type': 'type', 'text': 'name\tsecret'}], 'confirm')
        self.assertEqual([a['sent'] for a in self.asked], [[]])
        self.assertEqual(self.sent(), ['T name', 'P 15', 'T secret'])

    def test_after_a_yes_the_target_must_hold_focus_again_within_the_wait(self):
        def lose_focus():
            self.focus = OTHER

        self.send([{'type': 'type', 'text': 'a\nb'}], lose_focus)
        self.assertEqual((self.code(), self.sent()), ('wrong_target', []))

    def test_after_a_yes_a_changed_focused_element_is_stale(self):
        self.send([{'type': 'type', 'text': 'a\nb'}], lambda: self.focus_on(self.body))
        self.assertEqual((self.code(), self.sent()), ('stale_node', []))

    def test_two_fields_that_look_the_same_are_still_two_fields(self):
        self.focus_on(self.to)
        self.send([{'type': 'type', 'text': 'a\nb'}], lambda: self.focus_on(self.to_twin))
        self.assertEqual((self.code(), self.sent()), ('stale_node', []))

    def test_ctrl_held_from_one_batch_makes_the_next_enter_a_send(self):
        self.send([key('CTRL', kind='key_down')])
        self.assertEqual(control.held_keys(self.generation), {'LEFTCTRL'})
        self.send([key('ENTER')], 'confirm')
        self.assertIn('send', self.asked[0]['reason'])
        self.assertEqual(self.asked[0]['sent'], [CTRL_DOWN])
        # The question released Ctrl; after the yes it goes down again first, so the combo is the approved one.
        self.assertEqual(self.sent(), [CTRL_DOWN, CTRL_DOWN, ENTER])
        self.assertEqual(control.held_keys(self.generation), {'LEFTCTRL'})

    def test_a_no_to_that_enter_sends_nothing_and_forgets_ctrl(self):
        self.send([key('CTRL', kind='key_down')])
        self.send([key('ENTER')], 'deny')
        self.assertEqual((self.code(), self.sent()), ('declined', [CTRL_DOWN]))
        self.assertEqual(control.held_keys(self.generation), set())
        self.asked.clear()
        self.send([key('ENTER')])                           # Ctrl is up: a plain Enter in the search field
        self.assertEqual(self.sent(), [CTRL_DOWN, ENTER])

    def test_a_carried_ordinary_key_is_never_pressed_again(self):
        self.send([key('A', kind='key_down')])
        self.send([key('CTRL', 'W'), key('A', kind='key_up')], 'confirm')
        self.assertEqual(self.sent(), [A_DOWN, CTRL_W, A_UP])
        self.assertEqual(control.held_keys(self.generation), set())

    def test_a_batch_that_fails_or_is_cancelled_leaves_no_held_key(self):
        cancelled = MirrorError('cancelled', 'request cancelled')
        for failure in ('ERR bad', cancelled):
            with self.subTest(failure=failure):
                self.helper.sent.clear()
                self.helper.acks = ['OK', failure]
                self.send([key('CTRL', kind='key_down'), key('SHIFT', kind='key_down')])
                self.assertIsNotNone(self.error)
                self.assertEqual(control.held_keys(self.generation), set())
                self.send([key('ENTER')])                   # judged without Ctrl: it does not ask
                self.assertEqual(self.sent()[-1], ENTER)

    def test_a_pointer_only_batch_reads_no_focus_and_does_not_ask(self):
        self.stub_pointer_scene()
        with patch.object(a11y, 'focused', side_effect=AssertionError('focus was read'), create=True):
            self.send([{'type': 'move', 'x': 5, 'y': 5}, {'type': 'scroll', 'dy': 1}], window=None)
        self.assertIsNone(self.error)
        self.assertEqual(len(self.batches), 1)

    def test_a_close_bind_from_the_index_asks(self):
        self.binds = ['SUPER + W']
        self.send([key('SUPER', 'W')], 'deny')
        self.assertEqual((len(self.asked), self.code(), self.sent()), (1, 'declined', []))

    def test_an_unattended_server_refuses_a_risky_batch_without_a_dialog(self):
        self.send([{'type': 'type', 'text': 'a\nb'}], unattended=(Path('/policy'), 'signature'))
        self.assertEqual((self.code(), self.sent(), self.batches), ('declined', [], []))
        self.assertFalse(ask._path().exists())

    def test_the_gate_sits_after_the_grant_check(self):
        control.set_owner('off', 'human')
        self.send([{'type': 'type', 'text': 'a\nb'}])
        self.assertEqual((self.code(), self.sent()), ('not_owner', []))


class CloseBinds(Base):
    LUA = '''
o.bind("SUPER + W", "Close window", function() close_it() end)
o.bind("SUPER + SHIFT + E", "Leave", "hyprctl dispatch exit")
o.bind("SUPER + ALT + N", "nixarchy packages", "omarchy-shell shell toggle nixarchy.pkg '{}'")
o.bind("SUPER + " .. key, "Close group " .. group, function() end)
'''

    def test_binds_that_close_a_window_or_end_the_session_are_found_by_label_or_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'bindings.lua').write_text(self.LUA)
            with patch.object(index, 'HYPR_DIR', Path(tmp)):
                self.assertEqual(sorted(api._close_binds()), ['SUPER + SHIFT + E', 'SUPER + W'])
            with patch.object(index, 'HYPR_DIR', Path(tmp) / 'missing'):
                self.assertEqual(api._close_binds(), [])
