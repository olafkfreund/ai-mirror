"""Step 8 (O7) agent-facing fixes. Needs no Wayland session."""
import io
import os
from pathlib import Path
import struct
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from ai_mirror import api, browser, cli, control, guard, host, input as aim_input, mcp, wait

from test_invariants import Base, FakeHelper, grant

ADDR = '0x55d1c2a3'


def _png_bytes(width: int, height: int) -> bytes:
    """Minimal 24-byte PNG header sufficient for control.screenshot's unpack."""
    return b'\x89PNG\r\n\x1a\n' + b'\x00\x00\x00\rIHDR' + struct.pack('>II', width, height)


class FloatDispatchTests(Base):
    def test_window_dispatch_float_strings(self):
        self.assertEqual(
            host.window_dispatch('float', ADDR, enabled=True),
            f'hl.dsp.window.float({{ window = "address:{ADDR}", action = "set" }})',
        )
        self.assertEqual(
            host.window_dispatch('float', ADDR, enabled=False),
            f'hl.dsp.window.float({{ window = "address:{ADDR}", action = "unset" }})',
        )
        self.assertEqual(
            host.window_dispatch('float', ADDR),
            f'hl.dsp.window.float({{ window = "address:{ADDR}", action = "toggle" }})',
        )

    def test_api_window_passes_enabled_to_dispatch(self):
        gen = grant()['generation']
        for floating, enabled, expected in (
            (False, True, 'action = "set"'),
            (True, False, 'action = "unset"'),
            (True, None, 'action = "toggle"'),
        ):
            with self.subTest(floating=floating, enabled=enabled):
                state = {'floating': floating}
                dispatched = []

                def ctl(*argv, **kw):
                    if argv[0] == 'dispatch':
                        dispatched.append(argv[1])
                        state['floating'] = not state['floating'] if enabled is None else enabled
                        return 'ok'
                    return '{}'

                def windows(timeout=10):
                    return [{'address': ADDR, 'class': 'foot', 'title': 't', 'at': [0, 0], 'size': [800, 600],
                             'monitor': 0, 'floating': state['floating'], 'fullscreen': 0, 'workspace': '1',
                             'pid': 7, 'focusHistoryID': 1}]

                args = {'action': 'float', 'address': ADDR, 'generation': gen, 'timeout': 0.1}
                if enabled is not None:
                    args['enabled'] = enabled
                with patch.object(host, 'windows', windows), patch.object(host, 'ctl', ctl):
                    result = api.run('window', args, by='agent')
                self.assertTrue(result['verified'])
                self.assertEqual(len(dispatched), 1)
                self.assertIn(expected, dispatched[0])


class BrowserArgvTests(Base):
    def test_browser_launch_includes_force_renderer_accessibility(self):
        root = Path(os.environ['XDG_RUNTIME_DIR'])
        manifest = root / 'manifest.json'
        manifest.write_text('{"name":"test"}')
        env = {
            'XDG_DATA_HOME': str(root / 'data'),
            'AI_MIRROR_BROWSER_MANIFEST': str(manifest),
            'AI_MIRROR_BROWSER_EXTENSION': '/fixture/ext',
            'AI_MIRROR_CHROMIUM': '/fixture/chromium',
            'AI_MIRROR_CHROMIUM_EXE': '/fixture/chromium',
        }
        fake_proc = SimpleNamespace(pid=os.getpid(), wait=lambda: 0, terminate=lambda: None)
        with patch.dict(os.environ, env), \
                patch.object(subprocess, 'Popen', return_value=fake_proc) as popen:
            guard.disarm()
            code = browser.launch()
        self.assertEqual(code, 0)
        argv = popen.call_args.args[0]
        self.assertIn('--force-renderer-accessibility', argv)


class WaitOwnerTests(Base):
    def test_wait_owner_predicate_mcp_and_cli(self):
        self.assertIn('owner', wait.PREDICATES)
        self.assertEqual(wait.until({'owner': 'off', 'timeout': 0.1})['result'], 'confirmed')
        self.assertEqual(wait.until({'owner': 'agent', 'timeout': 0.05})['result'], 'not_confirmed')

        states = iter([{'owner': 'pending'}, {'owner': 'pending'}, {'owner': 'agent'}])
        with patch.object(control, 'read_state', side_effect=lambda: next(states, {'owner': 'agent'})):
            res = wait.until({'owner': 'agent', 'timeout': 0.5})
        self.assertEqual(res['result'], 'confirmed')
        self.assertEqual(res['predicate'], 'owner')

        with self.assertRaises(ValueError):
            wait.until({'owner': 'human', 'timeout': 0.1})

        for valid in ('agent', 'off', 'pending'):
            mcp.validate('wait', {'owner': valid})
        with self.assertRaises(ValueError):
            mcp.validate('wait', {'owner': 'human'})

        parsed = cli.build_parser().parse_args(['wait', '--owner', 'agent'])
        self.assertEqual(parsed.owner, 'agent')


