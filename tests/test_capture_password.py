"""Password fields are blacked out in screenshots, comparison captures and OCR (#144).

Uses synthetic non-black PPM/PNG frames and fake AT-SPI nodes; never runs real grim,
real tesseract, or the real accessibility bus.
"""
import base64
import json
import os
import struct
import subprocess
import threading
import zlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from test_image import raw_capture
from test_invariants import Base
from test_a11y_password import FakeAccessible, FakeAtspi, FakeComponent
from test_capture_comparison import ME
from test_window_capture import win

from ai_mirror import a11y, api, control, host, mask, mcp, ocr


NON_BLACK = (180, 200, 220)


class WindowOnlyComponent(FakeComponent):
    """Reports distinct WINDOW vs SCREEN extents, so tests catch wrong CoordType."""

    def __init__(self, window_bounds=None, screen_bounds=(9999, 9999, 5, 5)):
        super().__init__(bounds=screen_bounds)
        self._window_bounds = window_bounds
        self.coord_types = []

    def get_extents(self, coord_type):
        self.coord_types.append(coord_type)
        bounds = self._window_bounds if coord_type == FakeAtspi.CoordType.WINDOW else self._bounds
        if bounds is None:
            return None
        x, y, w, h = bounds
        return SimpleNamespace(x=x, y=y, width=w, height=h)


class PidAccessible(FakeAccessible):
    """FakeAccessible with an optional AT-SPI process id and custom component."""

    def __init__(self, role, name='', *, pid=None, component=None, **kwargs):
        super().__init__(role, name, **kwargs)
        self._pid = pid
        if component is not None:
            self._component = component

    def get_process_id(self):
        return self._pid if self._pid is not None else -1


def make_ppm(width: int, height: int, rgb: tuple[int, int, int] = NON_BLACK) -> bytes:
    pixel = bytes(rgb)
    return f'P6\n{width} {height}\n255\n'.encode('ascii') + pixel * (width * height)


def decode_png_rgb(data: bytes) -> tuple[int, int, bytes]:
    """Verify PNG signature, chunk CRCs, IHDR/IDAT/IEND structure and decode 8-bit RGB."""
    assert data[:8] == b'\x89PNG\r\n\x1a\n', 'bad PNG signature'
    pos = 8
    ihdr = None
    idat = bytearray()
    seen_iend = False
    while pos < len(data):
        length = struct.unpack('>I', data[pos:pos + 4])[0]
        kind = data[pos + 4:pos + 8]
        payload = data[pos + 8:pos + 8 + length]
        crc_actual = struct.unpack('>I', data[pos + 8 + length:pos + 12 + length])[0]
        crc_expect = zlib.crc32(kind + payload) & 0xffffffff
        assert crc_actual == crc_expect, f'bad CRC for {kind!r}'
        pos += 12 + length
        if kind == b'IHDR':
            ihdr = struct.unpack('>IIBBBBB', payload)
        elif kind == b'IDAT':
            idat.extend(payload)
        elif kind == b'IEND':
            seen_iend = True
            break
    assert ihdr is not None and seen_iend and pos == len(data)
    width, height, bit_depth, color_type, compression, flt, interlace = ihdr
    assert (bit_depth, color_type, compression, flt, interlace) == (8, 2, 0, 0, 0)
    raw = zlib.decompress(bytes(idat))
    stride = width * 3
    assert len(raw) == height * (stride + 1)
    pixels = bytearray(height * stride)
    for y in range(height):
        row_start = y * (stride + 1)
        assert raw[row_start] == 0, 'expected PNG filter 0'
        pixels[y * stride:(y + 1) * stride] = raw[row_start + 1:row_start + 1 + stride]
    return width, height, bytes(pixels)


def rgb_at(pixels: bytes, width: int, x: int, y: int) -> tuple[int, int, int]:
    idx = (y * width + x) * 3
    return pixels[idx], pixels[idx + 1], pixels[idx + 2]


def ppm_pixels(data: bytes) -> tuple[int, int, bytes]:
    assert data.startswith(b'P6\n')
    header_end = data.index(b'\n255\n') + len(b'\n255\n')
    dims = data[3:data.index(b'\n', 3)].split()
    width, height = int(dims[0]), int(dims[1])
    pixels = data[header_end:]
    assert len(pixels) == width * height * 3
    return width, height, pixels


