"""The owner's yes or no before a risky action (#144): the request, the wait and the answer."""
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import ai_mirror.ask as ask
from ai_mirror import audio, cli, control, mcp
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


if __name__ == '__main__':
    unittest.main()