class DesktopIdCandidatesTests(Base):
    def setUp(self):
        super().setUp()
        root = Path(os.environ['XDG_RUNTIME_DIR'])
        self.home = root / 'home'
        app = self.home / 'applications' / 'org.example.App.desktop'
        app.parent.mkdir(parents=True, exist_ok=True)
        app.write_text('[Desktop Entry]\nType=Application\nName=App\nExec=true\n')
        env = patch.dict(os.environ, {
            'XDG_DATA_HOME': str(self.home),
            'XDG_DATA_DIRS': str(root / 'empty'),
            'XDG_CURRENT_DESKTOP': 'Hyprland',
            'AI_MIRROR_GIO': '/fixture/bin/gio',
        })
        env.start()
        self.addCleanup(env.stop)
        self.gen = grant()['generation']

    def test_desktop_id_returns_new_window_candidates_unverified(self):
        snapshots = iter([
            [{'address': '0x1', 'class': 'foot', 'title': 'old'}],
            [{'address': '0x1', 'class': 'foot', 'title': 'old'}],
            [{'address': '0x1', 'class': 'foot', 'title': 'old'},
             {'address': '0x2', 'class': 'app', 'title': 'App'}],
        ])
        last = []

        def fake_windows(timeout=10):
            nonlocal last
            last = next(snapshots, last)
            return list(last)

        launcher = SimpleNamespace(wait=Mock(return_value=0))
        with patch.object(api, '_spawn', return_value=launcher), \
                patch.object(host, 'windows', side_effect=fake_windows):
            result = api.run('launch', {'desktop_id': 'org.example.App.desktop',
                                        'generation': self.gen, 'timeout': 0.5}, by='agent')
        self.assertTrue(result['ok'])
        self.assertIs(result['verified'], False)
        self.assertEqual(result['activation'], 'sent')
        self.assertNotIn('window', result)
        self.assertEqual(result['candidates'], [{'address': '0x2', 'class': 'app', 'title': 'App'}])

    def test_desktop_id_no_new_windows_gives_empty_candidates(self):
        launcher = SimpleNamespace(wait=Mock(return_value=0))
        with patch.object(api, '_spawn', return_value=launcher), \
                patch.object(host, 'windows', return_value=[{'address': '0x1', 'class': 'foot', 'title': 'old'}]):
            result = api.run('launch', {'desktop_id': 'org.example.App.desktop',
                                        'generation': self.gen, 'timeout': 0}, by='agent')
        self.assertIs(result['verified'], False)
        self.assertEqual(result['candidates'], [])


