"""Tests for host.layer_keyboard()."""
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from ai_mirror import host


class LayerKeyboardTests(unittest.TestCase):
    def test_parses_interactivity_0_1_2(self):
        stdout = (
            '0x111|omarchy-background|0|0\n'
            '0x222|omarchy-bar|2|2\n'
            '0x333|nixarchy-pkg-menu|3|1\n'
        )
        seen = {}

        def fake_run(argv, **kwargs):
            seen['argv'] = argv
            seen['kwargs'] = kwargs
            return SimpleNamespace(returncode=0, stdout=stdout, stderr='')

        with patch.dict(host.os.environ, {host.SIG: 'sig-123'}), patch.object(host.subprocess, 'run', fake_run):
            result = host.layer_keyboard()

        self.assertEqual(seen['argv'], ['hyprctl', '--instance', 'sig-123', 'repl', host.LAYER_KEYBOARD_LUA])
        self.assertIn(
            'if l.mapped then o[#o+1]=tostring(l.address).."|"..tostring(l.namespace)'
            '.."|"..tostring(l.layer).."|"..tostring(l.keyboard_interactivity)',
            seen['argv'][-1],
        )
        self.assertIs(seen['kwargs'].get('stdin'), subprocess.DEVNULL)
        self.assertEqual(seen['kwargs'].get('timeout'), 1.0)
        self.assertEqual(result, [
            {'address': '0x111', 'namespace': 'omarchy-background', 'level': 0, 'interactivity': 0},
            {'address': '0x222', 'namespace': 'omarchy-bar', 'level': 2, 'interactivity': 2},
            {'address': '0x333', 'namespace': 'nixarchy-pkg-menu', 'level': 3, 'interactivity': 1},
        ])

    def test_empty_output_returns_empty_list(self):
        def fake_run(argv, **kwargs):
            return SimpleNamespace(returncode=0, stdout='', stderr='')

        with patch.dict(host.os.environ, {host.SIG: 'sig-123'}), patch.object(host.subprocess, 'run', fake_run):
            self.assertEqual(host.layer_keyboard(), [])

    def test_invalid_outputs_and_failures_return_none(self):
        bad_outputs = [
            '0x111|omarchy-bar|2|nil\n',
            'not-valid-output\n',
            '0x111|omarchy-bar|2\n',
            '0x111|omarchy-bar|notint|1\n',
            '0x111|omarchy-bar|2|3\n',
            '0x111|omarchy-bar|2|-1\n',
        ]
        for stdout in bad_outputs:
            with self.subTest(stdout=stdout):
                def fake_run(argv, **kwargs):
                    return SimpleNamespace(returncode=0, stdout=stdout, stderr='')

                with patch.dict(host.os.environ, {host.SIG: 'sig-123'}), patch.object(host.subprocess, 'run', fake_run):
                    self.assertIsNone(host.layer_keyboard())

    def test_nonzero_exit_returns_none(self):
        def fake_run(argv, **kwargs):
            return SimpleNamespace(returncode=1, stdout='', stderr='err')

        with patch.dict(host.os.environ, {host.SIG: 'sig-123'}), patch.object(host.subprocess, 'run', fake_run):
            self.assertIsNone(host.layer_keyboard())

    def test_timeout_returns_none(self):
        def fake_run(argv, **kwargs):
            raise subprocess.TimeoutExpired(argv, 1.0)

        with patch.dict(host.os.environ, {host.SIG: 'sig-123'}), patch.object(host.subprocess, 'run', fake_run):
            self.assertIsNone(host.layer_keyboard())

    def test_decode_error_returns_none(self):
        error = UnicodeDecodeError('utf-8', b'\xff', 0, 1, 'invalid start byte')
        with patch.dict(host.os.environ, {host.SIG: 'sig-123'}), patch.object(
                host.subprocess, 'run', side_effect=error):
            self.assertIsNone(host.layer_keyboard())


if __name__ == '__main__':
    unittest.main()
