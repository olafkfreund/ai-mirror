"""Change-aware capture through MCP, with no compositor or desktop input."""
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
from test_image import raw_capture
from test_invariants import Base
from test_window_capture import win

ME = {'pid': os.getpid(), 'start': control.proc_start(os.getpid())}


def ppm(width=800, height=600, pixel=b'\xff\xff\xff'):
    return f'P6\n{width} {height}\n255\n'.encode() + pixel * (width * height)


class Comparison(Base):
    def setUp(self):
        super().setUp()
        self.addCleanup(setattr, mcp, 'COMPARISON', None)
        mcp.COMPARISON = None
        self.state = {'owner': 'agent', 'held_by': ME, 'generation': 1, 'instance': os.environ[host.SIG], 'idle_deadline': control.monotonic() + control.IDLE_LIMIT}
        self.rows = [win('0xa')]
        self.ppm = ppm()
        for obj, name, value in ((control, 'SERVER', ME), (control, 'read_state', lambda: self.state),
                                 (control, '_load', lambda: self.state),
                                 (host, 'windows', lambda: self.rows),
                                 (host, 'monitors', lambda: [{'id': 1, 'name': 'DP-1'}]),
                                 (host, 'visible_workspaces', lambda: {'1'}),
                                 (control, '_read_ppm', lambda process: self.ppm),
                                 (control, '_grim_stdout', lambda *args: None)):
            p = patch.object(obj, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = patch.dict(mcp.FRAMES, {}, clear=True)
        p.start()
        self.addCleanup(p.stop)

    def capture(self, **extra):
        result = mcp.call_tool('screenshot', {'compare': True, 'window': '0xa', 'generation': 1, **extra})
        return result, json.loads(result['content'][0]['text'])

    def test_baseline_unchanged_changed_and_same_image(self):
        first, a = self.capture()
        second, b = self.capture()
        self.ppm = ppm(pixel=b'\x00\x00\x00')
        third, c = self.capture()
        self.assertEqual([x['comparison']['status'] for x in (a, b, c)],
                         ['baseline', 'unchanged', 'changed'])
        self.assertEqual(b['comparison']['previous_frame'], a['frame'])
        self.assertEqual(c['comparison']['previous_frame'], b['frame'])
        self.assertEqual(first['content'][1]['mimeType'], 'image/png')
        self.assertTrue(base64.b64decode(first['content'][1]['data']).startswith(b'\x89PNG\r\n\x1a\n'))
        self.assertEqual(first['content'][1]['data'], second['content'][1]['data'])
        self.assertNotEqual(second['content'][1]['data'], third['content'][1]['data'])
        self.assertEqual(mcp.FRAMES[c['frame']]['region'], c['region'])

    def test_identity_and_visibility_changes_rebaseline(self):
        self.capture()
        for row in (win('0xa', stable='18000006'), win('0xa', at=(101, 50)),
                    win('0xa', size=(1000, 600)), win('0xa', workspace='9'),
                    win('0xa')):
            self.rows[:] = [row]
            _, got = self.capture()
            self.assertEqual(got['comparison']['status'], 'baseline')
        self.rows[:] = [win('0xa'), win('0xb', at=(200, 100), size=(50, 50))]
        _, covered = self.capture()
        self.assertTrue(covered['view_only'])
        self.assertEqual(covered['comparison']['status'], 'baseline')
        refused = mcp.call_tool('input', {'frame': covered['frame'], 'actions': [{'type': 'click', 'x': 1, 'y': 1}]})
        self.assertTrue(refused['isError'])
        self.assertEqual(json.loads(refused['content'][0]['text'])['code'], 'invalid')
        self.ppm = ppm(640, 480)
        self.assertEqual(self.capture(max_size=640)[1]['comparison']['status'], 'baseline')

    def test_changed_during_capture_or_private_after_is_not_published(self):
        initial = len(mcp.FRAMES)
        def change(_):
            self.rows[:] = [win('0xa', at=(102, 50))]
            return self.ppm
        with patch.object(control, '_read_ppm', change):
            result, _ = self.capture()
        self.assertTrue(result['isError'])
        self.assertEqual(len(mcp.FRAMES), initial)
        self.rows[:] = [win('0xa')]
        def private(_):
            self.rows[:] = [win('0xa', **{'class': '1Password'})]
            return self.ppm
        with patch.object(control, '_read_ppm', private):
            result, error = self.capture()
        self.assertEqual(error['code'], 'sensitive')
        self.assertEqual(len(mcp.FRAMES), initial)

    def test_private_before_and_invalid_image(self):
        self.rows[:] = [win('0xa', **{'class': '1Password'})]
        self.assertEqual(self.capture()[1]['code'], 'sensitive')
        self.rows[:] = [win('0xa')]
        for bad in (b'wrong', ppm()[:32], ppm(1281, 1)):
            self.ppm = bad
            result, error = self.capture()
            self.assertTrue(result['isError'])
            self.assertEqual(error['code'], 'unavailable')
        self.assertEqual(mcp.FRAMES, {})

    def test_grant_failures_clear_baseline_and_refuse(self):
        self.capture()
        for changes, code in (({'owner': 'off'}, 'not_owner'),
                              ({'held_by': {'pid': 9}}, 'not_owner'),
                              ({'held_by': None}, 'not_owner'),
                              ({'generation': 2}, 'stale_generation'),
                              ({'instance': os.environ[host.SIG], 'idle_deadline': control.monotonic() - 1}, 'not_owner')):
            self.state.update({'owner': 'agent', 'held_by': ME, 'generation': 1,
                               'instance': os.environ[host.SIG], 'idle_deadline': control.monotonic() + control.IDLE_LIMIT})
            self.capture()
            self.state.update(changes)
            self.assertEqual(self.capture()[1]['code'], code)
            self.assertIsNone(mcp.COMPARISON)
        self.state.update({'owner': 'agent', 'held_by': ME, 'generation': 2,
                           'instance': os.environ[host.SIG], 'idle_deadline': control.monotonic() + control.IDLE_LIMIT})
        result = mcp.call_tool('screenshot', {'compare': True, 'window': '0xa', 'generation': 2})
        self.assertEqual(json.loads(result['content'][0]['text'])['comparison']['status'], 'baseline')

    def test_revocation_during_capture_and_validation(self):
        self.capture()
        def revoke(_):
            self.state['owner'] = 'off'
            return self.ppm
        with patch.object(control, '_read_ppm', revoke):
            result, _ = self.capture()
        self.assertTrue(result['isError'])
        self.assertIsNone(mcp.COMPARISON)
        self.state['owner'] = 'agent'
        self.assertEqual(self.capture()[1]['comparison']['status'], 'baseline')
        for args in ({'image': False}, {'output': 'all'}, {'region': [0, 0, 1, 1]},
                     {'max_size': 1281}, {'window': ''}, {'generation': True}):
            self.assertTrue(self.capture(**args)[0]['isError'])

    def test_ordinary_capture_does_not_replace_baseline(self):
        _, a = self.capture()
        with patch.object(mcp.api, 'run', return_value={
            'path': str(control.root() / 'none.png'), 'generation': 1, 'owner': 'agent',
            'width': 800, 'height': 600, 'region': [100, 50, 800, 600], 'output': 'DP-1'}):
            self.assertFalse(mcp.call_tool('screenshot', {'image': False})['isError'])
        _, b = self.capture()
        self.assertEqual(b['comparison']['previous_frame'], a['frame'])

    def test_revocation_during_encoding_discards_image(self):
        _, first = self.capture()
        encode = mcp.base64.b64encode

        def revoke(image):
            self.state['owner'] = 'off'
            return encode(image)

        with patch.object(mcp.base64, 'b64encode', revoke):
            result, error = self.capture()
        self.assertTrue(result['isError'])
        self.assertEqual(error['code'], 'not_owner')
        self.assertEqual(len(result['content']), 1)
        self.assertEqual(list(mcp.FRAMES), [first['frame']])
        self.assertIsNone(mcp.COMPARISON)

    def test_release_clears_baseline_and_aborts_helper(self):
        self.capture()
        with patch.object(control.HELPER, 'abort') as abort:
            mcp.release()
        self.assertIsNone(mcp.COMPARISON)
        abort.assert_called_once_with()


class DownscaledComparison(Base):
    def setUp(self):
        super().setUp()
        self.addCleanup(setattr, mcp, 'COMPARISON', None)
        mcp.COMPARISON = None
        self.state = {'owner': 'agent', 'held_by': ME, 'generation': 1,
                      'instance': os.environ[host.SIG],
                      'idle_deadline': control.monotonic() + control.IDLE_LIMIT}
        self.monitors = [{'id': 1, 'name': 'DP-1', 'x': 0, 'y': 0, 'w': 2560, 'h': 1440, 'scale': 1}]
        self.rows = [win('0xa', at=(13, 27), size=(1921, 41), stable='18000005'),
                     win('0xb', at=(13, 27), size=(1921, 41), stable='99999999')]
        for obj, name, value in (
            (control, 'SERVER', ME),
            (control, 'read_state', lambda: self.state),
            (control, '_load', lambda: self.state),
            (host, 'windows', lambda: self.rows),
            (host, 'monitors', lambda: self.monitors),
            (host, 'visible_workspaces', lambda: {'1'}),
            (host, 'check_display', lambda: None),
        ):
            self.enterContext(patch.object(obj, name, value))
        self.enterContext(patch.dict(mcp.FRAMES, {}, clear=True))

    def test_covered_window_comparison_crops_and_maps_changed_box(self):
        from test_capture_password import FakeGrimProcess, decode_png_rgb, make_ppm, rgb_at

        base_rgb = (20, 120, 220)
        first_ppm = make_ppm(1921, 41, base_rgb)
        # Change a 2x2 block at raw (32, 16) -> output (16, 8) -> changed_box block [16..24) x [8..16)
        # -> global [13 + 32, 27 + 16, 16, 16] = [45, 43, 16, 16].
        second_buf = bytearray(first_ppm)
        header_end = first_ppm.index(b'\n255\n') + len(b'\n255\n')
        for dy in range(2):
            for dx in range(2):
                off = header_end + ((16 + dy) * 1921 + (32 + dx)) * 3
                second_buf[off:off + 3] = b'\xff\x00\x00'
        frames = iter([first_ppm, bytes(second_buf)])
        seen = []

        def fake_capture(argv, *, stream=False, **kw):
            seen.append(argv)
            self.assertTrue(stream)
            return FakeGrimProcess(next(frames))

        with raw_capture(fake_capture):
            first = mcp.call_tool('screenshot', {'compare': True, 'window': '0xa', 'generation': 1, 'max_size': 1280})
            second = mcp.call_tool('screenshot', {'compare': True, 'window': '0xa', 'generation': 1, 'max_size': 1280})
        self.assertFalse(first['isError'], first)
        self.assertFalse(second['isError'], second)
        self.assertEqual(seen, [['-T', '18000005', '-t', 'ppm', '-'], ['-T', '18000005', '-t', 'ppm', '-']])
        meta1 = json.loads(first['content'][0]['text'])
        meta2 = json.loads(second['content'][0]['text'])
        self.assertTrue(meta1['view_only'])
        self.assertEqual(meta1['region'], [13, 27, 1920, 40])
        self.assertEqual((meta1['width'], meta1['height']), (960, 20))
        self.assertEqual(meta2['comparison']['status'], 'changed')
        self.assertEqual(meta2['comparison']['changed_box'], [45, 43, 16, 16])
        w, h, pixels = decode_png_rgb(base64.b64decode(first['content'][1]['data']))
        self.assertEqual((w, h), (960, 20))
        self.assertEqual(rgb_at(pixels, w, 0, 0), base_rgb)

    def test_resize_within_one_block_rebaselines(self):
        from test_capture_password import FakeGrimProcess, make_ppm

        sizes = iter([(1920, 40), (1921, 41)])

        def fake_capture(argv, *, stream=False, **kw):
            return FakeGrimProcess(make_ppm(*self.rows[0]['size'], (9, 9, 9)))

        statuses = []
        with raw_capture(fake_capture):
            for size in sizes:
                self.rows[0] = win('0xa', at=(13, 27), size=size, stable='18000005')
                got = mcp.call_tool('screenshot', {'compare': True, 'window': '0xa', 'generation': 1, 'max_size': 1280})
                self.assertFalse(got['isError'], got)
                meta = json.loads(got['content'][0]['text'])
                self.assertEqual(meta['region'], [13, 27, 1920, 40])
                statuses.append(meta['comparison']['status'])
        self.assertEqual(statuses, ['baseline', 'baseline'])

    def test_unexpected_ppm_size_falls_back_once(self):
        from test_capture_password import FakeGrimProcess, make_ppm

        self.rows[:] = [win('0xa', at=(10, 20), size=(640, 480), stable='18000005')]
        seen = []
        fallback_calls = []

        def fake_capture(argv, *, stream=False, **kw):
            seen.append(argv)
            return FakeGrimProcess(make_ppm(320, 240))

        def fake_grim_stdout(stable, scale):
            fallback_calls.append((stable, scale))
            return FakeGrimProcess(make_ppm(320, 240))

        with raw_capture(fake_capture), \
                patch.object(control, '_grim_stdout', side_effect=fake_grim_stdout):
            meta, _png, _img = control.comparison_capture('0xa', max_size=320)
        self.assertEqual(seen, [['-T', '18000005', '-t', 'ppm', '-']])
        self.assertEqual(fallback_calls, [('18000005', 0.5)])
        self.assertEqual((meta['width'], meta['height']), (320, 240))
        self.assertEqual(meta['region'], [10, 20, 640, 480])


class Reader(Base):
    def process(self, script):
        return subprocess.Popen([sys.executable, '-c', script], stdout=subprocess.PIPE,
                                stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def test_success_failure_and_size_limit(self):
        self.assertEqual(control._read_ppm(self.process("import sys;sys.stdout.buffer.write(b'ok')")), b'ok')
        with self.assertRaises(control.MirrorError):
            control._read_ppm(self.process('raise SystemExit(3)'))
        p = self.process("import sys;sys.stdout.buffer.write(b'x' * (8*1024*1024+1))")
        with self.assertRaises(control.MirrorError):
            control._read_ppm(p)
        self.assertIsNotNone(p.poll())
        self.assertTrue(p.stdout.closed)

    def test_timeout_kills_and_reaps(self):
        p = self.process('import time;time.sleep(10)')
        with patch.object(control.time, 'monotonic', side_effect=[0, 0.01]):
            # Force a short select timeout without waiting five seconds.
            with patch.object(control.select, 'select', return_value=([], [], [])):
                with self.assertRaises(control.MirrorError):
                    control._read_ppm(p)
        self.assertIsNotNone(p.poll())
        self.assertTrue(p.stdout.closed)

    def test_spawn_guard(self):
        with self.assertRaises(guard.Blocked):
            control._grim_stdout('18000005', 1.0)
        with self.assertRaises(guard.Blocked):
            control._capture_unscaled_ppm(['-T', '18000005'], (2, 2))