class InputFixesTests(Base):
    def test_pause_encoding_and_limits(self):
        self.assertEqual(aim_input.encode([{'type': 'pause', 'ms': 0}]), ['W 0'])
        self.assertEqual(aim_input.encode([{'type': 'pause', 'ms': 250}]), ['W 250'])
        self.assertEqual(aim_input.encode([{'type': 'pause', 'ms': 2000}]), ['W 2000'])
        self.assertEqual(
            aim_input.encode([{'type': 'pause', 'ms': 2000}, {'type': 'pause', 'ms': 2000},
                              {'type': 'pause', 'ms': 1000}]),
            ['W 2000', 'W 2000', 'W 1000'],
        )
        for bad in (
            [{'type': 'pause'}],
            [{'type': 'pause', 'ms': -1}],
            [{'type': 'pause', 'ms': 2001}],
            [{'type': 'pause', 'ms': True}],
            [{'type': 'pause', 'ms': '100'}],
            [{'type': 'pause', 'ms': 2000}, {'type': 'pause', 'ms': 2000}, {'type': 'pause', 'ms': 1001}],
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                aim_input.encode(bad)
        mcp.validate('input', {'generation': 1, 'actions': [{'type': 'pause', 'ms': 100}]})

    def test_pause_timing_and_never_sent_to_helper(self):
        gen = grant()['generation']
        helper = FakeHelper()
        started = time.monotonic()
        result = control.run_batch(['K 30 1', 'W 120', 'K 30 0'], gen, helper=helper)
        elapsed = time.monotonic() - started
        self.assertTrue(result['ok'])
        self.assertEqual(helper.sent, ['K 30 1', 'K 30 0'])
        self.assertGreaterEqual(elapsed, 0.10)

    def test_pause_interrupted_by_cancel(self):
        gen = grant()['generation']
        helper = FakeHelper()
        cancel = mcp.Cancellation()
        self.addCleanup(cancel.close)
        timer = threading.Timer(0.06, cancel.set)
        timer.start()
        self.addCleanup(timer.cancel)
        started = time.monotonic()
        with self.assertRaises(control.MirrorError) as caught:
            control.run_batch(['K 30 1', 'W 1500', 'K 30 0'], gen, helper=helper, cancel=cancel)
        elapsed = time.monotonic() - started
        self.assertEqual(caught.exception.code, 'cancelled')
        self.assertLess(elapsed, 0.6)
        self.assertNotIn('K 30 0', helper.sent)

    def test_pause_interrupted_by_sigusr1_abort(self):
        gen = grant()['generation']
        helper = FakeHelper()
        timer = threading.Timer(0.06, helper.abort)
        timer.start()
        self.addCleanup(timer.cancel)
        started = time.monotonic()
        with self.assertRaises(control.MirrorError) as caught:
            control.run_batch(['K 30 1', 'W 1500', 'K 30 0'], gen, helper=helper)
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 0.6)
        self.assertNotIn('K 30 0', helper.sent)
        self.assertIn(caught.exception.code, ('unavailable', 'stale_generation'))

    def test_multiline_type_counts_as_one_and_mixed_over_64_refused(self):
        thirty_three_lines = '\n'.join(f'line {i}' for i in range(33))
        encoded = aim_input.encode([{'type': 'type', 'text': thirty_three_lines}])
        self.assertEqual(len(encoded), 65)  # 33 T lines + 32 Enter lines

        # 1 type (counts as 1) + 9 triple-clicks (9 * 7 = 63) = 64 -> accepted
        at_limit = [{'type': 'type', 'text': thirty_three_lines}] + [
            {'type': 'click', 'x': 10, 'y': 10, 'count': 3} for _ in range(9)
        ]
        aim_input.encode(at_limit)

        # Adding one move pushes counted lines to 65 > 64 -> refused
        with self.assertRaises(ValueError):
            aim_input.encode(at_limit + [{'type': 'move', 'x': 1, 'y': 1}])

    def test_stepped_drag_emits_ten_interpolated_moves(self):
        lines = aim_input.encode([{'type': 'drag', 'x': 100, 'y': 200, 'to_x': 200, 'to_y': 300}])
        self.assertEqual(lines[0], 'M 100 200')
        self.assertEqual(lines[1], 'B 272 1')
        self.assertEqual(lines[-1], 'B 272 0')
        moves = lines[2:-1]
        self.assertEqual(len(moves), 10)
        self.assertEqual(moves[0], 'M 110 210')
        self.assertEqual(moves[-1], 'M 200 300')
        self.assertTrue(all(m.startswith('M ') for m in moves))


class ZoomAndFromFrameTests(Base):
    def test_small_region_zooms_above_one_and_from_frame_round_trips(self):
        root = Path(os.environ['XDG_RUNTIME_DIR'])
        dest = root / 'zoom.png'
        grim_cmds = []

        def fake_run(cmd, **kw):
            grim_cmds.append(cmd)
            self.assertEqual(cmd[-1], '-')
            return SimpleNamespace(returncode=0, stdout=_png_bytes(1280, 960), stderr='')

        with patch.object(host, 'windows', return_value=[]), \
                patch.object(host, 'visible_workspaces', return_value={'1'}), \
                patch.object(host, 'check_display', return_value=None), \
                patch.object(subprocess, 'run', side_effect=fake_run):
            result = control.screenshot(dest, region=[100, 200, 320, 240], max_size=1280)

        self.assertEqual(result['scale'], 4.0)
        self.assertIn('-s', grim_cmds[0])
        self.assertEqual(grim_cmds[0][grim_cmds[0].index('-s') + 1], '4.0')

        with patch.dict(mcp.FRAMES, {'fz': result}, clear=True):
            mapped = mcp.from_frame({
                'frame': 'fz',
                'actions': [
                    {'type': 'click', 'x': 0, 'y': 0},
                    {'type': 'click', 'x': 640, 'y': 480},
                    {'type': 'click', 'x': 1279, 'y': 959},
                ],
            })
        self.assertEqual(mapped['actions'][0], {'type': 'click', 'x': 100, 'y': 200})
        self.assertEqual(mapped['actions'][1], {'type': 'click', 'x': 260, 'y': 320})
        self.assertEqual(mapped['actions'][2], {'type': 'click', 'x': 419, 'y': 439})

    def test_large_region_does_not_upscale(self):
        root = Path(os.environ['XDG_RUNTIME_DIR'])
        dest = root / 'nozoom.png'

        def fake_run(cmd, **kw):
            self.assertEqual(cmd[-1], '-')
            return SimpleNamespace(returncode=0, stdout=_png_bytes(1000, 500), stderr='')

        with patch.object(host, 'windows', return_value=[]), \
                patch.object(host, 'visible_workspaces', return_value={'1'}), \
                patch.object(host, 'check_display', return_value=None), \
                patch.object(subprocess, 'run', side_effect=fake_run):
            result = control.screenshot(dest, region=[0, 0, 1000, 500], max_size=1280)
        self.assertEqual(result['scale'], 1.0)


