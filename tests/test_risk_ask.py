"""The owner's yes or no before a risky action (#144): the request, the wait and the answer."""
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import ai_mirror.ask as ask
from ai_mirror import a11y, api, audio, cli, control, mcp
from test_invariants import Base, grant

WHAT = {'rule': 'name', 'role': 'push button', 'name': 'Send', 'reason': 'its name says it sends'}


class Ask(Base):
    def setUp(self):
        super().setUp()
        self.generation = grant()['generation']

    def reply(self, mode, **answerer):
        """A stand-in for the 50 ms wait: the dialog answers during it."""
        return lambda _: ask.ui(mode, ask._load()['id'], **{'via': 'dialog-click', **answerer})

    def declined(self, what=WHAT):
        with self.assertRaises(control.MirrorError) as caught:
            ask.action(what, self.generation)
        return caught.exception

    def test_yes_returns_and_the_request_held_what_the_dialog_shows(self):
        seen = {}

        def confirm(_):
            seen.update(ask._load())
            ask.ui('confirm', seen['id'], via='dialog-click')

        with patch.object(ask, '_wait', confirm):
            self.assertIsNone(ask.action(WHAT, self.generation))
        self.assertEqual((seen['role'], seen['name'], seen['reason'], seen['phase']),
                         ('push button', 'Send', 'its name says it sends', 'pending'))
        self.assertEqual(seen['generation'], self.generation)
        self.assertAlmostEqual(seen['deadline'] - control.monotonic(), ask.TIMEOUT, delta=2)
        self.assertEqual(ask._load(), {})

    def test_the_name_is_stored_as_typed_and_cut_to_80_characters(self):
        seen = {}

        def deny(_):
            seen.update(ask._load())
            ask.ui('deny', seen['id'], via='dialog-click')

        for name, stored in (('<b>Send</b>', '<b>Send</b>'), ('x' * 200, 'x' * 80)):
            with self.subTest(name=name[:12]), patch.object(ask, '_wait', deny):
                self.declined({**WHAT, 'name': name})
                self.assertEqual(seen['name'], stored)

    def test_no_raises_declined_and_keeps_the_grant(self):
        before = control.read_state()
        with patch.object(ask, '_wait', self.reply('deny')):
            self.assertEqual(self.declined().code, 'declined')
        after = control.read_state()
        self.assertEqual((after['owner'], after['generation']), (before['owner'], before['generation']))
        self.assertEqual(ask._load(), {})
        control.require_agent(self.generation)

    def test_no_answer_in_time_is_a_no(self):
        def lapse(_):
            later = patch.object(control, 'monotonic', return_value=control.monotonic() + ask.TIMEOUT + 1)
            later.start()
            self.addCleanup(later.stop)

        with patch.object(ask, '_wait', lapse):
            self.assertEqual(self.declined().code, 'declined')
        self.assertFalse(ask._path().exists())
        self.assertEqual(control.read_state()['owner'], 'agent')

    def test_revoke_during_the_wait_is_not_owner_and_removes_the_request(self):
        with patch.object(ask, '_wait', lambda _: control.set_owner('off', 'human')):
            self.assertEqual(self.declined().code, 'not_owner')
        self.assertFalse(ask._path().exists())

    def test_a_second_ask_is_busy_while_one_is_pending(self):
        inner = {}

        def second(_):
            before = ask._path().read_text()
            inner['error'] = self.declined()
            inner['unchanged'] = ask._path().read_text() == before
            ask.ui('confirm', ask._load()['id'], via='dialog-click')

        with patch.object(ask, '_wait', second):
            ask.action(WHAT, self.generation)
        self.assertEqual(inner['error'].code, 'busy')
        self.assertTrue(inner['unchanged'])

    def test_an_ask_is_busy_while_playback_is_pending(self):
        state = control.read_state()
        control.atomic_write_json(audio._path(), {
            'id': 'playback', 'generation': self.generation, 'instance': state['instance'],
            'holder': state['held_by'], 'seconds': 1, 'phase': 'pending',
            'deadline': control.monotonic() + audio.CONSENT_TIMEOUT})
        self.assertEqual(self.declined().code, 'busy')
        self.assertFalse(ask._path().exists())
        self.assertEqual(audio._load()['id'], 'playback')

    def test_a_request_past_its_deadline_is_removed_and_does_not_block(self):
        for stale in ({'id': 'old', 'phase': 'pending', 'deadline': control.monotonic() - 1},
                      {'id': 'old', 'phase': 'approved', 'deadline': control.monotonic() - 1},
                      {'id': 'old', 'phase': 'pending'}):
            with self.subTest(stale=stale):
                control.atomic_write_json(ask._path(), stale)
                with patch.object(ask, '_wait', self.reply('confirm')):
                    ask.action(WHAT, self.generation)
                self.assertFalse(ask._path().exists())
        ask._path().write_text('not json')
        with patch.object(ask, '_wait', self.reply('confirm')):
            ask.action(WHAT, self.generation)

    def test_cancellation_removes_the_request(self):
        cancel = Mock()
        cancel.wait.side_effect = lambda _: setattr(cancel.check, 'side_effect',
                                                    control.MirrorError('cancelled', 'request cancelled'))
        with self.assertRaisesRegex(control.MirrorError, 'request cancelled'):
            ask.action(WHAT, self.generation, cancel)
        self.assertFalse(ask._path().exists())

    def test_a_stale_generation_asks_nothing(self):
        with self.assertRaises(control.MirrorError) as caught:
            ask.action(WHAT, self.generation + 1)
        self.assertEqual(caught.exception.code, 'stale_generation')
        self.assertFalse(ask._path().exists())

    def test_an_answer_is_kept_for_its_own_waiter(self):
        """The lost-answer case: a yes must not be taken, or wiped, by the next ask."""
        inner = {}

        def answered_then_paused(_):
            ask.ui('confirm', ask._load()['id'], via='dialog-click')
            before = ask._path().read_text()
            inner['error'] = self.declined()            # a second ask while the first has not read its yes
            inner['unchanged'] = ask._path().read_text() == before

        with patch.object(ask, '_wait', answered_then_paused):
            self.assertIsNone(ask.action(WHAT, self.generation))
        self.assertEqual(inner['error'].code, 'busy')
        self.assertTrue(inner['unchanged'])
        self.assertFalse(ask._path().exists())
        with patch.object(ask, '_wait', self.reply('deny')):    # after that: its own question, its own answer
            self.assertEqual(self.declined().code, 'declined')

    def test_the_answer_sets_the_phase_and_never_deletes(self):
        phases = {}

        def confirm(_):
            request_id = ask._load()['id']
            with self.assertRaises(control.MirrorError) as wrong:
                ask.ui('confirm', 'someone-else', via='dialog-click')
            phases['wrong'] = wrong.exception.code
            ask.ui('confirm', request_id, via='dialog-click')
            phases['after'] = ask._load().get('phase')
            with self.assertRaises(control.MirrorError) as twice:
                ask.ui('deny', request_id, via='dialog-click')
            phases['twice'] = twice.exception.code
            phases['kept'] = ask._load().get('phase')

        with patch.object(ask, '_wait', confirm):
            ask.action(WHAT, self.generation)
        self.assertEqual(phases, {'wrong': 'not_owner', 'after': 'approved', 'twice': 'bad_request',
                                  'kept': 'approved'})

    def test_a_late_answer_is_refused(self):
        def late(_):
            request_id = ask._load()['id']
            later = patch.object(control, 'monotonic', return_value=control.monotonic() + ask.TIMEOUT + 1)
            later.start()
            self.addCleanup(later.stop)
            with self.assertRaisesRegex(control.MirrorError, 'expired'):
                ask.ui('confirm', request_id, via='dialog-click')

        with patch.object(ask, '_wait', late):
            self.assertEqual(self.declined().code, 'declined')

    def test_the_answer_must_say_how_it_was_given(self):
        def bad(_):
            request_id = ask._load()['id']
            for answerer in ({}, {'via': 'cli'}, {'via': 'dialog-click', 'key': 65},
                             {'via': 'dialog-key', 'key': -1}, {'via': 'dialog-key', 'key': True}):
                with self.assertRaises(ValueError):
                    ask.ui('confirm', request_id, **answerer)
            with self.assertRaises(ValueError):
                ask.ui('visible', request_id, via='dialog-click')
            ask.ui('deny', request_id, via='dialog-click')

        with patch.object(ask, '_wait', bad):
            self.assertEqual(self.declined().code, 'declined')

    def test_what_is_asked_must_be_complete(self):
        for what in ({}, {**WHAT, 'role': 7}, {k: v for k, v in WHAT.items() if k != 'reason'}):
            with self.subTest(what=what), self.assertRaises(ValueError):
                ask.action(what, self.generation)
        with self.assertRaises(ValueError):
            ask.action(WHAT, None)
        self.assertFalse(ask._path().exists())

    def test_the_dialog_reaches_the_answer_through_the_private_cli(self):
        codes = []

        def from_cli(_):
            request_id = ask._load()['id']
            with patch('builtins.print'):
                codes.append(cli.main(['_ask-ui', 'confirm', 'someone-else', '--via', 'dialog-click']))
                codes.append(cli.main(['_ask-ui', 'confirm', request_id, '--via', 'dialog-key',
                                       '--key', '65', '--mods', '0']))

        with patch.object(ask, '_wait', from_cli):
            ask.action(WHAT, self.generation)
        self.assertEqual(codes, [1, 0])
        last = control.read_audit(0)['entries'][-1]
        self.assertEqual((last['event'], last['via'], last['key'], last['mods']),
                         ('ask-confirmed', 'dialog-key', 65, 0))

    def test_the_answer_is_not_an_mcp_tool(self):
        result = mcp.call_tool('_ask-ui', {'action': 'confirm', 'id': 'fixture'})
        self.assertTrue(result['isError'])
        self.assertIn('Unknown tool', json.loads(result['content'][0]['text'])['message'])


