import json
import sys
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from ai_mirror import a11y, control, host, mcp
from test_invariants import Base
from test_image import raw_capture


class Marks(Base):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(mcp.FRAMES, clear=True))
        self.frame = dict(generation=1, region=[-800, 0, 800, 600], width=400, height=300,
                          marks={'e1': dict(box=[-600, 20, 40, 10], address='0xa', role='button', name='Go')})
        mcp.FRAMES['f1'] = self.frame
        self.enterContext(patch.object(control, 'require_agent'))
        self.enterContext(patch.object(control, 'read_state', return_value={'generation': 1}))
        self.batch = self.enterContext(patch.object(control, 'run_batch', return_value={'ok': True}))
        for method in ('windows', 'layers'):
            self.enterContext(patch.object(host, method, return_value=[]))
        self.hit = self.enterContext(patch.object(host, 'window_at', return_value=('0xa', None)))

    def click(self, **extra):
        response = mcp.call_tool('input', {'frame': 'f1', 'actions': [dict(type='click', mark='e1', **extra)]})
        return json.loads(response['content'][0]['text'])

    def test_compare_rejects_marks(self):
        result = mcp.call_tool('screenshot', {'marks': True, 'compare': True})
        self.assertEqual(json.loads(result['content'][0]['text']).get('code'), 'invalid')

    def test_private_capture_never_processed_for_marks(self):
        host.windows.side_effect = [[], [dict(private='credential prompt', workspace='1', at=[0, 0], size=[10, 10])]]
        with patch.object(host, 'visible_workspaces', return_value={'1'}), patch.object(host, 'check_display'), \
             patch.object(control.subprocess, 'run', return_value=Mock(returncode=0)), \
             patch.object(control, '_marked_capture', return_value=(b'', {})) as process:
            with self.assertRaisesRegex(control.MirrorError, 'sensitive'):
                control.screenshot(control.root() / 'marks.png', region=[0, 0, 10, 10], marks='ocr')
        process.assert_not_called()

    def test_global_centre(self):
        self.assertTrue(self.click()['ok'])
        self.assertEqual(self.batch.call_args.args[0][0], 'M -580 25')

    def test_newer_marked_frame(self):
        mcp.FRAMES['f2'] = dict(self.frame, marks={})
        self.assertEqual(self.click()['code'], 'stale_frame')

    def test_generation(self):
        control.read_state.return_value = {'generation': 2}
        self.assertEqual(self.click()['code'], 'stale_frame')

    def test_occlusion(self):
        self.hit.return_value = (None, 'covered')
        self.assertEqual(self.click()['code'], 'stale_frame')

    def test_nested_frame(self):
        self.assertEqual(self.click(frame='f1')['code'], 'invalid')

    def test_selection(self):
        win = dict(address='0xa', workspace='1', at=[0, 0], size=[300, 300])
        rows = []
        for x in range(205, -8, -1):
            acc = Mock()
            acc.get_role_name.return_value = 'button' if x != 0 else 'label'
            acc.get_name.return_value = 'x' * 100
            rect = acc.get_component_iface.return_value.get_extents.return_value
            rect.x, rect.y, rect.width, rect.height = x, 0, 10, 10
            rows.append(('id', acc, 2, Mock(), None, win, acc.get_role_name()))
        with patch.object(a11y, '_walk', return_value=rows), patch.object(host, 'visible_workspaces', return_value={'1'}), \
                patch.object(a11y.HostVerdict, 'late', return_value={}):
            marks = a11y.interactive_in([0, 0, 300, 300], None)
        self.assertEqual([m['box'][0] for m in marks], [*range(-5, 0), *range(1, 196)])
        self.assertEqual(len(marks[0]['name']), 80)

    def test_marked_capture_and_ocr_share_pixels(self):
        from ai_mirror import image, ocr

        ppm = b'P6\n40 30\n255\n' + b'\x80' * (40 * 30 * 3)
        win = dict(address='0xa', workspace='1', at=[-80, 0], size=[80, 60])
        host.windows.return_value = [win]
        tsv = b'header\n5\t1\t1\t1\t1\t1\t5\t6\t7\t8\t95\tGo'
        with patch.object(host, 'visible_workspaces', return_value={'1'}), patch.object(host, 'check_display'), \
             patch.object(a11y, 'interactive_in', side_effect=control.MirrorError('unavailable', 'no bus')), patch.object(ocr, '_tesseract', return_value=['ocr']), \
             patch.object(control.subprocess, 'run', side_effect=[Mock(returncode=0, stdout=ppm),
                                                                   Mock(returncode=0, stdout=tsv)]) as run:
            dest = control.root() / 'marks.png'
            result = control.screenshot(dest, region=[-80, 0, 80, 60], marks='ocr')
        self.assertEqual(run.call_args_list[0].args[0][-3:], ['-t', 'ppm', '-'])
        self.assertEqual(run.call_args_list[1].kwargs['input'], ppm)
        self.assertEqual(result['marks']['e1'], dict(box=[-70, 12, 14, 16], address='0xa', role='text', name='Go'))
        expected = image.label(image.outline(image.read_ppm(ppm), [5, 6, 7, 8]), 5, 6, 'e1')
        self.assertEqual(dest.read_bytes(), image.to_png(expected))

    def test_downscaled_mark_label_crossing_mask_edge_stays_exact_black(self):
        from test_capture_password import FakeGrimProcess, decode_png_rgb, make_ppm, rgb_at
        from ai_mirror import mask

        # 640x480 region downscaled to max_size=320 (factor 2 -> 320x240).
        # Password box at (21, 31, 1, 1) -> output pixel (10, 15).
        # Mark button at (18, 28, 2, 2) sits just left/above the mask; its 9x15 label 'e1'
        # starts at output (9, 14) and draws white pixels right across output (10, 15).
        # The post-mark repaint must restore output (10, 15) to exact (0, 0, 0).
        raw_ppm = make_ppm(640, 480, (180, 200, 220))
        monitors = [{'id': 1, 'name': 'DP-1', 'x': 0, 'y': 0, 'w': 640, 'h': 480, 'scale': 1}]
        mark = dict(box=[18, 28, 2, 2], address='0xa', role='button', name='Go')
        pw_box = [(21, 31, 1, 1)]
        dest = control.root() / 'marks_downscaled.png'
        with patch.object(host, 'monitors', return_value=monitors), \
                patch.object(host, 'visible_workspaces', return_value={'1'}), \
                patch.object(host, 'check_display'), \
                patch.object(mask, 'password_boxes', return_value=(pw_box, 'hidden')), \
                patch.object(a11y, 'interactive_in', return_value=[mark]), \
                raw_capture(lambda *a, **kw: FakeGrimProcess(raw_ppm)):
            result = control.screenshot(dest, region=[0, 0, 640, 480], max_size=320, marks=True)
        self.assertEqual(result['scale'], 0.5)
        self.assertIn('e1', result['marks'])
        w, h, pixels = decode_png_rgb(dest.read_bytes())
        self.assertEqual((w, h), (320, 240))
        self.assertEqual(rgb_at(pixels, w, 10, 15), (0, 0, 0))