class ClipboardReadTests(Base):
    def _probe(self, stdout='', returncode=0, stderr=''):
        return SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)

    def _fake_popen(self, payload: bytes, returncode=0, stderr=b''):
        def pipe(content):
            read, write = os.pipe()
            os.write(write, content)
            os.close(write)
            file = os.fdopen(read, 'rb')
            self.addCleanup(file.close)
            return file
        proc = SimpleNamespace(
            stdout=pipe(payload),
            stderr=pipe(stderr),
            _code=returncode,
            killed=False,
        )
        proc.kill = lambda: setattr(proc, 'killed', True)
        proc.wait = lambda timeout=None: proc._code
        proc.poll = lambda: proc._code
        return proc

    def test_password_manager_hint_raises_sensitive_with_or_without_text(self):
        for offered in (
            'text/plain;charset=utf-8\nx-kde-passwordManagerHint\n',
            'x-kde-passwordManagerHint\n',
        ):
            with self.subTest(offered=offered):
                with patch.object(subprocess, 'run', return_value=self._probe(offered)), \
                        patch.object(subprocess, 'Popen') as popen, \
                        self.assertRaises(control.MirrorError) as caught:
                    api.run('clipboard', {'action': 'read'})
                self.assertEqual(caught.exception.code, 'sensitive')
                popen.assert_not_called()

    def test_probe_failure_raises_unavailable(self):
        with patch.object(subprocess, 'run', return_value=self._probe(returncode=1, stderr='compositor gone')), \
                self.assertRaises(control.MirrorError) as caught:
            api.run('clipboard', {'action': 'read'})
        self.assertEqual(caught.exception.code, 'unavailable')

        with patch.object(subprocess, 'run', side_effect=FileNotFoundError('wl-paste')), \
                self.assertRaises(control.MirrorError) as caught:
            api.run('clipboard', {'action': 'read'})
        self.assertEqual(caught.exception.code, 'unavailable')

    def test_no_text_type_returns_none(self):
        with patch.object(subprocess, 'run', return_value=self._probe('image/png\napplication/octet-stream\n')), \
                patch.object(subprocess, 'Popen') as popen:
            result = api.run('clipboard', {'action': 'read'})
        self.assertEqual(result, {'text': '', 'type': 'none'})
        popen.assert_not_called()

    def test_type_preference(self):
        cases = (
            ('text/html\ntext/plain\ntext/plain;charset=utf-8\n', 'text/plain;charset=utf-8'),
            ('text/html\ntext/plain\n', 'text/plain'),
            ('image/png\ntext/html\ntext/uri-list\n', 'text/html'),
        )
        for offered, expected in cases:
            with self.subTest(expected=expected):
                with patch.object(subprocess, 'run', return_value=self._probe(offered)), \
                        patch.object(subprocess, 'Popen', return_value=self._fake_popen(b'hello')) as popen:
                    result = api.run('clipboard', {'action': 'read'})
                self.assertEqual(result, {'text': 'hello', 'truncated': False, 'type': expected})
                cmd = popen.call_args.args[0]
                self.assertEqual(cmd, ['wl-paste', '--no-newline', '--type', expected])
                kw = popen.call_args.kwargs
                self.assertEqual(kw['stdin'], subprocess.DEVNULL)
                self.assertEqual(kw['stdout'], subprocess.PIPE)
                self.assertEqual(kw['stderr'], subprocess.PIPE)

    def test_oversized_payload_kills_and_reaps_child(self):
        real_popen = subprocess.Popen
        spawned = []

        def fake_popen(cmd, **kw):
            proc = real_popen(
                [sys.executable, '-c',
                 'import sys, time; sys.stdout.buffer.write(b"x" * 200000); sys.stdout.buffer.flush(); time.sleep(10)'],
                stdin=kw['stdin'], stdout=kw['stdout'], stderr=kw['stderr'],
            )
            spawned.append(proc)
            return proc

        with patch.object(subprocess, 'run', return_value=self._probe('text/plain;charset=utf-8\n')), \
                patch.object(subprocess, 'Popen', side_effect=fake_popen):
            result = api.run('clipboard', {'action': 'read'})
        self.assertEqual(len(result['text']), 65536)
        self.assertTrue(result['truncated'])
        self.assertEqual(result['type'], 'text/plain;charset=utf-8')
        self.assertEqual(len(spawned), 1)
        self.assertIsNotNone(spawned[0].poll())

    def _read(self, probes, popen):
        with patch.object(subprocess, 'run', side_effect=[self._probe(types) for types in probes]), \
                patch.object(subprocess, 'Popen', popen):
            return api.run('clipboard', {'action': 'read'})

    def test_a_clipboard_that_turns_sensitive_during_the_read_is_dropped(self):
        with self.assertRaises(control.MirrorError) as caught:
            self._read(['text/plain\n', 'text/plain\nx-kde-passwordManagerHint\n'],
                       lambda *a, **k: self._fake_popen(b'hunter2'))
        self.assertEqual(caught.exception.code, 'sensitive')
        self.assertNotIn('hunter2', str(caught.exception))

    def test_a_clipboard_that_changes_during_the_read_is_dropped(self):
        for after in ('text/html\ntext/plain\n', 'image/png\n', ''):
            with self.subTest(after), self.assertRaises(control.MirrorError) as caught:
                self._read(['text/plain\n', after], lambda *a, **k: self._fake_popen(b'hunter2'))
            self.assertEqual(caught.exception.code, 'unavailable')
            self.assertIn('changed during the read', str(caught.exception))

    def _child(self, code):
        """A Popen that runs `code` in place of wl-paste, with the caller's own pipes."""
        real, self.children = subprocess.Popen, []

        def popen(cmd, **kw):
            self.assertEqual((kw['stdin'], kw['stdout'], kw['stderr']),
                             (subprocess.DEVNULL, subprocess.PIPE, subprocess.PIPE))
            child = real([sys.executable, '-c', 'import os, time\n' + code], **kw)
            self.children.append(child)
            self.addCleanup(lambda: child.poll() is None and (child.kill(), child.wait()))
            return child
        return popen

    def _within(self, seconds, call):
        """Run `call` on a thread, so a read that blocks fails the test instead of hanging it."""
        done = []

        def run():
            try:
                done.append(call())
            except Exception as exc:
                done.append(exc)
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        thread.join(seconds)
        if not done:
            for child in self.children:
                child.kill()
            thread.join(5)
            self.fail('the clipboard read blocked')
        return done[0]

    def test_a_stalled_owner_ends_at_the_deadline(self):
        for stall in ('time.sleep(60)', 'os.write(1, b"part"); time.sleep(60)',
                      'os.close(1); os.close(2); time.sleep(60)'):
            with self.subTest(stall), patch.object(api, 'CLIPBOARD_SECONDS', 0.5, create=True):
                popen = self._child(stall)
                result = self._within(4, lambda: self._read(['text/plain\n'] * 2, popen))
                self.assertEqual(getattr(result, 'code', result), 'unavailable')
                self.assertIsNotNone(self.children[0].returncode)

    def test_a_noisy_stderr_does_not_block_the_read(self):
        popen = self._child('os.write(2, b"e" * 300000); os.write(1, b"hello")')
        result = self._within(8, lambda: self._read(['text/plain\n'] * 2, popen))
        self.assertEqual(result, {'text': 'hello', 'truncated': False, 'type': 'text/plain'})

    def test_read_nonzero_exit_handling(self):
        with patch.object(subprocess, 'run', return_value=self._probe('text/plain\n')), \
                patch.object(subprocess, 'Popen',
                             return_value=self._fake_popen(b'', returncode=1, stderr=b'Nothing is copied\n')):
            result = api.run('clipboard', {'action': 'read'})
        self.assertEqual(result, {'text': '', 'type': 'none'})

        with patch.object(subprocess, 'run', return_value=self._probe('text/plain\n')), \
                patch.object(subprocess, 'Popen',
                             return_value=self._fake_popen(b'', returncode=1, stderr=b'protocol error\n')), \
                self.assertRaises(control.MirrorError) as caught:
            api.run('clipboard', {'action': 'read'})
        self.assertEqual(caught.exception.code, 'unavailable')


if __name__ == '__main__':
    unittest.main()
