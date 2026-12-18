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


if __name__ == '__main__':
    unittest.main()
