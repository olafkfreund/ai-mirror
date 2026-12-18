"""A late ack must not answer a later command (#146, O4). The helper is a pair of pipes."""
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from ai_mirror import control, guard, host

from test_invariants import Base


class Ack(Base):
    def helper(self):
        """A process stand-in, with the helper's own ends of its stdin and stdout."""
        (stdin, ours), (theirs, stdout) = os.pipe(), os.pipe()
        files = os.fdopen(ours, 'wb', 0), os.fdopen(theirs, 'rb', 0)
        for file in files:
            self.addCleanup(file.close)
        for fd in (stdin, stdout):
            self.addCleanup(os.close, fd)
        proc = SimpleNamespace(stdin=files[0], stdout=files[1], poll=lambda: None,
                               wait=lambda timeout=None: 0, kill=lambda: None)
        return proc, stdin, stdout

    def test_a_late_ack_ends_that_helper_and_the_next_one_answers_for_itself(self):
        guard.disarm()  # the pipes below are the whole helper
        helper = control.Helper()
        helper.proc, stdin, stdout = self.helper()
        with self.assertRaisesRegex(RuntimeError, 'helper ack timeout'):
            helper.cmd('M 1 1', timeout=0.01)
        os.write(stdout, b'OK late\n')
        self.assertTrue(helper.proc.stdin.closed)
        self.assertFalse(helper.running)
        self.assertEqual((os.read(stdin, 99), os.read(stdin, 99)), (b'M 1 1\n', b''))  # EOF releases held input

        fresh, _, answers = self.helper()
        os.write(answers, b'READY\nOK own\n')
        with patch.object(control.subprocess, 'Popen', return_value=fresh), \
                patch.object(control, 'helper_binary', return_value='/fixture/helper'), \
                patch.object(host, 'check_display'):
            helper.start((0, 0, 20, 20))
        self.assertIs(helper.proc, fresh)
        self.assertEqual(helper.cmd('M 2 2', timeout=1), 'OK own')

    def test_an_ack_in_time_keeps_the_helper(self):
        guard.disarm()  # the pipes below are the whole helper
        helper = control.Helper()
        helper.proc, _, stdout = self.helper()
        os.write(stdout, b'OK\n')
        self.assertEqual(helper.cmd('M 1 1', timeout=1), 'OK')
        self.assertTrue(helper.running)


if __name__ == '__main__':
    unittest.main()
