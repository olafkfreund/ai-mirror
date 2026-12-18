from types import SimpleNamespace
from unittest.mock import patch

from test_invariants import Base
from test_capture_password import decode_png_rgb, make_ppm, ppm_pixels, rgb_at
from ai_mirror import a11y, control, host, mask, ocr


class PreviewMask(Base):
    monitor = dict(x=-200, y=20, w=400, h=600, scale=2)

    def test_policy(self):
        path = control.root() / 'overlay.json'
        for contents, owner, masked in [('bad', 'agent', True), ('{}', 'off', False),
                                         ('{"preview_hidden":true}', 'agent', False)]:
            path.write_text(contents)
            self.assertEqual(mask.preview_footprints(dict(owner=owner), [self.monitor]),
                             [(-200, 284, 336, 336)] if masked else [])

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
            self.assertEqual(ocr.masked_capture(region, None, None, ([], set()))[0], ppm)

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
    def test_missing_screen_reader_property_is_not_off(self):
        for values, expected in [({'IsEnabled': True, 'ScreenReaderEnabled': None}, True),
                                 ({'IsEnabled': True, 'ScreenReaderEnabled': True}, True),
                                 ({'IsEnabled': True, 'ScreenReaderEnabled': False}, False),
                                 ({'IsEnabled': False, 'ScreenReaderEnabled': None}, False),
                                 ({'IsEnabled': None, 'ScreenReaderEnabled': None}, False)]:
            with patch.object(a11y, 'bus_property', side_effect=lambda prop, **_: values[prop]):
                self.assertIs(mask._a11y_enabled(), expected, values)
