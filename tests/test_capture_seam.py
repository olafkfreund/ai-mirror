"""Capture timing and wire compatibility without a desktop session."""
import ast
import json
import os
import subprocess
import sys
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from test_capture_password import FakeGrimProcess, make_ppm
from test_invariants import Base
from test_image import raw_capture
from test_window_capture import win

from ai_mirror import control, events, guard, host, image, mask, mcp, ocr, wait


REGION = [0, 0, 2, 2]
PPM = make_ppm(2, 2)
PNG = image.to_png(image.read_ppm(PPM))
COMPARE = {'compare': True, 'window': '0xa', 'generation': 1}
CASES = (
    ('image', 'screenshot', {'region': REGION}, False, None),
    ('file', 'screenshot', {'region': REGION, 'image': False}, False, None),
    ('compare', 'screenshot', COMPARE, False, None),
    ('settled', 'wait', {'settled': {'quiet_ms': 200, 'region': REGION}, 'timeout': .1}, False, None),
    ('ocr', 'ocr', {'region': REGION}, False, None),
    ('refusal', 'screenshot', {'region': REGION}, True, 'sensitive'),
    ('error', 'screenshot', {'region': REGION}, False, 'unavailable'),
)


class CaptureSeam(Base):
    def setUp(self):
        super().setUp()
        self.real_popen = subprocess.Popen
        self.now = 0
        self.enterContext(patch.object(wait.time, 'monotonic', lambda: self.now))
        self.enterContext(patch.object(wait.time, 'sleep', self.advance))
        self.enterContext(patch.dict(wait.READ_INTERVALS, settled=.1))
        self.rows = self.enterContext(patch.object(host, 'windows', return_value=[win('0xa')]))
        self.enterContext(patch.object(host, 'monitors', return_value=[{'id': 1, 'name': 'DP-1', 'x': 0, 'y': 0, 'w': 2560, 'h': 1440}]))
        self.enterContext(patch.object(host, 'visible_workspaces', return_value={'1'}))
        self.enterContext(patch.object(host, 'check_display'))
        self.enterContext(patch.object(control, 'watch'))
        state = {'owner': 'agent', 'generation': 1}
        self.enterContext(patch.object(control, 'read_state', return_value=state))
        self.enterContext(patch.object(control, '_load', return_value=state))
        self.enterContext(patch.object(events, 'held', return_value=True))
        self.enterContext(patch.object(events, 'RUNNING', False))
        self.enterContext(patch.object(mask, 'password_boxes', return_value=([], 'none')))
        self.enterContext(patch.object(mask, 'after_capture', return_value=([], 'none')))
        self.enterContext(patch.object(ocr, '_tesseract', return_value=['fixture-tesseract']))
        self.enterContext(patch.object(subprocess, 'run', side_effect=self.run_process))
        self.popen = self.enterContext(patch.object(subprocess, 'Popen', side_effect=self.stream_process))
        self.enterContext(patch.object(guard, 'check', side_effect=self.check_seam))
        self.failed = False

    def advance(self, seconds):
        self.now += seconds

    def check_seam(self, seam, stub):
        if stub not in ('control._grim_stdout', 'control._capture_unscaled_ppm'):
            raise guard.Blocked(seam)

    def run_process(self, argv, **kwargs):
        if argv[0] == 'fixture-tesseract':
            self.assertEqual(kwargs['input'], PPM)
            return SimpleNamespace(returncode=0, stdout=b'header\n5\t1\t1\t1\t1\t1\t0\t0\t2\t2\t95\tReady')
        self.assertEqual(argv[0], 'grim')
        return SimpleNamespace(returncode=int(self.failed), stdout=PPM if '-t' in argv else PNG, stderr=b'fixture error')

    def stream_process(self, argv, **kwargs):
        self.assertEqual(argv[0], 'grim')
        return FakeGrimProcess(PPM)

    def reply(self, name, args, setting=None, *, baseline=False):
        with ExitStack() as scope:
            scope.enter_context(patch.dict(os.environ))
            if setting is None:
                os.environ.pop('AI_MIRROR_TIMINGS', None)
            else:
                os.environ['AI_MIRROR_TIMINGS'] = setting
            scope.enter_context(patch.multiple(mcp, FRAME_NUMBER=0, FRAMES={}, COMPARISON=None))
            self.now = 0
            if baseline:
                def direct(argv, *, stream=False, **kwargs):
                    start = subprocess.Popen if stream else subprocess.run
                    return start(['grim', *argv], **kwargs)

                scope.enter_context(raw_capture(direct))
                return mcp._call_tool(name, args)
            return mcp.call_tool(name, args)

    def test_grim_argv_head_is_only_in_capture_seam(self):
        src = Path(control.__file__).parent
        heads = []
        for path in src.rglob('*.py'):
            tree = ast.parse(path.read_bytes(), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, (ast.List, ast.Tuple)) and node.elts:
                    head = node.elts[0]
                    if isinstance(head, ast.Constant) and head.value == 'grim':
                        heads.append((path.name, node))
            if path.name == 'control.py':
                seam = next(node for node in tree.body
                            if isinstance(node, ast.FunctionDef) and node.name == '_capture_timed')
        self.assertEqual(len(heads), 1)
        self.assertEqual(heads[0][0], 'control.py')
        self.assertIn(heads[0][1], tuple(ast.walk(seam)))

    def test_serialized_replies_and_opt_in(self):
        for label, name, args, private, error in CASES:
            with self.subTest(case=label):
                self.rows.return_value = [win('0xa', at=(0, 0), **({'class': '1Password'} if private else {}))]
                self.failed = label == 'error'
                baseline = self.reply(name, args, baseline=True)
                payload = json.loads(baseline['content'][0]['text'])
                self.assertEqual(baseline['isError'], error is not None, payload)
                self.assertEqual(payload.get('code'), error)
                if label == 'settled':
                    self.assertEqual((payload['result'], payload['polls']), ('not_confirmed', 1))
                if label == 'ocr':
                    self.assertEqual(payload['lines'][0]['text'], 'Ready')
                expected = json.dumps(baseline).encode()
                for setting in (None, '0'):
                    self.assertEqual(json.dumps(self.reply(name, args, setting)).encode(), expected)
                timed = self.reply(name, args, '1')
                timings = timed.pop('timings')
                self.assertEqual(json.dumps(timed).encode(), expected)
                count = payload['polls'] if label == 'settled' else int(not private)
                self.assertEqual(len(timings['capture_ms']), count)
                self.assertGreaterEqual(timings['total_ms'], sum(timings['capture_ms']))
                self.assertIsNone(control.CAPTURE_TIMINGS.get())
                # A settled wait times each probe, so the gate can divide by one probe.
                self.assertEqual(len(timings['probe_ms']), payload['polls'] if label == 'settled' else 0)
                self.assertIsNone(control.PROBE_TIMINGS.get())
                # through_png_ms applies to screenshot and compare, never to settled, ocr, refusal or error.
                expected_png = 1 if label in ('image', 'file', 'compare') else 0
                self.assertEqual(len(timings['through_png_ms']), expected_png)
                if expected_png:
                    self.assertGreaterEqual(timings['through_png_ms'][0], timings['capture_ms'][0])
                    self.assertGreaterEqual(timings['total_ms'], timings['through_png_ms'][0])
                self.assertIsNone(control.THROUGH_PNG_TIMINGS.get())

    def test_stream_timing_includes_last_byte_and_exit(self):
        # Use the real process type behind the patched constructor. The child
        # writes a fixture in two parts, closes stdout, then delays its exit.
        def delayed(argv, **kwargs):
            self.assertEqual(argv[0], 'grim')
            script = ('import os, time\n'
                      f'os.write(1, {PPM[:-1]!r})\n'
                      'time.sleep(.06)\n'
                      f'os.write(1, {PPM[-1:]!r})\n'
                      'os.close(1)\n'
                      'time.sleep(.06)\n')
            return self.real_popen([sys.executable, '-I', '-B', '-c', script], **kwargs)

        self.popen.side_effect = delayed
        reply = self.reply('screenshot', COMPARE, '1')
        self.assertFalse(reply['isError'], reply)
        capture_ms, = reply['timings']['capture_ms']
        self.assertGreaterEqual(capture_ms, 120)

        timings = []
        token = control.CAPTURE_TIMINGS.set(timings)
        try:
            process = control._grim_stdout(options=['-g', '0,0 2x2'])
            self.assertEqual(timings, [])
            self.assertEqual(process.communicate(), (PPM, None))
            self.assertEqual(process.returncode, 0)
        finally:
            control.CAPTURE_TIMINGS.reset(token)
        capture_ms, = timings
        self.assertGreaterEqual(capture_ms, 120)

    def test_downscaled_argv_uses_unscaled_ppm_and_through_png_timings(self):
        # 640x480 region at max_size=320 (factor 2) with all host outputs at scale 1.
        raw_ppm = make_ppm(640, 480)
        seen = []

        def fake_stream(argv, **kwargs):
            self.assertEqual(argv[0], 'grim')
            seen.append(argv)
            return FakeGrimProcess(raw_ppm)

        def fake_run(argv, **kwargs):
            self.assertEqual(argv[0], 'grim')
            seen.append(argv)
            return SimpleNamespace(returncode=0, stdout=raw_ppm if '-t' in argv else PNG, stderr=b'')

        monitors = [{'id': 1, 'name': 'DP-1', 'x': 0, 'y': 0, 'w': 2560, 'h': 1440, 'scale': 1}]
        args = {'region': [0, 0, 640, 480], 'max_size': 320}
        with patch.object(host, 'monitors', return_value=monitors), \
                patch.object(subprocess, 'Popen', side_effect=fake_stream), \
                patch.object(subprocess, 'run', side_effect=fake_run):
            plain = self.reply('screenshot', args, None)
            self.assertFalse(plain['isError'], plain)
            self.assertNotIn('timings', plain)
            self.assertEqual(len(seen), 1)
            self.assertEqual(seen[0], ['grim', '-g', '0,0 640x480', '-t', 'ppm', '-'])
            self.assertNotIn('-s', seen[0])

            seen.clear()
            timed = self.reply('screenshot', args, '1')
            self.assertFalse(timed['isError'], timed)
            self.assertEqual(len(seen), 1)
            timings = timed.pop('timings')
            self.assertEqual(len(timings['capture_ms']), 1)
            self.assertEqual(len(timings['through_png_ms']), 1)
            self.assertGreaterEqual(timings['through_png_ms'][0], timings['capture_ms'][0])
            self.assertEqual(json.dumps(timed).encode(), json.dumps(plain).encode())
            self.assertIsNone(control.THROUGH_PNG_TIMINGS.get())
