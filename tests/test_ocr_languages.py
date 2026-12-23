"""Language selection uses the same Tesseract engine as diagnostics."""
from pathlib import Path
import os
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from test_invariants import Base
from ai_mirror import api, cli, mcp, ocr


class Languages(Base):     # a private control state: a capture masks more just after a real grant changes
    def fake_run(self, argv, **kwargs):
        if argv[-1] == '--list-langs':
            kwargs['stdout'].write(b'List of available languages (3):\neng\ndeu\nosd\n')
            return subprocess.CompletedProcess(argv, 0)
        result = b'fixture image' if argv[0] == 'grim' else b'level\tpage_num\n'
        return subprocess.CompletedProcess(argv, 0, result)

    def test_recognition_and_enumeration_use_the_same_engine(self):
        env = {'AI_MIRROR_TESSERACT': '/packaged/tesseract', 'AI_MIRROR_TESSDATA': '/packaged/models'}
        with patch.dict(os.environ, env), patch.object(ocr.shutil, 'which', side_effect=lambda value: value), \
                patch.object(ocr.host, 'windows', return_value=[]), \
                patch.object(ocr.host, 'visible_workspaces', return_value=set()), \
                patch.object(ocr.host, 'check_display'), \
                patch.object(ocr.subprocess, 'run', side_effect=self.fake_run) as run:
            self.assertEqual(ocr.languages(), ['deu', 'eng'])
            ocr.read([100, 200, 20, 10], language='deu')
            self.assertEqual(run.call_args.args[0], [
                '/packaged/tesseract', 'stdin', '-', '--tessdata-dir', '/packaged/models',
                '-l', 'deu', '--psm', '11', 'tsv',
            ])
            run.reset_mock()
            ocr.read([100, 200, 20, 10])
            self.assertEqual([call.args[0][0] for call in run.call_args_list], ['grim', '/packaged/tesseract'])
            self.assertNotIn('-l', run.call_args.args[0])

    def test_invalid_model_never_captures_pixels(self):
        for model in ('', '-eng', 'eng+deu', ' eng', 'osd', 'a' * 41, 3):
            with self.subTest(model=model), patch.object(ocr, '_recognise') as recognise:
                with self.assertRaises(ValueError):
                    ocr.read([0, 0, 20, 10], language=model)
                recognise.assert_not_called()

    def test_missing_model_never_captures_pixels(self):
        with patch.object(ocr, '_tesseract', return_value=['/fixture/tesseract']), \
                patch.object(ocr, '_installed_languages', return_value=['eng']), \
                patch.object(ocr.host, 'windows', return_value=[]), \
                patch.object(ocr.host, 'visible_workspaces', return_value=set()), \
                patch.object(ocr, '_recognise') as recognise:
            with self.assertRaisesRegex(ocr.MirrorError, 'deu.*not installed'):
                ocr.read([0, 0, 20, 10], language='deu')
            recognise.assert_not_called()

    def test_enumeration_refuses_timeout_and_overflow(self):
        def overflow(argv, stdout, **kwargs):
            stdout.write(b'x' * (ocr.LANGUAGE_LIST_LIMIT + 1))
            return subprocess.CompletedProcess(argv, 0)

        for failure in (subprocess.TimeoutExpired('tesseract', 2), overflow):
            with self.subTest(failure=failure), patch.object(ocr.subprocess, 'run', side_effect=failure):
                with self.assertRaisesRegex(ocr.MirrorError, 'could not list'):
                    ocr._installed_languages(['/fixture/tesseract'])

    def test_cli_and_mcp_forward_language(self):
        parsed = cli.build_parser().parse_args(['ocr', '--region', '0,0,50,50', '--language', 'deu'])
        self.assertEqual(parsed.language, 'deu')
        arguments = {'region': [0, 0, 50, 50], 'language': 'deu'}
        with patch.object(api.control, 'watch'), \
                patch.object(api.control, 'read_state', return_value={'generation': 3}), \
                patch.object(ocr, 'read', return_value={'lines': []}) as read:
            self.assertFalse(mcp.call_tool('ocr', arguments)['isError'])
        read.assert_called_once_with([0, 0, 50, 50], None, 50, 'deu', capture_watch=mcp.watch_capture)
