"""`screenshot window=<address>` (#100): one window, even on a hidden workspace.

No desktop: windows, monitors and grim are stubbed; the fake grim writes an
800x600 PNG header whatever it is asked for.
"""
import json
import struct
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from ai_mirror import api, cli, control, host, mcp, ocr

from test_invariants import Base
from test_image import raw_capture


def win(address, workspace='1', at=(100, 50), size=(800, 600), stable='18000005', **extra):
    row = {'address': address, 'class': 'foot', 'title': 'shell', 'at': list(at), 'size': list(size),
           'monitor': 1, 'workspace': workspace}
    if stable is not None:
        row['stableId'] = stable
    return {**row, **extra}


class WindowCapture(Base):
    def capture(self, windows, window='0xa', visible=('1',), **kwargs):
        self.calls = []

        def grim(argv, **kw):
            self.calls.append((argv, kw))
            w, h = 800, 600
            self.assertEqual(argv[-1], '-')
            png = (b'\x89PNG\r\n\x1a\n' + struct.pack('>I', 13) + b'IHDR' + struct.pack('>II', w, h))
            return SimpleNamespace(returncode=0, stdout=png, stderr='')

        with patch.object(host, 'windows', return_value=windows), \
             patch.object(host, 'visible_workspaces', return_value=set(visible)), \
             patch.object(host, 'monitors', return_value=[{'id': 1, 'name': 'DP-1'}]), \
             patch.object(host, 'check_display'), \
             patch.object(control.subprocess, 'run', grim):
            return control.screenshot(control.root() / 'w.png', window=window, **kwargs)

    def test_argv_region_and_monitor_name(self):
        got = self.capture([win('0xa')])
        argv, kw = self.calls[0]
        self.assertEqual(argv[:3], ['grim', '-T', '18000005'])
        self.assertIs(kw['stdin'], control.subprocess.DEVNULL)
        self.assertEqual(got['region'], [100, 50, 800, 600])
        self.assertEqual(got['output'], 'DP-1')
        self.assertEqual((got['window'], got['visible'], got['view_only']), ('0xa', True, False))

    def test_covered_window_ocr_reads_only_the_target(self):
        rows = [win('0xa'), win('0xb', stable='bbbb', **{'class': '1Password'})]
        watch = Mock()
        tsv = b'header\n5\t1\t1\t1\t1\t1\t4\t6\t8\t10\t95\tHello'
        with patch.object(host, 'windows', return_value=rows), \
             patch.object(host, 'visible_workspaces', return_value={'1'}), \
             patch.object(host, 'monitors', return_value=[]), \
             patch.object(ocr, '_tesseract', return_value=['tesseract']), \
             patch.object(host, 'check_display'), \
             patch.object(ocr.subprocess, 'run', side_effect=[
                 SimpleNamespace(returncode=0, stdout=b'pixels'),
                 SimpleNamespace(returncode=0, stdout=tsv)]) as run:
            got = api.run('ocr', {'window': '0xa', '_capture_watch': watch})
        argv, = run.call_args_list[0].args
        self.assertEqual(argv, ['grim', '-T', '18000005', '-s', str(ocr.SCALE), '-t', 'ppm', '-'])
        self.assertIs(run.call_args_list[0].kwargs['stdin'], ocr.subprocess.DEVNULL)
        watch.return_value.assert_called_once_with(True)
        self.assertTrue(got['view_only'])
        self.assertIn('overlaps', got['note'])
        self.assertEqual(got['lines'][0]['box'], [102, 53, 4, 5])

    def test_private_window_ocr_refused_before_and_after_capture(self):
        private = win('0xa', **{'class': '1Password'})
        for rows in ([[private]], [[win('0xa')], [private]]):
            with self.subTest(rows=rows), patch.object(host, 'windows', side_effect=rows), \
                 patch.object(host, 'visible_workspaces', return_value={'1'}), \
                 patch.object(host, 'monitors', return_value=[]), patch.object(ocr, 'read') as read:
                with self.assertRaises(control.MirrorError) as ctx:
                    api.run('ocr', {'window': '0xa'})
                self.assertEqual(ctx.exception.code, 'sensitive')
                self.assertEqual(read.call_count, len(rows) - 1)

    def test_bad_window_runs_no_grim(self):
        for windows, addr in (([win('0xa')], '0xzz'), ([win('0xa', stable=None)], '0xa'),
                              ([win('0xa', stable='1; rm')], '0xa')):
            with self.subTest(addr=addr, windows=windows):
                with self.assertRaises(control.MirrorError) as ctx:
                    self.capture(windows, window=addr)
                self.assertEqual(ctx.exception.code, 'invalid')
                self.assertEqual(self.calls, [])

    def test_private_window_refused_visible_or_hidden(self):
        for ws in ('1', '9'):
            with self.subTest(workspace=ws):
                with self.assertRaises(control.MirrorError) as ctx:
                    self.capture([win('0xa', workspace=ws, **{'class': '1Password'})])
                self.assertEqual(ctx.exception.code, 'sensitive')
                self.assertEqual(self.calls, [])

    def test_hidden_workspace_is_view_only(self):
        got = self.capture([win('0xa', workspace='9')])
        self.assertTrue(got['view_only'])
        self.assertFalse(got['visible'])

    def test_overlapped_is_view_only_with_note(self):
        got = self.capture([win('0xa'), win('0xb', at=(200, 100), size=(50, 50))])
        self.assertTrue(got['view_only'])
        self.assertIn('overlaps', got['note'])

    def test_window_excludes_output_and_region(self):
        for kw in ({'output': 'DP-1'}, {'region': [0, 0, 10, 10]}):
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                self.capture([win('0xa')], **kw)

    def test_layout_or_window_change_during_tracked_capture_removes_image(self):
        first = ('test_sig', [])
        second = ('another_sig', [])
        with patch.object(host, 'pointer_layout', side_effect=[first, second]):
            with self.assertRaises(control.MirrorError) as caught:
                self.capture([win('0xa')], track_layout=True)
        self.assertEqual(caught.exception.code, 'stale_frame')
        self.assertFalse((control.root() / 'w.png').exists())

    def test_from_frame_refuses_view_only(self):
        frame = {'generation': 1, 'region': [0, 0, 800, 600], 'width': 800, 'height': 600,
                 'window': '0xa', 'view_only': True}
        with patch.dict(mcp.FRAMES, {'f': frame}, clear=True):
            with self.assertRaises(control.MirrorError) as ctx:
                mcp.from_frame({'frame': 'f', 'actions': [{'type': 'click', 'x': 1, 'y': 1}]})
        self.assertEqual(ctx.exception.code, 'invalid')

    def test_a_usable_window_frame_maps_into_the_window_box(self):
        frame = {'generation': 1, 'region': [100, 50, 800, 600], 'width': 800, 'height': 600,
                 'window': '0xa', 'view_only': False}
        with patch.dict(mcp.FRAMES, {'f': frame}, clear=True):
            out = mcp.from_frame({'frame': 'f', 'actions': [{'type': 'click', 'x': 10, 'y': 20}]})
        self.assertEqual((out['actions'][0]['x'], out['actions'][0]['y']), (110, 70))

    def test_input_through_call_tool_never_reaches_api_for_a_view_only_frame(self):
        result = {'path': str(control.root() / 'w.png'), 'generation': 1, 'owner': 'off', 'width': 800,
                  'height': 600, 'region': [100, 50, 800, 600], 'output': 'DP-1', 'scale': 1.0,
                  'window': '0xa', 'visible': False, 'view_only': True, 'note': 'hidden'}
        ran = []

        def run(op, args=None, by='human'):
            ran.append(op)
            return result
        with patch.dict(mcp.FRAMES, {}, clear=True), patch.object(mcp.api, 'run', run):
            meta = json.loads(mcp.call_tool('screenshot', {'window': '0xa', 'image': False})['content'][0]['text'])
            self.assertTrue(meta['view_only'])
            got = mcp.call_tool('input', {'frame': meta['frame'], 'actions': [{'type': 'click', 'x': 1, 'y': 1}]})
        self.assertTrue(got['isError'])
        self.assertIn('invalid', got['content'][0]['text'])
        self.assertEqual(ran, ['screenshot'])

    def test_cli_parses_window(self):
        args = cli.build_parser().parse_args(['screenshot', '--window', '0xa'])
        self.assertEqual(args.window, '0xa')

    def test_downscaled_dimensions_crop_and_scale(self):
        from test_capture_password import FakeGrimProcess, make_ppm

        monitors = [{'id': 1, 'name': 'DP-1', 'x': 0, 'y': 0, 'w': 3840, 'h': 2160, 'scale': 1}]
        cases = (
            (2560, 40, 1280, 2, 2560, 40, 1280, 20),
            (3840, 40, 1280, 3, 3840, 39, 1280, 13),
            (1920, 41, 960, 2, 1920, 40, 960, 20),
        )
        for w, h, max_size, factor, crop_w, crop_h, out_w, out_h in cases:
            with self.subTest(w=w, h=h, max_size=max_size):
                seen = []

                def fake_capture(argv, *, stream=False, **kw):
                    seen.append(argv)
                    self.assertTrue(stream)
                    return FakeGrimProcess(make_ppm(crop_w, crop_h))

                with patch.object(host, 'windows', return_value=[]), \
                        patch.object(host, 'visible_workspaces', return_value={'1'}), \
                        patch.object(host, 'monitors', return_value=monitors), \
                        patch.object(host, 'check_display'), \
                        raw_capture(fake_capture):
                    got = control.screenshot(control.root() / f's_{w}.png', region=[13, 27, w, h], max_size=max_size)
                self.assertEqual(seen, [['-g', f'13,27 {crop_w}x{crop_h}', '-t', 'ppm', '-']])
                self.assertEqual(got['scale'], 1 / factor)
                self.assertEqual(got['region'], [13, 27, crop_w, crop_h])
                self.assertEqual((got['width'], got['height']), (out_w, out_h))
                self.assertLessEqual(max(got['width'], got['height']), max_size)

    def test_downscaled_input_maps_exact_on_odd_extent_and_nonzero_origin(self):
        from test_capture_password import FakeGrimProcess, make_ppm

        monitors = [{'id': 1, 'name': 'DP-1', 'x': 0, 'y': 0, 'w': 2560, 'h': 1440, 'scale': 1}]
        with patch.object(host, 'windows', return_value=[]), \
                patch.object(host, 'visible_workspaces', return_value={'1'}), \
                patch.object(host, 'monitors', return_value=monitors), \
                patch.object(host, 'check_display'), \
                raw_capture(lambda *a, **kw: FakeGrimProcess(make_ppm(1920, 40))):
            got = control.screenshot(control.root() / 'odd.png', region=[13, 27, 1920, 41], max_size=960)
        self.assertEqual(got['region'], [13, 27, 1920, 40])
        self.assertEqual((got['width'], got['height']), (960, 20))
        with patch.dict(mcp.FRAMES, {'f1': got}, clear=True):
            for ix, iy in ((0, 0), (1, 1), (479, 10), (959, 19)):
                out = mcp.from_frame({'frame': 'f1', 'actions': [{'type': 'click', 'x': ix, 'y': iy}]})
                self.assertEqual((out['actions'][0]['x'], out['actions'][0]['y']), (13 + 2 * ix, 27 + 2 * iy))

    def test_thin_region_below_factor_uses_legacy_path(self):
        from ai_mirror import image
        from test_capture_password import make_ppm

        monitors = [{'id': 1, 'name': 'DP-1', 'x': 0, 'y': 0, 'w': 2560, 'h': 1440, 'scale': 1}]
        seen = []
        png = image.to_png(image.read_ppm(make_ppm(1000, 1)))

        def fake_capture(argv, *, stream=False, **kw):
            seen.append(argv)
            self.assertFalse(stream)
            return SimpleNamespace(returncode=0, stdout=png, stderr=b'')

        with patch.object(host, 'windows', return_value=[]), \
                patch.object(host, 'visible_workspaces', return_value={'1'}), \
                patch.object(host, 'monitors', return_value=monitors), \
                patch.object(host, 'check_display'), \
                raw_capture(fake_capture):
            got = control.screenshot(control.root() / 'thin.png', region=[0, 0, 2000, 1], max_size=1000)
        self.assertIn('-s', seen[0])
        self.assertGreaterEqual(got['width'], 1)
        self.assertGreaterEqual(got['height'], 1)

    def test_non_integer_reduction_keeps_grim_scaling_and_size(self):
        from ai_mirror import image
        from test_capture_password import make_ppm

        monitors = [{'id': 1, 'name': 'DP-1', 'x': 0, 'y': 0, 'w': 2560, 'h': 1440, 'scale': 1}]
        seen = []
        png = image.to_png(image.read_ppm(make_ppm(800, 600)))

        def fake_capture(argv, *, stream=False, **kw):
            seen.append(argv)
            return SimpleNamespace(returncode=0, stdout=png, stderr=b'')

        # 1200 / 800 is a 1.5x reduction: grim scales to the requested size; nothing rounds up to 2x.
        with patch.object(host, 'windows', return_value=[]), \
                patch.object(host, 'visible_workspaces', return_value={'1'}), \
                patch.object(host, 'monitors', return_value=monitors), \
                patch.object(host, 'check_display'), \
                raw_capture(fake_capture):
            got = control.screenshot(control.root() / 'onehalf.png', region=[0, 0, 1200, 900], max_size=800)
        self.assertEqual(seen, [['-g', '0,0 1200x900', '-s', str(800 / 1200), '-']])
        self.assertEqual(got['region'], [0, 0, 1200, 900])
        self.assertEqual((got['width'], got['height']), (800, 600))

    def test_host_scale_2_output_keeps_legacy_argv_for_scale_1_target(self):
        from ai_mirror import image
        from test_capture_password import make_ppm

        monitors = [
            {'id': 1, 'name': 'DP-1', 'x': 0, 'y': 0, 'w': 2560, 'h': 1440, 'scale': 1},
            {'id': 2, 'name': 'DP-2', 'x': 2560, 'y': 0, 'w': 1920, 'h': 1080, 'scale': 2},
        ]
        seen = []
        png = image.to_png(image.read_ppm(make_ppm(1280, 720)))

        def fake_capture(argv, *, stream=False, **kw):
            seen.append(argv)
            self.assertFalse(stream)
            return SimpleNamespace(returncode=0, stdout=png, stderr=b'')

        with patch.object(host, 'windows', return_value=[]), \
                patch.object(host, 'visible_workspaces', return_value={'1'}), \
                patch.object(host, 'monitors', return_value=monitors), \
                patch.object(host, 'monitor', return_value=monitors[0]), \
                patch.object(host, 'check_display'), \
                raw_capture(fake_capture):
            got = control.screenshot(control.root() / 'hidpi_host.png', output='DP-1', max_size=1280)
        self.assertEqual(len(seen), 1)
        self.assertIn('-s', seen[0])
        self.assertEqual((got['width'], got['height']), (1280, 720))

    def test_unexpected_ppm_size_falls_back_once_to_legacy_path(self):
        from ai_mirror import image
        from test_capture_password import FakeGrimProcess, make_ppm

        monitors = [{'id': 1, 'name': 'DP-1', 'x': 0, 'y': 0, 'w': 2560, 'h': 1440, 'scale': 1}]
        fallback_png = image.to_png(image.read_ppm(make_ppm(320, 240)))
        for label, bad_ppm in (('smaller', make_ppm(320, 240)), ('larger', make_ppm(1280, 960))):
            with self.subTest(kind=label):
                seen = []

                def fake_capture(argv, *, stream=False, **kw):
                    seen.append(argv)
                    if stream:
                        return FakeGrimProcess(bad_ppm)
                    return SimpleNamespace(returncode=0, stdout=fallback_png, stderr=b'')

                with patch.object(host, 'windows', return_value=[]), \
                        patch.object(host, 'visible_workspaces', return_value={'1'}), \
                        patch.object(host, 'monitors', return_value=monitors), \
                        patch.object(host, 'check_display'), \
                        raw_capture(fake_capture):
                    got = control.screenshot(control.root() / f'fb_{label}.png',
                                             region=[0, 0, 640, 480], max_size=320)
                self.assertEqual(len(seen), 2)
                self.assertEqual(seen[0], ['-g', '0,0 640x480', '-t', 'ppm', '-'])
                self.assertIn('-s', seen[1])
                self.assertEqual((got['width'], got['height']), (320, 240))

    def test_covered_window_downscaled_uses_target_flag_and_returns_target_pixels(self):
        from test_capture_password import FakeGrimProcess, decode_png_rgb, make_ppm, rgb_at

        rows = [win('0xa', at=(10, 20), size=(960, 481), stable='18000005'),
                win('0xb', at=(10, 20), size=(960, 481), stable='99999999')]
        monitors = [{'id': 1, 'name': 'DP-1', 'x': 0, 'y': 0, 'w': 2560, 'h': 1440, 'scale': 1}]
        target_rgb = (12, 134, 210)
        seen = []

        def fake_capture(argv, *, stream=False, **kw):
            seen.append(argv)
            self.assertTrue(stream)
            return FakeGrimProcess(make_ppm(960, 481, target_rgb))

        dest = control.root() / 'covered_win.png'
        with patch.object(host, 'windows', return_value=rows), \
                patch.object(host, 'visible_workspaces', return_value={'1'}), \
                patch.object(host, 'monitors', return_value=monitors), \
                patch.object(host, 'check_display'), \
                raw_capture(fake_capture):
            got = control.screenshot(dest, window='0xa', max_size=320)
        self.assertEqual(seen, [['-T', '18000005', '-t', 'ppm', '-']])
        self.assertTrue(got['view_only'])
        self.assertEqual(got['scale'], 1 / 3)
        self.assertEqual(got['region'], [10, 20, 960, 480])
        w, h, pixels = decode_png_rgb(dest.read_bytes())
        self.assertEqual((w, h), (320, 160))
        self.assertEqual(rgb_at(pixels, w, 0, 0), target_rgb)
        self.assertEqual(rgb_at(pixels, w, 319, 159), target_rgb)


if __name__ == '__main__':
    unittest.main()