# -- The gate in front of a11y_act (step 7) -----------------------------------------------------

WINDOW = '0x5d811eac1ea0'
OTHER = '0x5d811e970e00'


class Acc:
    """A fake accessible object: enough of AT-SPI for resolve, the walk, the risk facts and the writes."""

    def __init__(self, role, name='', *, description='', states=(), actions=(), editable=False,
                 children=(), pid=100, log=None):
        self.role, self.name, self.description, self.pid = role, name, description, pid
        self.states = {'showing', 'enabled', *states}
        self.children, self.parent = list(children), None
        for child in self.children:
            child.parent = self
        self.actions, self.editable, self.log = list(actions), editable, log

    def wire(self, log):
        self.log = log
        for child in self.children:
            child.wire(log)
        return self

    def get_role_name(self):
        return self.role

    def get_name(self):
        return self.name

    def get_description(self):
        return self.description

    def get_process_id(self):
        return self.pid

    def get_parent(self):
        return self.parent

    def get_state_set(self):
        return SimpleNamespace(contains=lambda state: state in self.states)

    def get_child_count(self):
        return len(self.children)

    def get_child_at_index(self, index):
        return self.children[index] if 0 <= index < len(self.children) else None

    def get_action_iface(self):
        return self if self.actions else None

    def get_n_actions(self):
        return len(self.actions)

    def get_action_name(self, index):
        return self.actions[index]

    def do_action(self, index):
        self.log.append((self.name, self.actions[index]))
        return True

    def get_editable_text_iface(self):
        return self if self.editable else None

    def set_text_contents(self, text):
        self.log.append((self.name, 'set_text'))
        return True

    def get_component_iface(self):
        return self

    def get_extents(self, _coord):
        return None

    def grab_focus(self):
        self.log.append((self.name, 'focus'))
        self.states.add('focused')
        return True

    def get_text_iface(self):
        return None

    def get_value_iface(self):
        return None


