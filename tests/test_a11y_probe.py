"""The element watch's child process (#164). Stand-in children only: no accessibility bus."""
import io
import json
import subprocess
import sys
import threading
import time
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from ai_mirror import a11y, a11y_probe, control, guard
from test_invariants import Base


class Probe(Base):
    def child(self, code):
        """Make _spawn start `code` instead; returns the list of children it started."""
        started = []

        def spawn():
            started.append(subprocess.Popen([sys.executable, '-c', code], stdin=subprocess.PIPE,
                                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL))
            return started[-1]
        self.enterContext(patch.object(a11y_probe, '_spawn', spawn))
        return started

    def ask(self, code, budget=20, stopped=lambda: False):
        self.started = self.child(code)
        try:
            return a11y_probe.ask({'name': 'Ready'}, budget, stopped)
        finally:
            self.assertEqual(len(self.started), 1)
            self.assertIsNotNone(self.started[0].returncode)

    def test_found_and_complete_miss(self):
        for found, complete in ((True, True), (True, False), (False, True)):
            with self.subTest(found=found, complete=complete):
                self.assertIs(self.ask(f'print({json.dumps({"found": found, "complete": complete, "withheld": False})!r})'), found)

    def test_the_request_goes_on_stdin_with_an_absolute_deadline(self):
        before = time.monotonic()
        # The child answers found only for the request it should have been sent.
        self.assertTrue(self.ask(
            'import json, sys; r = json.load(sys.stdin); d = r.pop("deadline"); '
            f'ok = r == {{"query": {{"name": "Ready"}}, "absent": False}} and {before} + 20 <= d <= {before} + 25; '
            'print(json.dumps({"found": ok, "complete": True, "withheld": False}))'))

    def test_a_failed_child_is_unavailable_and_never_a_miss(self):
        for code in ('print(\'{"found": false, "complete": false, "withheld": false}\')',
                     'print(\'{"found": false, "complete": false, "withheld": true}\')',    # incomplete comes first
                     'raise SystemExit(3)', 'pass', 'print("no")',
                     'print("[]")', 'print("null")', 'print(\'{"found": false}\')', 'print(\'{"complete": true}\')',
                     'print(\'{"found": false, "complete": true}\')',     # the reply before #182
                     'print(\'{"found": 0, "complete": 1, "withheld": 0}\')',
                     'print(\'{"found": false, "complete": true, "withheld": false, "error": true}\')',
                     'print(\'{"found": false, "complete": true, "withheld": false}\', flush=True); raise SystemExit(1)'):
            with self.subTest(code=code), self.assertRaises(control.MirrorError) as caught:
                self.ask(code)
            self.assertEqual(caught.exception.code, 'unavailable')

    def test_a_stuck_child_is_killed_at_the_deadline(self):
        started = time.monotonic()
        self.assertFalse(self.ask('import time; time.sleep(60)', budget=0.3))
        self.assertLess(time.monotonic() - started, 0.8)

    def test_a_stuck_child_is_killed_when_stopped(self):
        stop = threading.Event()
        timer = threading.Timer(0.2, stop.set)
        timer.start()
        self.addCleanup(timer.cancel)
        started = time.monotonic()
        self.assertFalse(self.ask('import time; time.sleep(60)', stopped=stop.is_set))
        self.assertLess(time.monotonic() - started, 0.7)

    def test_an_error_in_stopped_still_reaps_the_child(self):
        def stopped():
            raise OSError('state file')
        with self.assertRaises(OSError):
            self.ask('import time; time.sleep(60)', stopped=stopped)

    def test_the_child_prints_three_booleans_and_no_screen_text(self):
        for result, reply in (
                ({'nodes': [{'name': 'Secret'}]}, {'found': True, 'complete': True, 'withheld': False}),
                ({'nodes': [], 'content': True, 'note': 'Secret has none'}, {'found': False, 'complete': True, 'withheld': False}),
                ({'nodes': [], 'content': False, 'note': 'Secret'}, {'found': False, 'complete': False, 'withheld': False}),
                ({'nodes': [], 'content': True, 'unreadable': 2}, {'found': False, 'complete': False, 'withheld': False}),
                ({'nodes': [], 'content': True, 'withheld': 2, 'note': '2 window(s) were not looked at'},
                 {'found': False, 'complete': True, 'withheld': True}),
                # Everything in scope was withheld: nothing had content, and that is not a failed search.
                ({'nodes': [], 'content': False, 'withheld': 1}, {'found': False, 'complete': True, 'withheld': True}),
                ({'nodes': [], 'truncated': True}, {'found': False, 'complete': False, 'withheld': False})):
            with self.subTest(result=result), patch.object(a11y, 'look', return_value=result) as look, \
                    patch.object(sys, 'stdin', io.StringIO(
                        '{"query": {"role": "button"}, "absent": true, "deadline": 12.5}')), \
                    redirect_stdout(io.StringIO()) as out:
                a11y_probe.main()
                look.assert_called_once_with({'role': 'button'}, absent=True, enable=False, deadline=12.5)
                self.assertEqual(json.loads(out.getvalue()), reply)

    def test_the_real_spawn_is_guarded(self):
        with self.assertRaises(guard.Blocked):
            a11y_probe.ask({'name': 'Ready'}, 1, lambda: False)


if __name__ == '__main__':
    import unittest
    unittest.main()
