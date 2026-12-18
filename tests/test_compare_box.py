"""Changed bounding box and unchanged streak for comparison captures (O9)."""
import base64
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from ai_mirror import control, guard, host, mcp
from test_invariants import Base
from test_window_capture import win

ME = {'pid': os.getpid(), 'start': control.proc_start(os.getpid())}


def make_ppm(width, height, bg=(0, 0, 0), edits=()):
    pixels = bytearray(bytes(bg) * (width * height))
    for x, y, rgb in edits:
        off = (y * width + x) * 3
        pixels[off:off + 3] = bytes(rgb)
    return f'P6\n{width} {height}\n255\n'.encode() + bytes(pixels)


class CompareBox(Base):
    def setUp(self):
        super().setUp()
        self.addCleanup(setattr, mcp, 'COMPARISON', None)
        mcp.COMPARISON = None
        self.state = {
            'owner': 'agent', 'held_by': ME, 'generation': 1,
            'instance': os.environ[host.SIG],
            'idle_deadline': control.monotonic() + control.IDLE_LIMIT,
        }
        self.rows = [win('0xa', at=(100, 50), size=(640, 480))]
        self.ppm = make_ppm(320, 240)
        for obj, name, value in (
            (control, 'SERVER', ME),
            (control, 'read_state', lambda: self.state),
            (control, '_load', lambda: self.state),
            (host, 'windows', lambda: self.rows),
            (host, 'monitors', lambda: [{'id': 1, 'name': 'DP-1'}]),
            (host, 'visible_workspaces', lambda: {'1'}),
            (control, '_read_ppm', lambda process: self.ppm),
            (control, '_grim_stdout', lambda *args: None),
        ):
            p = patch.object(obj, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = patch.dict(mcp.FRAMES, {}, clear=True)
        p.start()
        self.addCleanup(p.stop)

    def capture(self, **extra):
        args = {'compare': True, 'window': '0xa', 'generation': self.state['generation'], **extra}
        result = mcp.call_tool('screenshot', args)
        return result, json.loads(result['content'][0]['text'])

    def test_changed_box_with_scale_and_nonzero_origin(self):
        # Window 640x480 at (100, 50) captured at max_size=320 -> scale=0.5, image 320x240.
        first, a = self.capture(max_size=320)
        self.assertEqual(a['comparison']['status'], 'baseline')
        self.assertIsNone(a['comparison']['changed_box'])
        self.assertEqual(a['comparison']['unchanged_streak'], 0)
        self.assertEqual(first['content'][1]['mimeType'], 'image/png')
        self.assertTrue(base64.b64decode(first['content'][1]['data']).startswith(b'\x89PNG\r\n\x1a\n'))

        # Pixel edits at (9, 17) and (20, 25) -> 8px block box (8, 16, 16, 16) in image px
        # -> global [100 + 16, 50 + 32, 32, 32] = [116, 82, 32, 32].
        self.ppm = make_ppm(320, 240, edits=[(9, 17, (255, 0, 0)), (20, 25, (0, 255, 0))])
        _, b = self.capture(max_size=320)
        self.assertEqual(b['comparison']['status'], 'changed')
        self.assertEqual(b['comparison']['changed_box'], [116, 82, 32, 32])
        self.assertEqual(b['comparison']['unchanged_streak'], 0)

    def test_changed_box_with_negative_origin_and_scale(self):
        # Negative-origin monitor: window 640x480 at (-300, -40), max_size=320 -> scale=0.5.
        self.rows[:] = [win('0xa', at=(-300, -40), size=(640, 480))]
        self.ppm = make_ppm(320, 240)
        self.capture(max_size=320)

        # Pixel at (17, 25) -> 8px block (16, 24, 8, 8) -> global [-300 + 32, -40 + 48, 16, 16] = [-268, 8, 16, 16].
        self.ppm = make_ppm(320, 240, edits=[(17, 25, (10, 20, 30))])
        _, changed = self.capture(max_size=320)
        self.assertEqual(changed['comparison']['status'], 'changed')
        self.assertEqual(changed['comparison']['changed_box'], [-268, 8, 16, 16])

    def test_unchanged_streak_counts_and_resets_on_change_and_identity(self):
        self.rows[:] = [win('0xa', at=(10, 20), size=(64, 48))]
        self.ppm = make_ppm(64, 48)
        _, b0 = self.capture(max_size=320)
        self.assertEqual(b0['comparison']['status'], 'baseline')
        self.assertEqual(b0['comparison']['unchanged_streak'], 0)
        self.assertIsNone(b0['comparison']['changed_box'])

        _, u1 = self.capture(max_size=320)
        _, u2 = self.capture(max_size=320)
        self.assertEqual([u1['comparison']['status'], u2['comparison']['status']], ['unchanged', 'unchanged'])
        self.assertEqual([u1['comparison']['unchanged_streak'], u2['comparison']['unchanged_streak']], [1, 2])
        self.assertIsNone(u1['comparison']['changed_box'])
        self.assertIsNone(u2['comparison']['changed_box'])

        # A pixel change resets the streak to 0 and reports the global changed box.
        self.ppm = make_ppm(64, 48, edits=[(2, 3, (1, 2, 3))])
        _, c1 = self.capture(max_size=320)
        self.assertEqual(c1['comparison']['status'], 'changed')
        self.assertEqual(c1['comparison']['unchanged_streak'], 0)
        self.assertEqual(c1['comparison']['changed_box'], [10, 20, 8, 8])

        # Identical again -> streak starts back at 1.
        _, u3 = self.capture(max_size=320)
        self.assertEqual(u3['comparison']['status'], 'unchanged')
        self.assertEqual(u3['comparison']['unchanged_streak'], 1)
        self.assertIsNone(u3['comparison']['changed_box'])

        # Identity change (geometry) resets the streak to 0.
        self.rows[:] = [win('0xa', at=(12, 20), size=(64, 48))]
        _, g1 = self.capture(max_size=320)
        self.assertEqual(g1['comparison']['status'], 'baseline')
        self.assertEqual(g1['comparison']['unchanged_streak'], 0)
        self.assertIsNone(g1['comparison']['changed_box'])

        # Build streak again, then change target (stable_id) -> resets to 0.
        self.assertEqual(self.capture(max_size=320)[1]['comparison']['unchanged_streak'], 1)
        self.rows[:] = [win('0xa', stable='18000006', at=(12, 20), size=(64, 48))]
        _, t1 = self.capture(max_size=320)
        self.assertEqual(t1['comparison']['status'], 'baseline')
        self.assertEqual(t1['comparison']['unchanged_streak'], 0)

        # Build streak again, then change grant (generation) -> resets to 0.
        self.assertEqual(self.capture(max_size=320)[1]['comparison']['unchanged_streak'], 1)
        self.state['generation'] = 2
        _, gen1 = self.capture(max_size=320)
        self.assertEqual(gen1['comparison']['status'], 'baseline')
        self.assertEqual(gen1['comparison']['unchanged_streak'], 0)

    def test_one_baseline_in_memory_and_frames_hold_no_pixels(self):
        self.rows[:] = [win('0xa', at=(0, 0), size=(64, 48))]
        self.ppm = make_ppm(64, 48)
        _, first = self.capture(max_size=320)
        self.assertIsNotNone(mcp.COMPARISON)
        self.assertNotIn('image', mcp.FRAMES[first['frame']])
        self.assertNotIn('_image', mcp.FRAMES[first['frame']])

class GrimStdout(Base):
    def test_grim_stdout_requests_ppm_without_inheriting_stdout(self):
        guard.disarm()
        calls = []

        def fake_popen(argv, **kwargs):
            calls.append((argv, kwargs))
            return None

        with patch.object(host, 'check_display'), patch.object(control.subprocess, 'Popen', fake_popen):
            control._grim_stdout('18000005', 0.5)
        self.assertEqual(len(calls), 1)
        argv, kwargs = calls[0]
        self.assertEqual(argv, ['grim', '-T', '18000005', '-s', '0.5', '-t', 'ppm', '-'])
        self.assertEqual(kwargs['stdin'], subprocess.DEVNULL)
        self.assertEqual(kwargs['stdout'], subprocess.PIPE)
        self.assertEqual(kwargs['stderr'], subprocess.DEVNULL)