class FakeGrimProcess:
    """Fake grim yielding its PPM over a real pipe."""

    def __init__(self, payload: bytes, returncode: int = 0):
        r_fd, w_fd = os.pipe()
        self.stdout = os.fdopen(r_fd, 'rb')
        self._returncode = returncode
        self._done = False

        def feed():
            try:
                view = memoryview(payload)
                while view:
                    written = os.write(w_fd, view)
                    view = view[written:]
            except OSError:
                pass
            finally:
                os.close(w_fd)

        self._writer = threading.Thread(target=feed, daemon=True)
        self._writer.start()

    def poll(self):
        return self._returncode if self._done else None

    def wait(self, timeout=None):
        self._writer.join(timeout=timeout)
        self._done = True
        return self._returncode

    def kill(self):
        self._done = True


class CapturePasswordTests(Base):
    def setUp(self):
        super().setUp()
        self.addCleanup(setattr, mcp, 'COMPARISON', None)
        mcp.COMPARISON = None
        self.win_row = win('0xa', at=(100, 50), size=(200, 120), pid=4242, title='Sign in',
                           **{'class': 'firefox'})
        self.windows = [self.win_row]
        self.visible = {'1'}
        self.monitors = [{'id': 1, 'name': 'DP-1', 'x': 0, 'y': 0, 'w': 640, 'h': 480, 'scale': 1, 'focused': True}]
        self.pw_comp = WindowOnlyComponent(window_bounds=(20, 30, 80, 20))
        self.pw_node = PidAccessible('password text', 'Password', component=self.pw_comp)
        self.frame = PidAccessible('frame', 'Sign in', pid=4242, children=[self.pw_node])
        self.app = PidAccessible('application', 'Firefox', pid=4242, children=[self.frame])
        self.atspi = FakeAtspi([self.app])
        self.bus = {'IsEnabled': True, 'ScreenReaderEnabled': True}
        self.state = {
            'owner': 'agent', 'held_by': ME, 'generation': 1,
            'instance': os.environ[host.SIG],
            'idle_deadline': control.monotonic() + control.IDLE_LIMIT,
        }
        for obj, name, value in (
            (a11y, '_atspi', lambda: self.atspi),
            (host, 'windows', lambda **kw: list(self.windows)),
            (host, '_live_instances', lambda timeout: {os.environ[host.SIG]: {
                'wl_socket': os.environ.get('WAYLAND_DISPLAY') or 'wayland-0'}}),
            (host, 'visible_workspaces', lambda: set(self.visible)),
            (host, 'monitors', lambda: list(self.monitors)),
            (host, 'monitor', lambda name=None: self.monitors[0]),
        ):
            p = patch.object(obj, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = patch.dict(mcp.FRAMES, {}, clear=True)
        p.start()
        self.addCleanup(p.stop)

    def _set_no_password(self):
        entry = PidAccessible('entry', 'Username', component=WindowOnlyComponent(window_bounds=(20, 30, 80, 20)))
        self.frame = PidAccessible('frame', 'Sign in', pid=4242, children=[entry])
        self.app = PidAccessible('application', 'Firefox', pid=4242, children=[self.frame])
        self.atspi = FakeAtspi([self.app])

    def _set_bus_off(self):
        self.bus = {'IsEnabled': False, 'ScreenReaderEnabled': False}
        self.bus_writes.clear()

    def _fake_grim_run(self, width=200, height=120, on_call=None):
        calls = []

        def run(argv, **kwargs):
            self.assertEqual(argv[0], 'grim')
            calls.append(argv)
            if on_call:
                on_call(argv)
            if '-t' in argv and 'ppm' in argv:
                return subprocess.CompletedProcess(argv, 0, stdout=make_ppm(width, height), stderr=b'')
            self.assertEqual(argv[-1], '-')
            return subprocess.CompletedProcess(argv, 0, stdout=mask.ppm_to_png(make_ppm(width, height)), stderr='')

        return calls, run

    def test_painter_blacks_box_on_synthetic_ppm_and_writes_valid_png(self):
        from ai_mirror import mask

        ppm = make_ppm(100, 80)
        # Layout rect starts at (-50, 10) with size 200x160 -> image is 0.5x scale (100x80).
        rect = (-50, 10, 200, 160)
        box = (-30, 30, 40, 20)  # relative (20, 20, 40, 20) -> at 0.5x: pixels x in [10, 30), y in [10, 20)
        painted = mask.paint_ppm(ppm, [box], rect)
        w, h, pixels = ppm_pixels(painted)
        self.assertEqual((w, h), (100, 80))
        self.assertEqual(rgb_at(pixels, w, 10, 10), (0, 0, 0))
        self.assertEqual(rgb_at(pixels, w, 29, 19), (0, 0, 0))
        self.assertEqual(rgb_at(pixels, w, 9, 10), NON_BLACK)
        self.assertEqual(rgb_at(pixels, w, 30, 19), NON_BLACK)
        self.assertEqual(rgb_at(pixels, w, 0, 0), NON_BLACK)

        png_bytes = mask.ppm_to_png(painted)
        self.assertEqual(png_bytes[:16], b'\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR')
        pw, ph, png_pixels = decode_png_rgb(png_bytes)
        self.assertEqual((pw, ph), (100, 80))
        self.assertEqual(rgb_at(png_pixels, pw, 15, 15), (0, 0, 0))
        self.assertEqual(rgb_at(png_pixels, pw, 50, 50), NON_BLACK)

    def test_password_boxes_uses_window_relative_extents_and_budget(self):
        from ai_mirror import mask

        boxes, status = mask.password_boxes((0, 0, 640, 480))
        self.assertEqual(status, 'hidden')
        # Window at (100, 50) + window-relative (20, 30, 80, 20) = (120, 80, 80, 20)
        self.assertEqual(boxes, [(120, 80, 80, 20)])
        self.assertEqual(self.pw_comp.coord_types, [FakeAtspi.CoordType.WINDOW])

        # Unplaceable box (negative/missing extents) -> not_checked, never guessed.
        self.pw_comp._window_bounds = (-1, -1, 80, 20)
        boxes, status = mask.password_boxes((0, 0, 640, 480))
        self.assertEqual(status, 'not_checked')
        self.assertEqual(boxes, [])

        # Node budget exceeded (> 2000 nodes) -> not_checked.
        many = [PidAccessible('label', f'n{i}') for i in range(2005)]
        self.frame = PidAccessible('frame', 'Sign in', pid=4242, children=many)
        self.app = PidAccessible('application', 'Firefox', pid=4242, children=[self.frame])
        self.atspi = FakeAtspi([self.app])
        _, status = mask.password_boxes((0, 0, 640, 480))
        self.assertEqual(status, 'not_checked')

        # Time budget exceeded (> 150 ms) -> not_checked.
        self.frame = PidAccessible('frame', 'Sign in', pid=4242, children=[PidAccessible('label', 'x')])
        self.app = PidAccessible('application', 'Firefox', pid=4242, children=[self.frame])
        self.atspi = FakeAtspi([self.app])
        with patch.object(mask.time, 'monotonic', side_effect=[1.0, 1.2]):
            _, status = mask.password_boxes((0, 0, 640, 480))
        self.assertEqual(status, 'not_checked')

        # Non-showing password node is ignored; unmatched background app without passwords stays none.
        hidden_pw = PidAccessible('password text', 'Hidden', states=('enabled',),
                                  component=WindowOnlyComponent(window_bounds=(20, 30, 80, 20)))
        self.frame = PidAccessible('frame', 'Sign in', pid=4242, children=[hidden_pw])
        self.app = PidAccessible('application', 'Firefox', pid=4242, children=[self.frame])
        bg_app = PidAccessible('application', 'quickshell', children=[
            PidAccessible('frame', 'Bar', children=[PidAccessible('label', '12:00')])
        ])
        self.atspi = FakeAtspi([bg_app, self.app])
        boxes, status = mask.password_boxes((0, 0, 640, 480))
        self.assertEqual((boxes, status), ([], 'none'))

        # Ambiguous match (two identical windows in rect) containing a password node -> not_checked.
        pw2 = PidAccessible('password text', 'Password',
                            component=WindowOnlyComponent(window_bounds=(20, 30, 80, 20)))
        self.frame = PidAccessible('frame', 'Sign in', pid=4242, children=[pw2])
        self.app = PidAccessible('application', 'Firefox', pid=4242, children=[self.frame])
        self.atspi = FakeAtspi([self.app])
        self.windows = [
            win('0xa', at=(100, 50), size=(200, 120), pid=4242, title='Sign in', **{'class': 'firefox'}),
            win('0xb', at=(320, 50), size=(200, 120), pid=4242, title='Sign in', **{'class': 'firefox'}),
        ]
        boxes, status = mask.password_boxes((0, 0, 640, 480))
        self.assertEqual((boxes, status), ([], 'not_checked'))

    def test_other_toolkits_keep_the_exact_box(self):
        for toolkit in (('gtk', '3.24.52'), ('Qt', '6.10'), ('Chromium', '143.0'), ('Gecko', '146.0')):
            with self.subTest(toolkit=toolkit):
                self.app.toolkit = toolkit
                self.assertEqual(mask.password_boxes((0, 0, 640, 480)), ([(120, 80, 80, 20)], 'hidden'))

    def test_gtk4_hides_the_whole_window(self):
        # Measured with zenity 4.24.1 (#176): the real field is 24 px right of and 32 px below this.
        self.win_row.update(at=[1100, 576], size=[361, 314])
        self.app.toolkit = ('GTK', '4.24.1')
        self.pw_comp._window_bounds = (100, 147, 168, 34)
        self.assertEqual(mask.password_boxes((0, 0, 2560, 1440)), ([(1100, 576, 361, 314)], 'hidden'))
        # Only the part inside the captured area, wherever the field is reported.
        self.assertEqual(mask.password_boxes((1000, 500, 200, 100)), ([(1100, 576, 100, 24)], 'hidden'))

        self.frame._children.append(PidAccessible('password text', 'Again', component=self.pw_comp))
        self.assertEqual(mask.password_boxes((0, 0, 2560, 1440)), ([(1100, 576, 361, 314)], 'hidden'))

    def test_an_unknown_toolkit_hides_the_whole_window(self):
        for toolkit in (('', ''), (None, None), ('GTK', '')):
            with self.subTest(toolkit=toolkit):
                self.app.toolkit = toolkit
                self.assertEqual(mask.password_boxes((0, 0, 640, 480)), ([(100, 50, 200, 120)], 'hidden'))

    def test_a_gtk4_field_outside_its_window_is_not_checked(self):
        # A popover can reach past the window, and Hyprland does not list it.
        self.app.toolkit = ('GTK', '4.24.1')
        for bounds in ((20, 110, 80, 20), (150, 30, 80, 20), (20, 130, 80, 20), (-1, -1, 80, 20), None):
            with self.subTest(bounds=bounds):
                self.pw_comp._window_bounds = bounds
                self.assertEqual(mask.password_boxes((0, 0, 640, 480)), ([(100, 50, 200, 120)], 'not_checked'))
        self.pw_node._component = None
        self.assertEqual(mask.password_boxes((0, 0, 640, 480)), ([(100, 50, 200, 120)], 'not_checked'))

    def test_a_toolkit_read_that_uses_up_the_time_still_hides_the_window(self):
        clock = [0.0]

        def slow():
            clock[0] += 1
            return 'GTK'
        self.app.get_toolkit_name = slow
        with patch.object(mask.time, 'monotonic', lambda: clock[0]):
            self.assertEqual(mask.password_boxes((0, 0, 640, 480)), ([(100, 50, 200, 120)], 'not_checked'))

    def test_the_toolkit_is_read_once_and_only_for_a_password(self):
        reads = []
        self.app.get_toolkit_name = lambda: reads.append(1) or 'Gecko'
        self.frame._children.append(PidAccessible('password text', 'Again', component=self.pw_comp))
        mask.password_boxes((0, 0, 640, 480))
        self.assertEqual(len(reads), 1)
        self.frame._children[:] = [PidAccessible('entry', 'Name')]
        mask.password_boxes((0, 0, 640, 480))
        self.assertEqual(len(reads), 1)

    def test_off_area_frame_does_not_consume_walk_budget(self):
        self.windows.append(win('0xb', at=(800, 50), size=(200, 120), pid=4242, title='Other'))
        other = PidAccessible('frame', 'Other', pid=4242,
                              children=[PidAccessible('label')] * (mask.MAX_NODES + 1))
        self.atspi = FakeAtspi([PidAccessible('application', 'Firefox', pid=4242,
                                               children=[other, self.frame])])
        self.assertEqual(mask.password_boxes((0, 0, 640, 480)), ([(120, 80, 80, 20)], 'hidden'))

    def test_wide_frame_stops_at_the_time_budget_while_listing_children(self):
        clock = [0.0]
        fetched = [0]

        class Wide(PidAccessible):
            def get_child_count(self):
                return 100_000

            def get_child_at_index(self, i):
                fetched[0] += 1
                clock[0] += 0.001                                 # each AT-SPI call costs 1 ms
                return PidAccessible('label')

        wide = Wide('frame', 'Sign in', pid=4242)
        self.atspi = FakeAtspi([PidAccessible('application', 'Firefox', pid=4242, children=[wide])])
        with patch.object(mask.time, 'monotonic', lambda: clock[0]):
            self.assertEqual(mask.password_boxes((0, 0, 640, 480)), ([], 'not_checked'))
        self.assertLess(fetched[0], 1000)                         # stopped near 150 ms, not after 100,000 calls

    def test_password_appearing_during_capture_is_withheld(self):
        _, grim = self._fake_grim_run()

        def run(argv, **kwargs):
            if argv[0] == 'grim':
                return grim(argv, **kwargs)
            return subprocess.CompletedProcess(argv, 0, stdout=b'')

        with patch.object(control.subprocess, 'run', run), \
                patch.object(control, '_grim_stdout', side_effect=lambda *_: FakeGrimProcess(make_ppm(200, 120))), \
                patch.object(ocr, '_tesseract', return_value=['tesseract']), \
                patch.object(mask, 'paint_ppm', wraps=mask.paint_ppm) as paint:
            for name, capture in [
                ('screenshot', lambda: control.screenshot(control.root() / 'shot.png', window='0xa')),
                ('comparison', lambda: control.comparison_capture('0xa')[0]),
                ('ocr', lambda: ocr.read([100, 50, 200, 120])),
            ]:
                for initial in ('none', 'not_checked'):
                    with self.subTest(name=name, initial=initial), patch.object(mask, 'password_boxes', side_effect=[
                        ([], initial), ([(120, 80, 80, 20)], 'hidden'),
                    ]) as probe:
                        if name == 'screenshot':
                            with self.assertRaisesRegex(control.MirrorError, 'sensitive'):
                                capture()
                            self.assertFalse((control.root() / 'shot.png').exists())
                        else:
                            self.assertEqual(capture()['password_fields'], 'not_checked')
                            self.assertEqual(paint.call_args.args[1], [(120, 80, 80, 20)])
                        self.assertEqual(probe.call_count, 2)

    def test_screenshot_hides_password_field_and_tracks_movement(self):
        moved = False

        def move_during_capture(_argv):
            nonlocal moved
            if not moved:
                moved = True
                # Field shifts down by 30 px during capture.
                self.pw_comp._window_bounds = (20, 60, 80, 20)

        calls, fake_run = self._fake_grim_run(width=200, height=120, on_call=move_during_capture)
        dest = control.root() / 'shot.png'
        with patch.object(control.subprocess, 'run', fake_run):
            result = control.screenshot(dest, window='0xa')

        self.assertIn('password_fields', result)
        self.assertEqual(result['password_fields'], 'not_checked')
        self.assertIn('ppm', calls[0])
        w, h, pixels = decode_png_rgb(dest.read_bytes())
        self.assertEqual((w, h), (200, 120))
        # Original box (20..100, 30..50) and moved box (20..100, 60..80) are both black.
        for top in (30, 60):
            for y in range(top, top + 20):
                self.assertEqual(pixels[(y * w + 20) * 3:(y * w + 100) * 3], bytes(80 * 3))
        # Area outside both boxes stays non-black.
        self.assertEqual(rgb_at(pixels, w, 5, 5), NON_BLACK)
        self.assertEqual(rgb_at(pixels, w, 150, 100), NON_BLACK)

    def test_capture_compares_password_boxes_and_paints_both_looks(self):
        dest = control.root() / 'shot.png'
        _, grim = self._fake_grim_run()

        def screenshot():
            meta = control.screenshot(dest, window='0xa')
            return meta['password_fields'], decode_png_rgb(dest.read_bytes())

        def comparison():
            meta, png, _ = control.comparison_capture('0xa')
            return meta['password_fields'], decode_png_rgb(png)

        def read_ocr():
            ppm, status = ocr.masked_capture([100, 50, 200, 120], None, None, None, scale=1)
            return status, ppm_pixels(ppm)

        a, b = (120, 80, 4, 3), (140, 90, 5, 2)
        with patch.object(control.subprocess, 'run', grim), \
                patch.object(control, '_grim_stdout', side_effect=lambda *_: FakeGrimProcess(make_ppm(200, 120))):
            for capture in (screenshot, comparison, read_ocr):
                for change, before, after, expected in (
                    ('added', [a], [a, b], 'not_checked'),
                    ('moved', [a], [b], 'not_checked'),
                    ('removed', [a], [], 'not_checked'),
                    ('reordered and repeated', [a, b], [b, a, b], 'hidden'),
                ):
                    with self.subTest(capture=capture.__name__, change=change), patch.object(
                        mask, 'password_boxes', side_effect=[(before, 'hidden'), (after, 'hidden' if after else 'none')],
                    ):
                        status, (width, _, pixels) = capture()
                        for x, y, w, h in before + after:
                            for row in range(y - 50, y - 50 + h):
                                start = (row * width + x - 100) * 3
                                self.assertEqual(pixels[start:start + w * 3], bytes(w * 3))
                        self.assertEqual(rgb_at(pixels, width, 0, 0), NON_BLACK)
                        self.assertEqual(status, expected)

    def test_scaled_comparison_clips_password_boxes_to_whole_blocks(self):
        self.win_row['size'] = [640, 121]
        ppm = make_ppm(640, 121)
        with raw_capture(lambda *args, **kw: FakeGrimProcess(ppm)), patch.object(host, 'check_display'):
            for top, expected in ((119, (0, 0, 0)), (120, NON_BLACK)):
                with self.subTest(top=top):
                    self.pw_comp._window_bounds = (20, top, 2, 121 - top)
                    meta, png, _ = control.comparison_capture('0xa', max_size=320)
                    self.assertEqual(meta['region'], [100, 50, 640, 120])
                    self.assertEqual(meta['password_fields'], 'hidden')
                    w, _, pixels = decode_png_rgb(png)
                    self.assertEqual(rgb_at(pixels, w, 10, 59), expected)

    def test_marked_capture_excludes_password_field_from_labels_and_ocr(self):
        _, grim = self._fake_grim_run()
        def run(argv, **kwargs):
            if argv[0] == 'grim':
                return grim(argv, **kwargs)
            self.assertEqual(argv[0], 'tesseract')
            w, _, _, offset = mask.parse_ppm(kwargs['input'])
            self.assertEqual(rgb_at(kwargs['input'][offset:], w, 50, 40), (0, 0, 0))
            tsv = b'header\n5\t1\t1\t1\t1\t1\t20\t30\t10\t5\t95\tsecret'
            return subprocess.CompletedProcess(argv, 0, stdout=tsv)
        mark = dict(box=[120, 80, 80, 20], role='entry', address='0xa', name='secret')
        with patch.object(control.subprocess, 'run', side_effect=run) as calls, \
             patch.object(a11y, 'interactive_in', return_value=[mark]), \
             patch.object(ocr, '_tesseract', return_value=['tesseract']):
            result = control.screenshot(control.root() / 'marks.png', window='0xa', marks='ocr')
        self.assertEqual(result['marks'], {})
        self.assertEqual([c.args[0][0] for c in calls.call_args_list], ['grim', 'tesseract'])

    def test_screenshot_scaled_output_maps_box_with_capture_scale(self):
        # 2x HiDPI output: layout region 200x120, grim yields 400x240 PPM.
        calls, fake_run = self._fake_grim_run(width=400, height=240)
        dest = control.root() / 'hidpi.png'
        with patch.object(control.subprocess, 'run', fake_run):
            result = control.screenshot(dest, region=[100, 50, 200, 120])

        self.assertEqual(result['password_fields'], 'hidden')
        w, h, pixels = decode_png_rgb(dest.read_bytes())
        self.assertEqual((w, h), (400, 240))
        # Layout box relative to region is (20, 30, 80, 20) -> at 2x: (40..200, 60..100).
        self.assertEqual(rgb_at(pixels, w, 40, 60), (0, 0, 0))
        self.assertEqual(rgb_at(pixels, w, 199, 99), (0, 0, 0))
        self.assertEqual(rgb_at(pixels, w, 39, 60), NON_BLACK)
        self.assertEqual(rgb_at(pixels, w, 200, 99), NON_BLACK)

    def test_screenshot_none_and_bus_off_keep_png_path_and_never_enable_bus(self):
        self._set_no_password()
        calls, fake_run = self._fake_grim_run(width=200, height=120)
        dest = control.root() / 'none.png'
        with patch.object(control.subprocess, 'run', fake_run):
            result = control.screenshot(dest, window='0xa')
        self.assertEqual(result['password_fields'], 'none')
        self.assertNotIn('ppm', calls[0])

        self._set_bus_off()
        calls2, fake_run2 = self._fake_grim_run(width=200, height=120)
        dest2 = control.root() / 'off.png'
        with patch.object(control.subprocess, 'run', fake_run2):
            result2 = control.screenshot(dest2, window='0xa')
        self.assertEqual(result2['password_fields'], 'not_checked')
        self.assertNotIn('ppm', calls2[0])
        self.assertEqual(self.bus_writes, [])

    def test_screenshot_keeps_privacy_refuse_before_capture(self):
        self.windows = [win('0xa', at=(100, 50), size=(200, 120), **{'class': '1Password'})]
        calls, fake_run = self._fake_grim_run()
        with patch.object(control.subprocess, 'run', fake_run):
            with self.assertRaises(control.MirrorError) as err:
                control.screenshot(control.root() / 'priv.png', region=[0, 0, 640, 480])
        self.assertEqual(err.exception.code, 'sensitive')
        self.assertEqual(calls, [])

    def test_comparison_capture_all_three_values_and_no_bus_enable(self):
        def grim(argv, **kwargs):
            self.assertEqual(argv[-3:], ['-t', 'ppm', '-'])
            return FakeGrimProcess(make_ppm(200, 120))
        self.enterContext(patch.object(control.subprocess, 'Popen', side_effect=grim))
        self.enterContext(patch.object(host, 'check_display'))
        # The real pipe launcher runs against the fake Popen above.
        self.enterContext(patch.object(control.guard, 'check', side_effect=lambda seam, stub:
                                      self.assertEqual(stub, 'control._grim_stdout')))

        # 1. hidden
        meta, png_bytes, pixels_for_compare = control.comparison_capture('0xa')
        self.assertEqual(meta['password_fields'], 'hidden')
        w, h, pixels = decode_png_rgb(png_bytes)
        self.assertEqual((w, h), (200, 120))
        self.assertEqual(rgb_at(pixels, w, 50, 40), (0, 0, 0))
        self.assertEqual(rgb_at(pixels, w, 5, 5), NON_BLACK)
        self.assertEqual(pixels_for_compare[8:], pixels)

        # 2. none
        self._set_no_password()
        meta_none, _, _ = control.comparison_capture('0xa')
        self.assertEqual(meta_none['password_fields'], 'none')

        # 3. not_checked (bus off)
        self._set_bus_off()
        meta_off, _, _ = control.comparison_capture('0xa')
        self.assertEqual(meta_off['password_fields'], 'not_checked')
        self.assertEqual(self.bus_writes, [])

    def test_ocr_read_all_three_values_paints_ppm_and_never_enables_bus(self):
        tesseract_inputs = []

        def fake_ocr_run(argv, **kwargs):
            if argv[0] == 'grim':
                # ocr captures at SCALE=2 -> 200x120 becomes 400x240
                return subprocess.CompletedProcess(argv, 0, stdout=make_ppm(400, 240))
            tesseract_inputs.append(kwargs['input'])
            return subprocess.CompletedProcess(argv, 0, stdout=b'level\tpage_num\n')

        with patch.object(ocr.shutil, 'which', return_value='/bin/tesseract'), \
                patch.object(ocr.subprocess, 'run', fake_ocr_run):
            # 1. hidden
            res = ocr.read([100, 50, 200, 120])
            self.assertEqual(res['password_fields'], 'hidden')
            w, h, pixels = ppm_pixels(tesseract_inputs[-1])
            self.assertEqual((w, h), (400, 240))
            # 2x scaled box: (20..100, 30..50) * 2 = (40..200, 60..100)
            self.assertEqual(rgb_at(pixels, w, 100, 80), (0, 0, 0))
            self.assertEqual(rgb_at(pixels, w, 10, 10), NON_BLACK)

            with patch.object(host, 'visible_workspaces', return_value=set()):
                hidden = api.run('ocr', {'window': '0xa'})
            self.assertEqual(hidden['password_fields'], 'hidden')
            w, _, pixels = ppm_pixels(tesseract_inputs[-1])
            self.assertEqual(rgb_at(pixels, w, 100, 80), (0, 0, 0))

            # 2. none
            self._set_no_password()
            res_none = ocr.read([100, 50, 200, 120])
            self.assertEqual(res_none['password_fields'], 'none')
            w2, h2, pixels2 = ppm_pixels(tesseract_inputs[-1])
            self.assertEqual(rgb_at(pixels2, w2, 100, 80), NON_BLACK)

            # 3. not_checked (bus off)
            self._set_bus_off()
            res_off = ocr.read([100, 50, 200, 120])
            self.assertEqual(res_off['password_fields'], 'not_checked')
            self.assertEqual(self.bus_writes, [])

    def test_mcp_call_tool_exposes_password_fields_on_screenshot_compare_and_ocr(self):
        def fake_grim_stdout(stable, scale):
            return FakeGrimProcess(make_ppm(200, 120))

        def fake_ocr_run(argv, **kwargs):
            if argv[0] == 'grim':
                return subprocess.CompletedProcess(argv, 0, stdout=make_ppm(400, 240))
            return subprocess.CompletedProcess(argv, 0, stdout=b'level\tpage_num\n')

        _, fake_shot_run = self._fake_grim_run(width=200, height=120)

        with patch.object(control, 'SERVER', ME), \
                patch.object(control, 'read_state', lambda: self.state), \
                patch.object(control, '_load', lambda: self.state), \
                patch.object(control, '_grim_stdout', fake_grim_stdout), \
                patch.object(control.subprocess, 'run', fake_shot_run), \
                patch.object(ocr.shutil, 'which', return_value='/bin/tesseract'):
            # Ordinary screenshot (hidden)
            shot = mcp.call_tool('screenshot', {'window': '0xa'})
            self.assertFalse(shot['isError'], shot)
            shot_meta = json.loads(shot['content'][0]['text'])
            self.assertEqual(shot_meta['password_fields'], 'hidden')
            w, h, pixels = decode_png_rgb(base64.b64decode(shot['content'][1]['data']))
            self.assertEqual(rgb_at(pixels, w, 50, 40), (0, 0, 0))
            self.assertEqual(rgb_at(pixels, w, 5, 5), NON_BLACK)

            # Comparison screenshot (hidden)
            comp = mcp.call_tool('screenshot', {'compare': True, 'window': '0xa', 'generation': 1})
            self.assertFalse(comp['isError'], comp)
            comp_meta = json.loads(comp['content'][0]['text'])
            self.assertEqual(comp_meta['password_fields'], 'hidden')
            cw, ch, cpixels = decode_png_rgb(base64.b64decode(comp['content'][1]['data']))
            self.assertEqual(rgb_at(cpixels, cw, 50, 40), (0, 0, 0))
            self.assertEqual(rgb_at(cpixels, cw, 5, 5), NON_BLACK)

            # OCR (hidden)
            with patch.object(ocr.subprocess, 'run', fake_ocr_run):
                ocr_res = mcp.call_tool('ocr', {'region': [100, 50, 200, 120]})
            self.assertFalse(ocr_res['isError'], ocr_res)
            self.assertEqual(json.loads(ocr_res['content'][0]['text'])['password_fields'], 'hidden')

            # Bus off -> not_checked across all three MCP tools, never enabling bus
            self._set_bus_off()
            shot_off = mcp.call_tool('screenshot', {'window': '0xa'})
            self.assertEqual(json.loads(shot_off['content'][0]['text'])['password_fields'], 'not_checked')

            comp_off = mcp.call_tool('screenshot', {'compare': True, 'window': '0xa', 'generation': 1})
            self.assertEqual(json.loads(comp_off['content'][0]['text'])['password_fields'], 'not_checked')

            with patch.object(ocr.subprocess, 'run', fake_ocr_run):
                ocr_off = mcp.call_tool('ocr', {'region': [100, 50, 200, 120]})
            self.assertEqual(json.loads(ocr_off['content'][0]['text'])['password_fields'], 'not_checked')
            self.assertEqual(self.bus_writes, [])

    def test_downscaled_final_png_off_grid_box_is_exact_black(self):
        # 640x480 window downscaled to max_size=320 -> factor 2 -> 320x240 final PNG.
        # One-pixel off-grid password box at window-relative (21, 31, 1, 1) intersects
        # output pixel (10, 15) (block [20..22) x [30..32)); that pixel must be exact black.
        self.win_row = win('0xa', at=(100, 50), size=(640, 480), pid=4242, title='Sign in',
                           **{'class': 'firefox'})
        self.windows = [self.win_row]
        self.pw_comp = WindowOnlyComponent(window_bounds=(21, 31, 1, 1))
        self.pw_node = PidAccessible('password text', 'Password', component=self.pw_comp)
        self.frame = PidAccessible('frame', 'Sign in', pid=4242, children=[self.pw_node])
        self.app = PidAccessible('application', 'Firefox', pid=4242, children=[self.frame])
        self.atspi = FakeAtspi([self.app])
        raw_ppm = make_ppm(640, 480)

        def fake_capture(argv, *, stream=False, **kwargs):
            if stream:
                return FakeGrimProcess(raw_ppm)
            return subprocess.CompletedProcess(['grim', *argv], 0, stdout=raw_ppm, stderr=b'')

        dest = control.root() / 'downscaled_pw.png'
        with raw_capture(fake_capture), \
                patch.object(host, 'check_display'):
            shot = control.screenshot(dest, window='0xa', max_size=320)
            comp_meta, comp_png, comp_img = control.comparison_capture('0xa', max_size=320)

        for label, meta, png_bytes in (
            ('screenshot', shot, dest.read_bytes()),
            ('comparison', comp_meta, comp_png),
        ):
            with self.subTest(kind=label):
                self.assertEqual(meta['password_fields'], 'hidden')
                self.assertEqual(meta['scale'], 0.5)
                w, h, pixels = decode_png_rgb(png_bytes)
                self.assertEqual((w, h), (320, 240))
                self.assertEqual(rgb_at(pixels, w, 10, 15), (0, 0, 0))
                for nx, ny in ((9, 15), (11, 15), (10, 14), (10, 16)):
                    self.assertEqual(rgb_at(pixels, w, nx, ny), NON_BLACK)
        self.assertEqual(rgb_at(comp_img[8:], 320, 10, 15), (0, 0, 0))
