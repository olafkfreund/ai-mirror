"""#24: a keystroke must not land in a window nobody chose."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from threading import Thread
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from ai_mirror import api, control, host, input as input_mod
from ai_mirror.control import MirrorError

from test_invariants import Base, FakeHelper, LAYOUT, grant

WINDOW = '0x5d811eac1ea0'
OTHER = '0x5d811e970e00'


def typed(helper):
    """Input lines the helper actually sent. 'C' is cancel's own line, not input."""
    return [line for line in helper.sent if line != 'C']


class PointerLayoutIPC(Base):
    def setUp(self):
        read_layout = host.pointer_layout
        super().setUp()
        self.enterContext(patch.object(host, 'pointer_layout', read_layout))

    def test_direct_query_requests_only_monitor_geometry(self):
        address = Path(os.environ['XDG_RUNTIME_DIR']) / 'hypr' / os.environ[host.SIG] / '.socket.sock'
        address.parent.mkdir(parents=True)
        request = []
        reply = [{'name': 'AUX', 'id': 2, 'x': -800, 'y': 120, 'width': 750,
                  'height': 1000, 'scale': 1.25, 'transform': 1}]
        with socket.socket(socket.AF_UNIX) as server:
            server.bind(str(address))
            server.listen()
            server.settimeout(2)

            def respond():
                connection, _ = server.accept()
                with connection:
                    request.append(connection.recv(32))
                    connection.sendall(json.dumps(reply).encode())

            thread = Thread(target=respond)
            thread.start()
            try:
                signature, monitors = host.pointer_layout()
            finally:
                thread.join(timeout=2)
        self.assertEqual(request, [b'j/monitors'])
        self.assertEqual(signature, 'test_sig')
        self.assertEqual(monitors, [{'name': 'AUX', 'id': 2, 'x': -800, 'y': 120,
                                     'w': 800, 'h': 600, 'scale': 1.25, 'transform': 1}])

    def test_missing_socket_uses_existing_monitor_resolver(self):
        def resolved():
            os.environ[host.SIG] = 'new_sig'
            return [dict(monitor, id=index, scale=1, transform=0)
                    for index, monitor in enumerate(LAYOUT)]

        with patch.object(host, 'monitors', side_effect=resolved):
            signature, _ = host.pointer_layout()
        self.assertEqual(signature, 'new_sig')


class FocusedAddress(Base):
    """host.focused_address: a failure is not None, because they mean different things."""

    def test_returns_the_address(self):
        with patch.object(host, 'ctl', return_value=json.dumps({'address': WINDOW})):
            self.assertEqual(host.focused_address(), WINDOW)

    def test_empty_workspace_is_none(self):
        with patch.object(host, 'ctl', return_value='{}'):
            self.assertIsNone(host.focused_address())

    def test_a_failed_query_raises_rather_than_returning_none(self):
        # The distinction the whole guard rests on: "nothing is focused" and
        # "we could not find out" must not collapse into one value.
        with patch.object(host, 'ctl', side_effect=RuntimeError('Hyprland: no')):
            with self.assertRaises(RuntimeError):
                host.focused_address()


class NeedsWindow(Base):
    """Keyboard-ness is a property of the actions, never of the encoded lines."""

    def test_typing_needs_a_window(self):
        self.assertTrue(input_mod.needs_window([{'type': 'type', 'text': 'hi'}]))
        self.assertTrue(input_mod.needs_window([{'type': 'key', 'keys': ['CTRL', 'L']}]))

    def test_a_modified_click_does_not(self):
        # ctrl+click encodes to K/M/B/K -- it LOOKS like keyboard on the wire.
        action = [{'type': 'click', 'x': 1, 'y': 1, 'modifiers': ['CTRL']}]
        self.assertIn('K 29 1', input_mod.encode(action))
        self.assertFalse(input_mod.needs_window(action))