class FakeAtspi:
    def set_timeout(self, timeout, startup_timeout):
        self.timeout = (timeout, startup_timeout)

    StateType = SimpleNamespace(**{name.upper().replace('-', '_'): name for name in
                                   ('showing', 'active', 'enabled', 'focused', 'focusable', 'editable', 'checked',
                                    'selected', 'expanded', 'collapsed', 'pressed', 'sensitive', 'multi-line')})
    CoordType = SimpleNamespace(SCREEN=0, WINDOW=1)

    def __init__(self, *apps):
        self.desktop = Acc('desktop frame', children=apps)

    def get_desktop(self, _index):
        return self.desktop


def desk(test, *content, pid=100):
    """One application with one active frame holding `content`; ids are 0.0.<n>."""
    test.writes = []
    app = Acc('application', 'Mail', pid=pid, children=[Acc('frame', 'Mail', states=('active',), children=content)])
    app.wire(test.writes)
    atspi = FakeAtspi(app)
    test.enterContext(patch.object(a11y, '_atspi', lambda: atspi))
    test.enterContext(patch.object(a11y, '_write', lambda seam, call: call()))
    return atspi


class Gate(Base):
    """a11y_act: a risky press waits for the owner, and a no sends nothing."""

    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(a11y.host, 'windows', return_value=[]))
        self.generation = grant()['generation']
        dialog = Acc('dialog', 'Delete 12 files?', children=[
            Acc('label', 'This cannot be undone.'),
            Acc('push button', 'OK', actions=['click']),
            Acc('push button', 'Cancel', actions=['click']),
            Acc('push button', 'Cancel subscription', actions=['click'])])
        desk(self,
             Acc('push button', 'Send', actions=['click']),                    # 0.0.0
             Acc('push button', 'Refresh', actions=['click']),                 # 0.0.1
             dialog,                                                           # 0.0.2, buttons 0.0.2.1 to .3
             Acc('password text', 'Account', editable=True),                   # 0.0.3
             Acc('entry', 'Subject', editable=True),                           # 0.0.4
             Acc('push button', '<b>Send</b>', actions=['click']))             # 0.0.5
        self.asked = []

    def act(self, node, action='click', reply='confirm', **settings):
        """Run one a11y_act. `reply` answers the question, and records what was written by then."""
        def answer(_):
            request = ask._load()
            self.asked.append({'writes': list(self.writes), 'role': request['role'], 'name': request['name'],
                               'rule': request['rule']})
            if callable(reply):
                reply()
            else:
                ask.ui(reply, request['id'], via='dialog-click')

        args = {'node': node, 'action': action, 'generation': self.generation, 'timeout': 0.05}
        if action == 'set_text':
            args['text'] = 'x'
        with patch.object(ask, '_wait', answer):
            return api.run('a11y_act', args, by='agent', **settings)

    def refused(self, node, action='click', reply='deny', **settings):
        try:
            self.act(node, action, reply, **settings)
        except control.MirrorError as exc:
            return exc
        return None

    def test_o1_a_risky_name_waits_for_the_yes_and_the_dialog_gets_role_and_name(self):
        self.act('0.0.0')
        self.assertEqual([a['writes'] for a in self.asked], [[]], 'no write before the answer')
        self.assertEqual((self.asked[0]['role'], self.asked[0]['name'], self.asked[0]['rule']),
                         ('push button', 'Send', 'name'))
        self.assertEqual(self.writes, [('Send', 'click')])
        self.assertFalse(ask._path().exists())

    def test_o1_a_markup_like_name_reaches_the_dialog_as_typed(self):
        self.act('0.0.5')
        self.assertEqual([a['name'] for a in self.asked], ['<b>Send</b>'])

    def test_o2_no_and_no_answer_do_nothing_and_keep_the_grant(self):
        def lapse():
            later = patch.object(control, 'monotonic', return_value=control.monotonic() + ask.TIMEOUT + 1)
            later.start()
            self.addCleanup(later.stop)

        for reply in ('deny', lapse):
            with self.subTest(reply=reply):
                error = self.refused('0.0.0', reply=reply)
                self.assertEqual(getattr(error, 'code', None), 'declined')
                self.assertEqual(self.writes, [])
                self.assertEqual(control.read_state()['owner'], 'agent')
                self.assertEqual(control.read_state()['generation'], self.generation)

    def test_o3_a_button_in_a_risky_dialog_asks_unless_it_backs_out(self):
        self.act('0.0.2.1')                                         # OK under "Delete 12 files?"
        self.assertEqual([(a['name'], a['rule'], a['writes']) for a in self.asked], [('OK', 'dialog', [])])
        self.act('0.0.2.2', reply=lambda: self.fail('Cancel must not ask'))
        self.assertEqual(self.writes, [('OK', 'click'), ('Cancel', 'click')])
        self.act('0.0.2.3')                                         # "Cancel subscription" is itself risky
        self.assertEqual(self.asked[-1]['name'], 'Cancel subscription')
        self.assertEqual(len(self.asked), 2)

    def test_a_plain_button_is_pressed_at_once(self):
        self.act('0.0.1', reply=lambda: self.fail('Refresh must not ask'))
        self.assertEqual(self.writes, [('Refresh', 'click')])
        self.assertFalse(ask._path().exists())

    def test_focus_never_asks_whatever_the_name(self):
        self.act('0.0.0', 'focus', reply=lambda: self.fail('focus must not ask'))
        self.assertEqual(self.writes, [('Send', 'focus')])
        self.assertFalse(ask._path().exists())

    def test_set_text_on_a_password_field_asks_whatever_the_name(self):
        self.act('0.0.3', 'set_text')
        self.assertEqual([(a['rule'], a['role'], a['writes']) for a in self.asked], [('password', 'password text', [])])
        self.assertEqual(self.writes, [('Account', 'set_text')])
        self.refused('0.0.3', 'set_text', reply='deny')
        self.assertEqual(self.writes, [('Account', 'set_text')])
        # (the fake entry has no text to read back, so this write ends in not_confirmed, after the write)
        self.refused('0.0.4', 'set_text', reply=lambda: self.fail('a plain entry must not ask'))
        self.assertEqual(self.writes[-1], ('Subject', 'set_text'))

    def test_a_node_that_changed_during_the_question_is_stale_and_nothing_is_written(self):
        def renamed():
            a11y.resolve('0.0.0')[0].name = 'Send to all'
            ask.ui('confirm', ask._load()['id'], via='dialog-click')

        error = self.refused('0.0.0', reply=renamed)
        self.assertEqual(getattr(error, 'code', None), 'stale_node')
        self.assertEqual(self.writes, [])

    def test_an_unattended_server_refuses_at_once_and_shows_no_dialog(self):
        error = self.refused('0.0.0', reply=lambda: self.fail('no dialog on an unattended server'),
                             unattended=(Path('/policy'), 'signature'))
        self.assertEqual(getattr(error, 'code', None), 'declined')
        self.assertEqual(self.writes, [])
        self.assertFalse(ask._path().exists())
        last = control.read_audit(0)['entries'][-1]
        self.assertEqual((last['event'], last['via'], last['rule']), ('ask-denied', 'unattended', 'name'))

    def test_the_unattended_server_tells_the_gate_for_both_writing_tools(self):
        seen = {}

        def run(name, args, by='human', **settings):
            seen[name] = settings.get('unattended')
            return {}

        with patch.object(api, 'run', run):
            for server in (('/policy', 'signature'), None):
                mcp.call_tool('a11y_act', {'node': '0.0.0', 'action': 'click', 'generation': self.generation},
                              unattended=server)
                mcp.call_tool('input', {'actions': [{'type': 'key', 'keys': ['ENTER']}], 'window': WINDOW,
                                        'generation': self.generation}, unattended=server)
                self.assertEqual(seen, {'a11y_act': server, 'input': server})

    def test_a_paused_observer_is_still_asked_and_learns_no_name(self):
        error = self.refused('0.0.0', can_observe=lambda: False)
        self.assertEqual([a['name'] for a in self.asked], ['Send'])
        self.assertEqual(getattr(error, 'code', None), 'declined')
        self.assertNotIn('Send', str(error))
        self.assertEqual(self.writes, [])


if __name__ == '__main__':
    unittest.main()
