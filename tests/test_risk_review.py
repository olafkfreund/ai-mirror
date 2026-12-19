"""Regression tests for the diff review of the ask gate (#144, codex-diff F1 to F5)."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from ai_mirror import a11y, api, ask, control, host, wait
from ai_mirror.control import MirrorError
from test_invariants import Base, FakeHelper, grant
from test_risk_ask import Acc, OTHER, WINDOW, desk

ALT_DOWN, DELETE, ENTER = 'K 56 1', 'P 111', 'P 28'


class Replaced(FakeHelper):
    """A helper that `run_batch` has to replace before it can deliver, as after a layout change."""

    replace = False

    def start(self, box=None):
        if self.replace:
            self.replace = False
            self.stop()     # the real path: stop the old process (it releases its keys), start a new one


class Review(Base):
    def setUp(self):
        super().setUp()
        self.generation = grant()['generation']
        self.helper, self.asked, self.error, self.focus = Replaced(), [], None, WINDOW
        real = control.run_batch
        for target, name, replacement in (
                (control, 'run_batch', lambda lines, generation, **s: real(lines, generation, self.helper, **s)),
                (host, 'focused_address', lambda: self.focus),
                (host, 'layers', lambda: []),
                (host, 'windows', lambda *a, **k: [{'address': WINDOW, 'pid': 100, 'class': 'mail', 'title': 'Mail'}]),
                (api, '_close_binds', lambda: []),
                (api, 'FOCUS_WAIT', 0.1)):
            self.enterContext(patch.object(target, name, replacement))
        self.row = Acc('list item', 'Row', states=('focused',))
        self.to, self.twin = Acc('entry', 'To'), Acc('entry', 'To')
        self.send_button = Acc('push button', 'Send', actions=['click'])
        self.fields = (self.row, self.to, self.twin)
        self.atspi = desk(self, *self.fields, self.send_button)

    def focus_on(self, field):
        for other in self.fields:
            other.states.discard('focused')
        if field is not None:
            field.states.add('focused')

    def sent(self):
        return [line for line in self.helper.sent if line != 'C']

    def run_op(self, op, args, reply, **settings):
        """reply None: it must not ask. Otherwise 'confirm', 'deny', or a function run before a yes."""
        def answer(_):
            request = ask._load()
            self.asked.append({'sent': self.sent(), 'writes': list(self.writes), 'reason': request['reason']})
            if callable(reply):
                reply()
            ask.ui('deny' if reply in (None, 'deny') else 'confirm', request['id'], via='dialog-click')

        self.error = None
        with patch.object(ask, '_wait', answer):
            try:
                return api.run(op, {**args, 'generation': self.generation}, by='agent', **settings)
            except MirrorError as exc:
                self.error = exc

    def send(self, actions, reply=None, **extra):
        return self.run_op('input', {'actions': actions, 'window': WINDOW, **extra}, reply)

    def code(self):
        return getattr(self.error, 'code', None)

    # F1: a held key is only as real as the helper process that holds it.

    def test_f1_a_helper_replaced_before_delivery_forgets_the_held_modifier(self):
        self.send([{'type': 'key_down', 'keys': ['ALT']}])
        self.assertEqual(control.held_keys(self.generation), {'LEFTALT'})
        self.helper.replace = True          # the next batch's delivery starts a new helper: Alt is up again
        self.send([{'type': 'key', 'keys': ['DELETE']}], 'deny')
        # Judged as Alt+Delete it would not ask, and the new helper would then deliver a plain Delete.
        self.assertEqual(len(self.asked), 1, 'the batch is judged by what the delivering helper holds')
        self.assertIn('delete', self.asked[0]['reason'])
        self.assertEqual((self.code(), self.sent()), ('declined', [ALT_DOWN]))

    def test_f1_a_replaced_helper_delivers_the_approved_plain_key_after_a_yes(self):
        self.send([{'type': 'key_down', 'keys': ['ALT']}])
        self.helper.replace = True
        self.send([{'type': 'key', 'keys': ['DELETE']}], 'confirm')
        self.assertEqual((self.code(), self.sent()), (None, [ALT_DOWN, DELETE]))
        self.assertEqual(control.held_keys(self.generation), set())

    def test_f1_a_helper_that_died_holds_nothing(self):
        process = SimpleNamespace(stdin=SimpleNamespace(closed=False), code=None)
        process.poll = lambda: process.code
        self.addCleanup(setattr, control.HELPER, 'proc', None)
        control.HELPER.proc = process
        control.commit_held(self.generation, {'LEFTALT'})
        self.assertEqual(control.held_keys(self.generation), {'LEFTALT'})
        process.code = 1                    # it died: the compositor released its keys
        self.assertEqual(control.held_keys(self.generation), set())
        control.HELPER.proc = None          # and a later one never inherits them
        self.assertEqual(control.held_keys(self.generation), set())
        self.send([{'type': 'key', 'keys': ['DELETE']}], 'deny')
        self.assertEqual((len(self.asked), self.code(), self.sent()), (1, 'declined', []))

    # F2: a yes covers the element that was shown, so an element nobody could read is not covered.

    # The owner's choice (#144): an app that never shows its focus, such as many terminals, is held to
    # the window check alone.
    def test_f2_an_unknown_focus_before_and_after_a_yes_is_held_to_the_window(self):
        self.focus_on(None)
        self.send([{'type': 'key', 'keys': ['ENTER']}], 'confirm')
        self.assertEqual((len(self.asked), self.code(), self.sent()), (1, None, ['P 28']))

    def test_f2_an_unknown_focus_and_another_window_in_front_delivers_nothing(self):
        self.focus_on(None)
        self.send([{'type': 'key', 'keys': ['ENTER']}], lambda: setattr(self, 'focus', '0xother'))
        self.assertEqual((len(self.asked), self.code(), self.sent()), (1, 'wrong_target', []))

    def test_f2_a_focus_that_became_unreadable_delivers_nothing(self):
        self.focus_on(self.to)
        self.send([{'type': 'type', 'text': 'a\nb'}], lambda: self.focus_on(None))
        self.assertEqual((self.code(), self.sent()), ('wrong_target', []))

    # F3: the same place in the tree is not the same element.

    def test_f3_a_replacement_at_the_same_path_is_stale(self):
        self.focus_on(self.to)
        frame = self.to.parent

        def swap():
            new = Acc('entry', 'Bcc', states=('focused',), log=self.writes)
            new.parent = frame
            frame.children[frame.children.index(self.to)] = new

        self.send([{'type': 'type', 'text': 'a\nb'}], swap)
        self.assertEqual((self.code(), self.sent()), ('stale_node', []))

    def test_f3_the_same_element_still_passes(self):
        self.focus_on(self.to)
        self.send([{'type': 'type', 'text': 'a\nb'}], 'confirm')
        self.assertEqual((self.code(), self.sent()), (None, ['T a', ENTER, 'T b']))

    # F4: nothing that can move the focus runs between the last element check and the send.

    def test_f4_the_confirm_baseline_is_read_before_the_final_element_check(self):
        self.focus_on(self.to)
        order = []

        def before(_budget):
            order.append('probe')
            self.focus_on(self.twin)        # a slow probe: the focus moves inside the same window meanwhile
            return None

        spec = ('focus_changed', 1.0, before, lambda b0, **_: {'result': 'not_confirmed'})
        with patch.object(wait, 'confirmation', return_value=spec):
            self.send([{'type': 'type', 'text': 'a\nb'}], 'confirm', confirm={'focus_changed': True})
        self.assertEqual(order, ['probe'])
        self.assertEqual((self.code(), self.sent()), ('stale_node', []))

    def test_f4_a_batch_that_does_not_ask_still_gets_its_baseline_and_result(self):
        self.focus_on(self.to)
        spec = ('focus_changed', 1.0, lambda _budget: 'b0', lambda b0, **_: {'result': 'confirmed', 'b0': b0})
        with patch.object(wait, 'confirmation', return_value=spec):
            out = self.send([{'type': 'type', 'text': 'plain'}], confirm={'focus_changed': True})
        self.assertEqual((self.sent(), out['confirm']), (['T plain'], {'result': 'confirmed', 'b0': 'b0'}))

    # F5: a request cancelled after the yes writes nothing.

    def test_f5_a_cancel_during_the_second_resolve_stops_the_write(self):
        cancel = SimpleNamespace(set=False)

        def check():
            if cancel.set:
                raise MirrorError('cancelled', 'Request cancelled')

        cancel.check = check
        real, calls = a11y.resolve, []

        def resolve(node_id):
            calls.append(node_id)
            if len(calls) == 2:
                cancel.set = True
            return real(node_id)

        with patch.object(a11y, 'resolve', resolve):
            self.run_op('a11y_act', {'node': '0.0.3', 'action': 'click', 'timeout': 0.05}, 'confirm', cancel=cancel)
        self.assertGreaterEqual(len(calls), 2)
        self.assertEqual((len(self.asked), self.code(), self.writes), (1, 'cancelled', []))


if __name__ == '__main__':
    unittest.main()