class FocusIsVerified(Base):
    def setUp(self):
        super().setUp()
        self.granted = grant()

    def test_matching_focus_sends_the_keystrokes(self):
        helper = FakeHelper()
        with patch.object(host, 'focused_address', return_value=WINDOW):
            result = control.run_batch(['T hi'], self.granted['generation'], helper, window=WINDOW)
        self.assertEqual(helper.sent, ['T hi'])
        self.assertIn('NOT verified', result['note'])

    def test_a_mismatch_sends_nothing_at_all(self):
        # Asserted on the helper, not the message: a guard that refused AFTER
        # typing would pass a message-level assertion with the keystroke landed.
        helper = FakeHelper()
        with patch.object(host, 'focused_address', return_value=OTHER), patch.object(host, 'windows', return_value=[]):
            with self.assertRaises(MirrorError) as caught:
                control.run_batch(['T secret'], self.granted['generation'], helper, window=WINDOW)
        self.assertEqual(typed(helper), [])
        self.assertEqual(caught.exception.details['focused'], {'withheld': True})

    def test_an_empty_workspace_refuses(self):
        helper = FakeHelper()
        with patch.object(host, 'focused_address', return_value=None):
            with self.assertRaises(MirrorError):
                control.run_batch(['T hi'], self.granted['generation'], helper, window=WINDOW)
        self.assertEqual(typed(helper), [])

    def test_an_unreadable_focus_refuses_rather_than_passing(self):
        helper = FakeHelper()
        with patch.object(host, 'focused_address', side_effect=RuntimeError('boom')):
            with self.assertRaises(MirrorError) as caught:
                control.run_batch(['T hi'], self.granted['generation'], helper, window=WINDOW)
        self.assertEqual(typed(helper), [])
        self.assertEqual(caught.exception.code, 'unavailable')

    def test_focus_moving_mid_batch_stops_the_rest(self):
        helper = FakeHelper()
        seen = []

        def focus():
            seen.append(1)
            return WINDOW if len(seen) <= 2 else OTHER

        with patch.object(host, 'focused_address', side_effect=focus):
            with self.assertRaises(MirrorError):
                control.run_batch(['T a', 'T b', 'T c'], self.granted['generation'],
                                  helper, window=WINDOW)
        self.assertEqual(typed(helper), ['T a', 'T b'])

    def test_pointer_batches_are_untouched(self):
        self.stub_pointer_scene()
        helper = FakeHelper()
        with patch.object(host, 'focused_address', side_effect=AssertionError('must not be called')):
            control.run_batch(['M 1 1'], self.granted['generation'], helper)
        self.assertEqual(helper.sent, ['M 1 1'])

    def test_gap_and_exclusive_edges_refuse_before_motion(self):
        for line in ('M 1 2000', 'M 5120 400', 'M 2000 2520'):
            with self.subTest(line=line):
                helper = FakeHelper()
                with self.assertRaises(MirrorError) as caught:
                    control.run_batch([line, 'B 272 1'], self.granted['generation'], helper)
                self.assertEqual(caught.exception.code, 'invalid')
                self.assertEqual(helper.sent, ['C'])

    def test_layout_change_during_drag_cancels_releases_and_reports_progress(self):
        self.stub_pointer_scene()
        helper = FakeHelper()
        first = ('test_sig', LAYOUT)
        changed = ('test_sig', [{**LAYOUT[0], 'x': -1}])
        with patch.object(host, 'pointer_layout', side_effect=[first, first, first, first, changed]):
            with self.assertRaises(MirrorError) as caught:
                control.run_batch(['M 1 1', 'B 272 1', 'M 2 2', 'B 272 0'],
                                  self.granted['generation'], helper, owners=[0] * 4)
        self.assertEqual(caught.exception.code, 'stale_frame')
        self.assertEqual(caught.exception.details['delivered'], 2)
        self.assertEqual(helper.sent, ['M 1 1', 'B 272 1', 'C'])

    def test_pointer_frame_refuses_replaced_window_and_new_overlay(self):
        original = {'window': WINDOW, 'stable_id': 'a1', 'region': [0, 0, 100, 100],
                    'output': 'DP-2', 'view_only': False}
        frame = {'_layout': ('test_sig', LAYOUT), '_target': original}
        cases = [
            ({**original, 'stable_id': 'a2'}, []),
            ({**original, 'region': [0, 1, 100, 100]}, []),
            (original, [{'level': 3, 'namespace': 'popup', 'rect': [0, 0, 50, 50]}]),
        ]
        for current, layers in cases:
            with self.subTest(current=current, layers=layers), \
                    patch.object(control, '_window_capture', return_value=current), \
                    patch.object(host, 'layers', return_value=layers):
                helper = FakeHelper()
                with self.assertRaises(MirrorError) as caught:
                    control.run_batch(['M 10 10', 'B 272 1'], self.granted['generation'], helper, frame=frame)
                self.assertEqual(caught.exception.code, 'wrong_target')
                self.assertEqual(helper.sent, ['C'])


class ApiRequiresWindowForTyping(Base):
    def setUp(self):
        super().setUp()
        self.granted = grant()

    def test_typing_without_a_window_is_refused_with_the_remedy(self):
        with self.assertRaises(MirrorError) as caught:
            api.run('input', {'actions': [{'type': 'type', 'text': 'hi'}],
                              'generation': self.granted['generation']}, by='agent')
        message = str(caught.exception)
        self.assertIn('window', message)
        self.assertIn('call windows', message)

    def test_a_pointer_action_still_needs_no_window(self):
        # run_batch binds helper=HELPER as a default at def time, so patching
        # control.HELPER would not reach it. Record the call instead.
        seen = {}

        def record(lines, generation, helper=None, window=None, owners=None, *, cancel=None, held=None):
            seen.update(lines=lines, window=window)
            return {'ok': True}

        with patch.object(control, 'run_batch', record):
            api.run('input', {'actions': [{'type': 'move', 'x': 5, 'y': 5}],
                              'generation': self.granted['generation']}, by='agent')
        self.assertEqual(seen['lines'], ['M 5 5'])
        self.assertIsNone(seen['window'])


class SchemaAcceptsWindow(Base):
    def test_validate_accepts_window(self):
        from ai_mirror import mcp
        mcp.validate('input', {'actions': [{'type': 'type', 'text': 'hi'}], 'window': WINDOW})

    def test_validate_still_rejects_unknown_keys(self):
        from ai_mirror import mcp
        with self.assertRaises(ValueError):
            mcp.validate('input', {'actions': [{'type': 'move', 'x': 1, 'y': 1}], 'windoww': WINDOW})


if __name__ == '__main__':
    unittest.main()
