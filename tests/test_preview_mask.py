from types import SimpleNamespace
from unittest.mock import patch

from test_invariants import Base
from test_capture_password import (CapturePasswordTests, FakeAtspi, PidAccessible, decode_png_rgb,
                                   make_ppm, ppm_pixels, rgb_at)
from ai_mirror import a11y, control, host, mask, ocr


class PreviewMask(Base):
    monitor = dict(x=-200, y=20, w=400, h=600, scale=2)

    def test_policy(self):
        path = control.root() / 'overlay.json'
        recent = control.stamp()
        # Hidden still masks while the agent holds control: the overlay repaints later than the file changes.
        for contents, state, masked in [('bad', dict(owner='agent'), True), ('{}', dict(owner='off'), False),
                                        ('{"preview_hidden":true}', dict(owner='agent'), True),
                                        ('{}', dict(owner='off', since=recent), True),
                                        ('{}', dict(owner='off', since='2020-01-01T00:00:00+0000'), False),
                                        ('{}', dict(owner='off', since='garbage'), False)]:
            path.write_text(contents)
            self.assertEqual(mask.preview_footprints(state, [self.monitor]),
                             [(-200, 284, 336, 336)] if masked else [], (contents, state))

    def test_crossing_scaled_region_and_window(self):
        self.stub_pointer_scene()
        region = (135, 283, 2, 2)
        ppm = make_ppm(4, 4)
        with (patch.object(control, 'read_state', return_value=dict(owner='agent')),
              patch.object(host, 'pointer_layout', return_value=('test_sig', [self.monitor])),
              patch.object(ocr, 'capture', return_value=ppm)):
            captured, _ = ocr.masked_capture(region, None, None, ([], set()))
            width, _, pixels = ppm_pixels(captured)
            self.assertEqual(rgb_at(pixels, width, 1, 2), (0, 0, 0))
            self.assertNotEqual(rgb_at(pixels, width, 2, 2), (0, 0, 0))
            self.assertEqual(ocr.masked_capture(region, 'stable', '0xa', ([], set()))[0], ppm)
            (control.root() / 'overlay.json').write_text('{"preview_hidden":true}')
            self.assertNotEqual(ocr.masked_capture(region, None, None, ([], set()))[0], ppm)

    def test_output_pixels(self):
        self.stub_pointer_scene()
        monitor = dict(self.monitor, name='DP-1')
        ppm = make_ppm(400, 600)
        dest = control.root() / 'frame.png'
        with (patch.object(host, 'pointer_layout', return_value=('test_sig', [monitor])),
              patch.object(host, 'monitor', return_value=monitor),
              patch.object(control, 'read_state', return_value=dict(owner='agent')),
              patch.object(host, 'check_display'),
              patch.object(control.subprocess, 'run', return_value=SimpleNamespace(stdout=ppm, returncode=0))):
            control.screenshot(dest, output='DP-1')
        width, _, pixels = decode_png_rgb(dest.read_bytes())
        self.assertEqual(rgb_at(pixels, width, 335, 264), (0, 0, 0))
        self.assertNotEqual(rgb_at(pixels, width, 336, 264), (0, 0, 0))


class BusEnabled(Base):
    # Found live: at-spi2-core 2.62.1 has no ScreenReaderEnabled, so every vetting and every
    # password check said not_checked on this host and the preview could only show a placeholder.
    def test_only_a_confirmed_missing_property_is_not_off(self):
        missing = SimpleNamespace(returncode=1, stdout='', stderr='Failed to get property: No such property “ScreenReaderEnabled”\n')
        failed = SimpleNamespace(returncode=1, stdout='', stderr='Connection timed out\n')
        for values, reread, expected in [({'IsEnabled': True, 'ScreenReaderEnabled': None}, missing, True),
                                         ({'IsEnabled': True, 'ScreenReaderEnabled': None}, failed, False),
                                         ({'IsEnabled': True, 'ScreenReaderEnabled': True}, failed, True),
                                         ({'IsEnabled': True, 'ScreenReaderEnabled': False}, missing, False),
                                         ({'IsEnabled': False, 'ScreenReaderEnabled': None}, missing, False),
                                         ({'IsEnabled': None, 'ScreenReaderEnabled': None}, missing, False)]:
            with (patch.object(a11y, 'bus_property', side_effect=lambda prop, **_: values[prop]),
                  patch.object(a11y, '_busctl', return_value=reread)):
                self.assertIs(mask._a11y_enabled(), expected, (values, reread.stderr))


class PreviewNeedsTheTargetInspected(CapturePasswordTests):
    def test_window_whose_app_exposes_no_tree_is_not_checked(self):
        # The window is on screen, but no accessible frame matches it (e.g. a terminal without AT-SPI).
        self.atspi = FakeAtspi([PidAccessible('application', 'quickshell', children=[
            PidAccessible('frame', 'Bar', children=[PidAccessible('label', '12:00')])])])
        self.assertEqual(mask.password_boxes((0, 0, 640, 480), window='0xa'), ([], 'none'))
        self.assertEqual(mask.password_boxes((0, 0, 640, 480), window='0xa', require_window=True),
                         ([], 'not_checked'))
        # Once the frame is matched and has no password field, it is none.
        self.frame = PidAccessible('frame', 'Sign in', pid=4242, children=[PidAccessible('label', 'x')])
        self.atspi = FakeAtspi([PidAccessible('application', 'Firefox', pid=4242, children=[self.frame])])
        self.assertEqual(mask.password_boxes((0, 0, 640, 480), window='0xa', require_window=True),
                         ([], 'none'))
