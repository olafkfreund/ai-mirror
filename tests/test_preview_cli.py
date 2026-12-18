import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from test_invariants import Base
from ai_mirror import cli, mcp
from ai_mirror.control import MirrorError

ROOT = Path(__file__).resolve().parent.parent


class PreviewCliTest(Base):
    def setUp(self):
        super().setUp()
        self.overlay = Path(os.environ['XDG_RUNTIME_DIR']) / 'ai-mirror' / 'overlay.json'

    def test_missing_runtime_dir_is_a_structured_error(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop('XDG_RUNTIME_DIR')
            with self.assertRaises(MirrorError) as caught:
                cli._overlay_path()
        self.assertEqual(caught.exception.code, 'unavailable')

    def _run(self, *args):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(['preview', *args])
        self.assertEqual(rc, 0)
        return json.loads(buf.getvalue())

    def test_hide_and_show_write_overlay_json(self):
        res = self._run('hide')
        self.assertEqual(res, {'ok': True, 'preview_hidden': True})
        self.assertEqual(json.loads(self.overlay.read_text(encoding='utf-8')), {'preview_hidden': True})

        res = self._run('show')
        self.assertEqual(res, {'ok': True, 'preview_hidden': False})
        self.assertEqual(json.loads(self.overlay.read_text(encoding='utf-8')), {'preview_hidden': False})

    def test_toggle_flips_and_defaults_from_absent_or_corrupt(self):
        res = self._run('toggle')
        self.assertTrue(res['preview_hidden'])
        self.assertEqual(json.loads(self.overlay.read_text(encoding='utf-8')), {'preview_hidden': True})

        res = self._run('toggle')
        self.assertFalse(res['preview_hidden'])
        self.assertEqual(json.loads(self.overlay.read_text(encoding='utf-8')), {'preview_hidden': False})

        self.overlay.write_text('{not json', encoding='utf-8')
        res = self._run('toggle')
        self.assertTrue(res['preview_hidden'])

    def test_atomic_write_uses_replace_and_leaves_no_temp_files(self):
        with mock.patch('ai_mirror.cli.os.replace', wraps=os.replace) as replace_mock:
            self._run('hide')
        self.assertEqual(replace_mock.call_count, 1)
        src, dst = replace_mock.call_args.args
        self.assertEqual(Path(dst), self.overlay)
        self.assertEqual(Path(src).parent, self.overlay.parent)
        self.assertEqual(list(self.overlay.parent.iterdir()), [self.overlay])

    def test_no_preview_tool_in_mcp_specs(self):
        self.assertNotIn('preview', mcp.SPECS)

    def test_widget_qml_click_actions_and_tooltip(self):
        text = (ROOT / 'plugin' / 'Widget.qml').read_text(encoding='utf-8')
        self.assertIn('command.run(["control", root.on ? "off" : "agent"])', text)
        self.assertIn('observationCommand.toggleObservation(root.observationMode === "paused")', text)
        self.assertIn('Qt.MiddleButton', text)
        self.assertIn('previewCommand.run(["preview", "toggle"])', text)
        self.assertIn('Middle-click', text)


if __name__ == '__main__':
    unittest.main()


class PreviewCliErrors(Base):
    def test_missing_runtime_dir_prints_json_error(self):
        import contextlib, io, json, os
        from unittest.mock import patch
        from ai_mirror import cli
        out = io.StringIO()
        with patch.dict(os.environ, {}, clear=False), contextlib.redirect_stdout(out):
            os.environ.pop('XDG_RUNTIME_DIR', None)
            code = cli.main(['preview', 'toggle'])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out.getvalue())['error']['code'], 'unavailable')
