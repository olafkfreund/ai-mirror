"""Observation predicates with a fake clock and stubbed desktop readers."""
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from ai_mirror import a11y, api, control, host, mcp, ocr, wait
from test_invariants import Base


REGION = [0, 0, 2, 2]
ARGS = {
    'element': {'name': 'Ready'},
    'text': {'query': 'Ready', 'region': REGION},
    'settled': {'quiet_ms': 200, 'region': REGION},
}
PPM = b'P6\n2 2\n255\n'


class WaitPredicates(Base):
    def setUp(self):
        super().setUp()
        self.now = 0
        self.enterContext(patch.object(wait.time, 'monotonic', lambda: self.now))
        self.enterContext(patch.object(wait.time, 'sleep', self.advance))
        self.enterContext(patch.object(host, 'windows', return_value=[]))
        self.enterContext(patch.object(host, 'visible_workspaces', return_value={'1'}))
        self.enterContext(patch.object(host, 'check_display'))
        self.enterContext(patch.object(control, 'watch'))
        self.element = self.enterContext(patch.object(a11y, 'find', return_value={'nodes': []}))
        self.text = self.enterContext(patch.object(ocr, 'read', return_value={'lines': []}))
        self.grim = self.enterContext(patch.object(ocr.subprocess, 'run',
                                                  return_value=SimpleNamespace(returncode=0, stdout=PPM + bytes(12))))
        self.readers = {'element': self.element, 'text': self.text, 'settled': self.grim}

    def advance(self, seconds):
        self.now += seconds

    def run_wait(self, name, timeout=1, **kw):
        return api.run('wait', {name: ARGS[name], 'timeout': timeout}, **kw)

    def test_confirmed_and_interval(self):
        self.element.side_effect = [{'nodes': []}, {'nodes': [{}]}]
        self.text.side_effect = [{'lines': []}, {'lines': [{}]}]
        for name, minimum in [('element', 250), ('text', 500), ('settled', 200)]:
            with self.subTest(name=name):
                result = self.run_wait(name)
                self.assertEqual(result['result'], 'confirmed')
                self.assertEqual(result['via'], 'poll')
                self.assertGreaterEqual(result['waited_ms'], minimum)
        self.assertEqual(self.element.call_args.kwargs['limit'], 1)
        self.assertEqual(self.grim.call_args.args[0][-3:], ['-t', 'ppm', '-'])

    def test_changing_pixels_reset_quiet_time(self):
        self.grim.side_effect = [SimpleNamespace(returncode=0, stdout=PPM + bytes([i % 2]) * 12)
                                 for i in range(10)]
        self.assertEqual(self.run_wait('settled', 0.3)['result'], 'not_confirmed')

    def test_deadlines_and_no_further_reads_after_expiry(self):
        for name, reader in self.readers.items():
            with self.subTest(name=name):
                self.now = 0
                result = self.run_wait(name, 0.1)
                self.assertEqual((result['result'], result['waited_ms']), ('not_confirmed', 100))
                self.assertGreater(reader.call_count, 0)
                key = 'timeout' if name == 'settled' else 'deadline'
                for call in reader.call_args_list:
                    self.assertGreater(call.kwargs[key], 0)
                    self.assertLessEqual(call.kwargs[key], 0.1)
                calls = reader.call_count
                self.assertEqual(self.run_wait(name, 0)['polls'], 0)
                self.assertEqual(reader.call_count, calls)

    def test_unavailable_and_preserved_errors(self):
        for name, reader in self.readers.items():
            with self.subTest(name=name):
                reader.side_effect = OSError('reader failed')
                self.assertEqual(self.run_wait(name)['result'], 'unavailable')
                for code in ('sensitive', 'not_owner', 'stale_generation', 'cancelled'):
                    error = control.MirrorError(code, 'refused')
                    reader.side_effect = error
                    with self.assertRaises(control.MirrorError) as caught:
                        self.run_wait(name)
                    self.assertIs(caught.exception, error)

    def test_cancellation_during_probe(self):
        for name, reader in self.readers.items():
            with self.subTest(name=name):
                cancel = mcp.Cancellation()
                try:
                    def read(*args, **kw):
                        cancel.set()
                        return reader.return_value

                    reader.side_effect = read
                    self.assertEqual(self.run_wait(name, cancel=cancel)['result'], 'cancelled')
                    self.assertEqual(reader.call_count, 1)
                finally:
                    cancel.close()

    def test_mcp_rejects_app_alone(self):
        reply = mcp.call_tool('wait', {'element': {'app': 'foot'}})
        self.assertTrue(reply['isError'])
        self.assertEqual(json.loads(reply['content'][0]['text'])['code'], 'invalid')
        self.element.assert_not_called()

    def test_mcp_stops_polling_after_observation_policy_changes(self):
        policy = {'mode': 'normal', 'revision': 0}

        def read(**kw):
            policy['revision'] += 1
            return {'nodes': []}

        self.element.side_effect = read
        with patch.object(control, 'read_observation_policy', side_effect=lambda: policy.copy()):
            reply = mcp.call_tool('wait', {'element': ARGS['element']})
        self.assertTrue(reply['isError'])
        self.assertEqual(json.loads(reply['content'][0]['text'])['code'], 'observation_denied')
        self.element.assert_called_once()

    def test_deadline_expiry_during_read_returns_not_confirmed(self):
        def element_timeout(**kw):
            self.now += 0.2
            return {'nodes': [], 'truncated': True}

        def text_timeout(*args, **kw):
            self.now += 0.2
            raise TimeoutError('ocr timed out')

        def settled_timeout(*args, **kw):
            self.now += 0.2
            raise subprocess.TimeoutExpired('grim', 0.1)

        for name, side_effect in (
            ('element', element_timeout),
            ('text', text_timeout),
            ('settled', settled_timeout),
        ):
            with self.subTest(name=name):
                self.now = 0
                self.readers[name].side_effect = side_effect
                self.assertEqual(self.run_wait(name, 0.1)['result'], 'not_confirmed')

        # Truncated a11y.find before deadline without cancellation is still unavailable.
        self.now = 0
        self.element.side_effect = lambda **kw: {'nodes': [], 'truncated': True}
        self.assertEqual(self.run_wait('element', 1.0)['result'], 'unavailable')

    def test_cancellation_during_read_exception_returns_cancelled(self):
        for name, exc in (
            ('element', None),
            ('text', TimeoutError('cancelled')),
            ('settled', subprocess.TimeoutExpired('grim', 0.1)),
        ):
            with self.subTest(name=name):
                cancel = mcp.Cancellation()
                try:
                    def read(*args, **kw):
                        cancel.set()
                        if exc is not None:
                            raise exc
                        return {'nodes': [], 'truncated': True}

                    self.readers[name].side_effect = read
                    self.assertEqual(self.run_wait(name, cancel=cancel)['result'], 'cancelled')
                    self.assertEqual(self.readers[name].call_count, 1)
                finally:
                    cancel.close()


