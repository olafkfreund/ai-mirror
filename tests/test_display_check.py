"""No Wayland client starts on a display other than the selected Hyprland's (#146, O2).

No desktop: hyprctl, grim, tesseract and the helper's spawn are stubbed.
"""
import contextlib
import io
import json
import os
import struct
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from ai_mirror import cli, control, guard, host, mcp, ocr

from test_events import ME
from test_invariants import Base, grant


class Spawned(Exception):
    pass


class DisplayBase(Base):
    """The selected instance, test_sig, is on wayland-1; another one is on wayland-2."""

    def setUp(self):
        super().setUp()
        self.ran = []
        self.instances = [{'instance': 'test_sig', 'wl_socket': 'wayland-1'},
                          {'instance': 'other', 'wl_socket': 'wayland-2'}]
        for patcher in (
                patch.dict(os.environ, {'WAYLAND_DISPLAY': 'wayland-1', 'AI_MIRROR_HELPER': '/fixture/helper'}),
                patch.object(control.subprocess, 'run', self.run_child),
                patch.object(control.subprocess, 'Popen', self.popen),
                patch.object(control, 'SERVER', ME),
                patch.object(host, 'windows', return_value=[]),
                patch.object(host, 'visible_workspaces', return_value={'1'}),
                patch.object(host, 'monitor', return_value={'x': 0, 'y': 0, 'w': 80, 'h': 60, 'name': 'DP-1'})):
            patcher.start()
            self.addCleanup(patcher.stop)
        os.environ.pop('WAYLAND_SOCKET', None)  # patch.dict puts it back

    def run_child(self, argv, **kw):
        if argv == ['hyprctl', 'instances', '-j']:
            return SimpleNamespace(returncode=0, stdout=json.dumps(self.instances), stderr='')
        self.ran.append(argv[0])
        if argv[0] == 'grim' and '-t' not in argv:
            self.assertEqual(argv[-1], '-')
            png = (b'\x89PNG\r\n\x1a\n' + struct.pack('>I', 13) + b'IHDR'
                                       + struct.pack('>II', 80, 60))
            return SimpleNamespace(returncode=0, stdout=png, stderr='')
        return SimpleNamespace(returncode=0, stdout=b'header\n', stderr='')

    def popen(self, argv, **kw):
        self.ran.append(argv[0])
        raise Spawned(argv[0])

    def assertWrong(self, call):
        with self.assertRaises(control.MirrorError) as ctx:
            call()
        self.assertEqual(ctx.exception.code, 'wrong_display')
        self.assertEqual(self.ran, [])
        return str(ctx.exception)


class Check(DisplayBase):
    def test_a_mismatch_names_both_displays(self):
        os.environ['WAYLAND_DISPLAY'] = 'wayland-2'
        self.assertIn("WAYLAND_DISPLAY wayland-2 is not the selected instance's socket wayland-1",
                      self.assertWrong(host.check_display))

    def test_a_match_passes_by_name_or_path(self):
        runtime = os.environ['XDG_RUNTIME_DIR']
        for name in ('wayland-1', f'{runtime}/wayland-1', f'{runtime}/x/../wayland-1'):
            with self.subTest(name), patch.dict(os.environ, {'WAYLAND_DISPLAY': name}):
                host.check_display()

    def test_an_unset_display_means_wayland_0(self):
        del os.environ['WAYLAND_DISPLAY']
        self.assertWrong(host.check_display)
        self.instances[0]['wl_socket'] = 'wayland-0'
        host.check_display()

    def test_an_inherited_socket_is_refused(self):
        with patch.dict(os.environ, {'WAYLAND_SOCKET': '7'}):
            self.assertIn('WAYLAND_SOCKET', self.assertWrong(host.check_display))

    def test_an_instance_that_is_gone_or_reports_no_socket_is_refused(self):
        with patch.dict(os.environ, {host.SIG: 'gone'}):
            self.assertWrong(host.check_display)
        del self.instances[0]['wl_socket']
        self.assertWrong(host.check_display)


class BeforeEveryChild(DisplayBase):
    def children(self):
        return (('grim', lambda: control.screenshot(control.root() / 'x.png')),
                ('grim', lambda: control._grim_stdout('18000005', 1.0)),
                ('grim', lambda: ocr._recognise([0, 0, 10, 10], ['/fixture/tesseract'], None)),
                ('/fixture/helper', lambda: control.Helper().start((0, 0, 80, 60))))

    def test_a_match_starts_each_child(self):
        guard.disarm()  # reaches the stubbed Popen
        for child, call in self.children():
            with self.subTest(child):
                self.ran.clear()
                with contextlib.suppress(Spawned):
                    call()
                self.assertEqual(self.ran[0], child)

    def test_a_mismatch_starts_none(self):
        guard.disarm()  # reaches the stubbed Popen
        os.environ['WAYLAND_DISPLAY'] = 'wayland-2'
        for child, call in self.children():
            with self.subTest(child):
                self.ran.clear()
                self.assertWrong(call)


class ThroughTheEntryPoints(DisplayBase):
    def setUp(self):
        super().setUp()
        os.environ['WAYLAND_DISPLAY'] = 'wayland-2'

    def assertToolWrong(self, name, args):
        result = mcp.call_tool(name, args)
        self.assertTrue(result['isError'], result)
        self.assertEqual(json.loads(result['content'][0]['text'])['code'], 'wrong_display')
        self.assertEqual(self.ran, [])

    def test_cli_screenshot(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = cli.main(['screenshot', '--out', str(control.root() / 'x.png')])
        self.assertNotEqual(code, 0)
        self.assertIn('wrong_display', out.getvalue())
        self.assertEqual(self.ran, [])
        self.assertFalse((control.root() / 'x.png').exists())

    def test_mcp_screenshot(self):
        self.assertToolWrong('screenshot', {})

    def test_mcp_input(self):
        generation = grant()['generation']
        guard.disarm()  # reaches the stubbed Popen
        self.ran.clear()
        self.assertToolWrong('input', {'generation': generation, 'actions': [{'type': 'move', 'x': 10, 'y': 10}]})

    def test_mcp_startup_survives_a_failed_resolve_and_refuses_at_capture(self):
        served = []

        def serve(*args):
            served.append(True)
            self.assertToolWrong('screenshot', {})
        with patch.object(host, 'resolve', side_effect=RuntimeError('Hyprland is not running')), \
                patch.object(mcp.events, 'start'), patch.object(mcp.Stdio, 'serve', serve), patch('signal.signal'):
            mcp.main()
        self.assertEqual(served, [True])


if __name__ == '__main__':
    unittest.main()
