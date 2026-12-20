import os
from unittest.mock import Mock, patch

from test_capture_password import decode_png_rgb, make_ppm
from test_invariants import Base, grant
from test_image import raw_capture
from ai_mirror import a11y, control, events, host, image, mask, mcp, ocr


class Masking(Base):
    def setUp(self):
        super().setUp()
        self.private = dict(address='0xa', private='password', workspace='1', at=[-76, 4],
                            size=[4, 4], floating=False, pinned=False, fullscreen=0)
        self.rows = [self.private]
        self.password = self.enterContext(patch.object(mask, 'password_boxes', return_value=([], 'none')))
        self.dest = control.root() / 'masked.png'
        self.ppm = b'P6\n320 80\n255\n' + b'\xff' * (320*80*3)
        self.read_state = control.read_state
        self.held = events.held
        self.rec = events.Recorder()
        self.rec.clear(1)
        for obj, fields in [(host, dict(windows=self.rows, visible_workspaces={'1'}, check_display=None,
                                        focused_address='0xb', cursor_position=(0, 0))),
                            (control, dict(read_state={'generation': 1})),
                            (events, dict(caught_up=True, held=True))]:
            for name, value in fields.items():
                self.enterContext(patch.object(obj, name, return_value=value))
        self.enterContext(patch.multiple(events, RUNNING=True, RECORDER=self.rec, SOCKET=object()))
        self.enterContext(patch.object(control.subprocess, 'Popen', side_effect=self.pipe))
        self.enterContext(patch.object(control.guard, 'check', side_effect=self.check_seam))
        self.during = lambda: None
        self.enterContext(patch.object(control.subprocess, 'run', side_effect=self.run_tool))

    def check_seam(self, seam, stub):
        if stub != 'control._grim_stdout':
            raise control.guard.Blocked(seam)

    def pipe(self, argv, **kwargs):
        self.assertIs(kwargs['stdout'], control.subprocess.PIPE)
        proc = Mock(returncode=0)
        proc.communicate.return_value = (self.run_tool(argv).stdout, None)
        return proc

    def run_tool(self, argv, **kwargs):
        if argv[0] == 'grim':
            self.assertEqual(argv[-3:], ['-t', 'ppm', '-'])
            self.assertFalse(self.dest.exists())
            self.during()
            return Mock(returncode=0, stdout=self.ppm)
        self.ocr_input = kwargs['input']
        self.assertNotEqual(self.ocr_input, self.ppm)
        return Mock(returncode=0, stdout=b'header\n5\t1\t1\t1\t1\t1\t16\t16\t8\t8\t95\tSecret')

    def capture(self, **kwargs):
        return control.screenshot(self.dest, region=[-80, 0, 80, 20], max_size=320, **kwargs)

    def refused(self, **kwargs):
        with self.assertRaisesRegex(control.MirrorError, 'sensitive'):
            self.capture(**kwargs)
        self.assertFalse(self.dest.exists())

    def test_unsafe(self):
        for key, value in [('floating', True), ('pinned', True), ('fullscreen', 1), ('at', None), ('size', [0, 4])]:
            with self.subTest(key=key), patch.dict(self.private, {key: value}):
                self.refused()
        for obj, name, value in [(host, 'focused_address', '0xa'), (host, 'cursor_position', (-75, 5)),
                                 (events, 'held', False), (events, 'caught_up', False)]:
            with self.subTest(name=name), patch.object(obj, name, return_value=value):
                self.refused()
        with patch.object(events, 'RUNNING', False):
            self.refused()
        self.refused(mask_private=False)

    def test_events(self):
        for name in ('openwindow closewindow movewindow movewindowv2 changefloatingmode fullscreen activewindow '
                     'activewindowv2 workspace workspacev2 focusedmon focusedmonv2 monitoradded monitoraddedv2 '
                     'monitorremoved monitorremovedv2 openlayer gap').split():
            with self.subTest(name=name):
                self.during = Mock(side_effect=lambda: self.rec.add(name, 'unknown'))
                self.refused()
                self.during.assert_called_once()

    def test_races(self):
        for change in (lambda: self.private.update(at=[-75, 4]), lambda: self.rec.clear(1),
                       lambda: setattr(events.held, 'return_value', False),
                       lambda: setattr(events.caught_up, 'return_value', False)):
            with self.subTest(change=change):
                self.during = Mock(side_effect=change)
                self.refused()
                self.during.assert_called_once()
                events.held.return_value = events.caught_up.return_value = True

    def test_quiet_grant_and_resume(self):
        self.rec.clear(None)
        server = {'pid': os.getpid(), 'start': control.proc_start(os.getpid())}
        with patch.object(control, 'SERVER', server), patch.object(control, 'read_state', self.read_state), \
             patch.object(events, 'held', self.held), patch.object(events, 'CONNECTED', True), \
             patch.object(host, 'layers', return_value=[]):
            original = grant()
            self.assertTrue(self.capture(capture_watch=mcp.watch_capture)['masked'])
            self.dest.unlink()
            paused = control.set_owner('handoff', 'agent')
            resumed = control.resume_handoff(paused['handoff']['id'])
            self.assertGreater(resumed['generation'], original['generation'])
            self.assertTrue(self.capture(capture_watch=mcp.watch_capture)['masked'])

    def test_generation_changes_during_quiet_capture(self):
        self.rec.clear(None)
        self.during = lambda: setattr(control.read_state, 'return_value', {'generation': 3})
        self.refused()

    def test_socket_replaced_during_quiet_capture(self):
        self.rec.clear(None)
        self.during = lambda: setattr(events, 'SOCKET', object())
        self.refused()

    def test_ring_overflow(self):
        def overflow():
            for _ in range(events.SIZE + 1):
                self.rec.add('custom', 'safe')
        self.during = overflow
        self.refused()

    def test_slow(self):
        with patch.object(control.time, 'monotonic', side_effect=[0, .401]):
            self.refused()

    def test_unmarked_portrait_capture_masks_private_window(self):
        self.ppm = make_ppm(1440, 2560, (255, 255, 255))
        monitor = dict(name='portrait', x=-80, y=0, w=1440, h=2560)
        with patch.object(host, 'monitor', return_value=monitor):
            result = control.screenshot(self.dest, output='portrait', max_size=3840)

        self.assertEqual((result['width'], result['height']), (1440, 2560))
        self.assertEqual(result['masked'], [{'class': '<withheld>', 'box': [-76, 4, 4, 4]}])
        _, _, pixels = decode_png_rgb(self.dest.read_bytes())
        start = (2 * 1440 + 1) * 3
        self.assertEqual(pixels[start:start + 30], b'\xff' * 3 + b'\0' * 24 + b'\xff' * 3)

    def test_masked_pixels_and_marks(self):
        self.rows.append(dict(address='0xb', workspace='1', at=[-80, 0], size=[80, 20]))
        self.password.return_value = ([(-50, 2, 2, 2)], 'hidden')
        mark = dict(box=[-76, 4, 3, 3], address='0xb', name='Secret')
        with patch.object(a11y, 'interactive_in', return_value=[mark, dict(mark, box=[-50, 2, 2, 2])]), patch.object(host, 'layers', return_value=[]), \
             patch.object(host, 'window_at', return_value=('0xb', None)), patch.object(ocr, '_tesseract', return_value=['ocr']):
            watch = Mock()
            result = self.capture(marks='ocr', capture_watch=watch)
        watch.return_value.assert_called_with(False)
        self.assertEqual(result['marks'], {})
        self.assertEqual(result['masked'][0]['class'], '<withheld>')
        expected = image.fill(image.read_ppm(self.ppm), [8, 8, 32, 32])
        self.assertEqual(result['password_fields'], 'hidden')
        expected = image.fill(expected, [120, 8, 8, 8])
        self.assertEqual(image.read_ppm(self.ocr_input), expected)
        self.assertEqual(self.dest.read_bytes(), image.to_png(expected))

    def test_paint_ppm_block_rounds_outward_for_off_grid_pixel(self):
        ppm = make_ppm(12, 12, (200, 150, 100))
        rect = (100, 200, 12, 12)
        # One-pixel box at relative (5, 7) with block=3 -> rounds outward to [3, 6) x [6, 9).
        painted = mask.paint_ppm(ppm, [(105, 207, 1, 1)], rect, block=3)
        w, h, _maxval, offset = mask.parse_ppm(painted)
        pixels = painted[offset:]
        for y in range(h):
            for x in range(w):
                idx = (y * w + x) * 3
                rgb = (pixels[idx], pixels[idx + 1], pixels[idx + 2])
                if 3 <= x < 6 and 6 <= y < 9:
                    self.assertEqual(rgb, (0, 0, 0), f'expected black at ({x}, {y})')
                else:
                    self.assertEqual(rgb, (200, 150, 100), f'unexpected black at ({x}, {y})')

    def test_masked_budget_covers_raw_attempt_and_fallback(self):
        from test_capture_password import FakeGrimProcess

        self.private = dict(address='0xa', private='password', workspace='1', at=[10, 10],
                            size=[10, 10], floating=False, pinned=False, fullscreen=0)
        self.rows[:] = [self.private]
        monitors = [{'id': 1, 'name': 'DP-1', 'x': 0, 'y': 0, 'w': 640, 'h': 480, 'scale': 1}]
        now = [0.0]

        def raw(*a, **kw):
            now[0] = .3
            return FakeGrimProcess(make_ppm(320, 240))

        def legacy_done(timeout):
            self.assertLessEqual(timeout, .1 + 1e-9)
            now[0] = .6
            return make_ppm(320, 240), b''
        legacy = Mock(returncode=0)
        legacy.communicate.side_effect = legacy_done
        # The raw attempt is timely (0.3 s) but has the wrong size; the fallback may not start a new 0.4 s budget.
        with patch.object(host, 'monitors', return_value=monitors), \
                raw_capture(raw), \
                patch.object(control.time, 'monotonic', side_effect=lambda: now[0]), \
                patch.object(control, '_grim_stdout', return_value=legacy):
            with self.assertRaisesRegex(control.MirrorError, 'sensitive'):
                control.screenshot(self.dest, region=[0, 0, 640, 480], max_size=320)
        self.assertFalse(self.dest.exists())

    def test_downscaled_masked_capture_times_out_at_0_4s(self):
        from test_capture_password import FakeGrimProcess

        self.private = dict(address='0xa', private='password', workspace='1', at=[10, 10],
                            size=[10, 10], floating=False, pinned=False, fullscreen=0)
        self.rows[:] = [self.private]
        monitors = [{'id': 1, 'name': 'DP-1', 'x': 0, 'y': 0, 'w': 640, 'h': 480, 'scale': 1}]
        with patch.object(host, 'monitors', return_value=monitors), \
                raw_capture(lambda *a, **kw: FakeGrimProcess(make_ppm(640, 480))), \
                patch.object(control.time, 'monotonic', side_effect=[0.0, 0.401]):
            with self.assertRaisesRegex(control.MirrorError, 'sensitive'):
                control.screenshot(self.dest, region=[0, 0, 640, 480], max_size=320)
        self.assertFalse(self.dest.exists())