class WatchKeywords(Base):
    """wait.until's watch keywords (#145); their defaults leave wait unchanged."""

    def poll_args(self, **keywords):
        seen = {}

        def poll(check, budget, **kwargs):
            seen.update(kwargs, budget=budget, holds=check(0))
            return {'result': 'confirmed', 'polls': 1}

        with patch.object(wait, 'poll', poll), \
                patch.dict(wait.PREDICATES, {'window_class': lambda value, budget: True}):
            wait.until({'window_class': 'x', 'timeout': keywords.pop('timeout', None)}, **keywords)
        return seen

    def test_timeout_cap(self):
        self.assertEqual(wait._timeout(1200, cap=1800), 1200)
        self.assertEqual(wait._timeout(5000, cap=1800), 1800)
        self.assertEqual(wait._timeout(1200), wait.MAX_TIMEOUT)
        for bad in ('nan', -1):
            with self.assertRaises(ValueError):
                wait._timeout(bad, cap=1800)
        self.assertGreater(self.poll_args(timeout=1200, max_timeout=1800)['budget'], wait.MAX_TIMEOUT)
        self.assertLessEqual(self.poll_args(timeout=1200)['budget'], wait.MAX_TIMEOUT)

    def test_defaults_unchanged(self):
        seen = self.poll_args()
        self.assertEqual((seen['interval'], seen['strict']), (wait.INTERVAL, False))

    def test_min_interval_and_strict_reach_poll(self):
        seen = self.poll_args(min_interval=1.0, strict=True)
        self.assertEqual((seen['interval'], seen['strict']), (max(1.0, wait.INTERVAL), True))

    def test_wrap_receives_and_replaces_the_probe(self):
        calls = []

        def wrap(name, value, probe):
            calls.append((name, value, probe(0)))
            return lambda budget: False

        seen = self.poll_args(wrap=wrap)
        self.assertEqual(calls, [('window_class', 'x', True)])
        self.assertFalse(seen['holds'], 'the wrapped probe decides')


class WaitElementCoverage(Base):
    def setUp(self):
        super().setUp()
        self.now = 0
        self.enterContext(patch.object(wait.time, 'monotonic', lambda: self.now))
        self.enterContext(patch.object(wait.time, 'sleep', lambda s: setattr(self, 'now', self.now + s)))
        self.enterContext(patch.object(host, 'windows', return_value=[]))
        self.enterContext(patch.object(host, 'visible_workspaces', return_value={'1'}))
        self.enterContext(patch.object(host, 'check_display'))
        self.enterContext(patch.object(control, 'watch'))

    def test_absent_does_not_confirm_when_tree_has_only_frame(self):
        from test_a11y_collection import FakeAtspi, FakeNode

        desktop = FakeNode('desktop', 'desktop frame',
                           FakeNode('Chromium', 'application', FakeNode('Document', 'frame')))
        with patch.object(a11y, '_atspi', return_value=FakeAtspi(desktop)):
            reply = api.run('wait', {'element': {'name': 'Ready'}, 'absent': True, 'timeout': 1})
        self.assertEqual(reply['result'], 'unavailable')
        self.assertIn('no accessibility content', reply['reason'])
