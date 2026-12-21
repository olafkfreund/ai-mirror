"""Doctor compares the live dialog launcher to its own without touching a desktop."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from ai_mirror import api, cli, control, host, ocr, shell
from test_invariants import Base
from test_shell_state import block, done

LIST = ['qs', 'list', '--all']
CALL = ['qs', 'ipc', '--pid', '42', 'call', 'ai-mirror', 'confirmationExecutable']
KINDS = CALL[:-1] + ['confirmationKinds']
ASKS = done('grant playback ask point\n')
SELECTED = block('selected', 42, 'wayland/wayland-1')
INHERITED = block('inherited', 43, 'wayland/wayland-9')


class ConfirmationDoctor(Base):
    def setUp(self):
        super().setUp()
        self.launcher = Path(__file__).resolve().parents[1] / 'bin' / 'ai-mirror'
        self.session = ({host.SIG: 'selected', 'WAYLAND_DISPLAY': 'wayland-9'}, 'wayland-1')
        self.enterContext(patch.dict(os.environ, {'WAYLAND_DISPLAY': 'wayland-9'}))
        self.resolve = self.enterContext(patch.object(host, 'diagnostic_session', return_value=self.session))
        self.enterContext(patch.object(api, '_doctor_capabilities', return_value={}))
        self.which = self.enterContext(patch.object(api.shutil, 'which', return_value='/unrelated/bin'))
        self.enterContext(patch.object(control, 'helper_binary', return_value='/unrelated/helper'))
        self.enterContext(patch.object(ocr, 'languages', return_value=['eng']))
        self.run_command = self.enterContext(patch.object(subprocess, 'run'))

    def report(self, reply, listing=SELECTED + INHERITED, kinds=ASKS):
        self.run_command.reset_mock()
        self.run_command.side_effect = [done(listing), reply, done(listing), kinds]
        return api.run('doctor')['confirmation_helper']

    def assert_commands(self, *commands):
        self.assertEqual([call.args[0] for call in self.run_command.call_args_list], list(commands))
        for call in self.run_command.call_args_list:
            self.assertEqual(call.kwargs['timeout'], 2)
            self.assertEqual(call.kwargs['stdin'], subprocess.DEVNULL)

    def test_exact_match_uses_resolved_display_and_fixed_read_only_call(self):
        path = str(self.launcher.resolve())
        self.assertEqual(self.report(done(path + '\n')),
                         {'status': 'matching', 'diagnostic_path': path, 'dialog_path': path, 'ask': 'supported',
                          'point': 'supported'})
        self.assert_commands(LIST, CALL, LIST, KINDS)
        self.assertNotIn(tuple(CALL[-2:]), shell.READS.values())
        self.assertNotIn(tuple(KINDS[-2:]), shell.READS.values())
        self.assertFalse((control.root() / 'ask.json').exists())
        self.assertEqual(os.environ['WAYLAND_DISPLAY'], 'wayland-9')
        self.assertFalse((control.root() / 'state.json').exists())
        self.assertEqual(self.bus_writes, [])

    def test_different_executable_is_a_mismatch_with_recovery_guidance(self):
        other = Path(os.environ['XDG_RUNTIME_DIR']) / 'previous ai-mirror'
        other.touch(mode=0o700)
        result = self.report(done(str(other) + '\n'))
        self.assertEqual(result['status'], 'mismatch')
        self.assertEqual(result['diagnostic_path'], str(self.launcher.resolve()))
        self.assertEqual(result['dialog_path'], str(other.resolve()))
        self.assertIn('different builds', result['reason'])
        self.assertIn('standalone overlay', result['reason'])

    def test_symlinked_dialog_matches_the_canonical_launcher(self):
        alias = Path(os.environ['XDG_RUNTIME_DIR']) / 'alias'
        alias.symlink_to(self.launcher)
        result = self.report(done(str(alias) + '\n'))
        self.assertEqual(result['status'], 'matching')
        self.assertEqual(result['dialog_path'], str(self.launcher.resolve()))

    def test_diagnostic_launcher_is_relative_to_the_packaged_module(self):
        package = Path(os.environ['XDG_RUNTIME_DIR'])
        module = package / 'lib' / 'ai_mirror' / 'api.py'
        module.parent.mkdir(parents=True)
        module.touch()
        launcher = package / 'bin' / 'ai-mirror'
        launcher.parent.mkdir()
        with patch.object(api, '__file__', str(module)):
            missing = self.report(done(str(self.launcher)))
            self.assertEqual(missing['status'], 'unverified')
            self.assertIn('diagnostic launcher', missing['reason'])
            launcher.touch(mode=0o700)
            self.assertEqual(self.report(done(str(launcher)))['status'], 'matching')

    def test_malformed_or_relative_responses_are_unverified(self):
        for reply in ('bin/ai-mirror', '{}', f'{self.launcher}\nextra', f'{self.launcher}\x00'):
            with self.subTest(reply=reply):
                result = self.report(done(reply))
                self.assertEqual(result['status'], 'unverified')
                self.assertIn('absolute executable path', result['reason'])

    def test_missing_and_non_executable_dialog_paths_are_unverified(self):
        path = Path(os.environ['XDG_RUNTIME_DIR']) / 'dialog'
        for create in (False, True):
            if create:
                path.touch(mode=0o600)
            result = self.report(done(str(path)))
            self.assertEqual(result['status'], 'unverified')
            self.assertIn('dialog launcher', result['reason'])

    def test_missing_or_ambiguous_shell_prevents_ipc(self):
        for listing in (INHERITED, SELECTED + block('second', 44, 'wayland/wayland-1')):
            with self.subTest(listing=listing):
                result = self.report(done(str(self.launcher)), listing)
                self.assertEqual(result['status'], 'unverified')
                self.assertIn('exactly one', result['reason'])
                self.assert_commands(LIST)

    def test_unresolved_or_missing_display_never_uses_inherited_display(self):
        self.resolve.return_value = (self.session[0], None)
        for error in (None, RuntimeError('unreachable')):
            with self.subTest(error=error):
                self.resolve.side_effect = error
                result = self.report(done(str(self.launcher)))
                self.assertEqual(result['status'], 'unverified')
                self.assertIn('did not report a Wayland display', result['reason'])
                self.assert_commands()

    def test_older_overlay_gives_recovery_guidance(self):
        result = self.report(done('No such function', code=1))
        self.assertEqual(result['status'], 'unverified')
        self.assertIn('Restart the Omarchy shell', result['reason'])
        self.assertIn('refresh the standalone overlay', result['reason'])
        self.assert_commands(LIST, CALL)

    def test_an_overlay_without_the_kinds_function_does_not_know_ask(self):
        # The same executable path as doctor's: only the running overlay's QML is old (#144).
        for old in (done('Function not found.\n', code=1), done('grant playback\n'),
                    SimpleNamespace(returncode=1, stdout='', stderr='Function not found.\n')):
            with self.subTest(old=old):
                result = self.report(done(str(self.launcher)), kinds=old)
                self.assertEqual((result['status'], result['ask']), ('matching', 'unsupported'))
                self.assertEqual(result['dialog_path'], result['diagnostic_path'])
                self.assertIn('Restart the Omarchy shell', result['ask_reason'])
                self.assertIn('refresh the standalone overlay', result['ask_reason'])
                self.assert_commands(LIST, CALL, LIST, KINDS)

    def test_a_kinds_query_that_fails_is_unknown_not_fine(self):
        # A broken connection is not evidence of an old overlay: only "Function not found" is (codex-diff F6).
        for failure, reason in ((subprocess.TimeoutExpired(KINDS, 2), 'timed out'),
                                (FileNotFoundError('qs'), 'Could not run Quickshell'),
                                (done('', code=1), 'did not answer'),
                                (done('Failed to connect to the instance\n', code=1), 'did not answer'),
                                (done('Target not found.\n', code=1), 'did not answer'),
                                (done(''), 'did not answer')):
            with self.subTest(failure=failure):
                result = self.report(done(str(self.launcher)), kinds=failure)
                self.assertEqual((result['status'], result['ask']), ('matching', 'unknown'))
                self.assertIn(reason, result['ask_reason'])

    def test_the_overlay_reports_its_kinds_from_a_read_only_function(self):
        qml = (self.launcher.parents[1] / 'plugin' / 'AgentOverlay.qml').read_text()
        self.assertIn('function confirmationKinds(): string { return "grant playback ask point" }', qml)

    def test_missing_qs_and_timeouts_are_unverified(self):
        for replies, reason in (
            ([FileNotFoundError('qs')], 'Could not run Quickshell'),
            ([subprocess.TimeoutExpired(LIST, 2)], 'timed out'),
            ([done(SELECTED), subprocess.TimeoutExpired(CALL, 2)], 'timed out'),
        ):
            with self.subTest(replies=replies):
                self.run_command.side_effect = replies
                result = api.doctor()['confirmation_helper']
                self.assertEqual(result['status'], 'unverified')
                self.assertIn(reason, result['reason'])

    def test_cli_exit_still_depends_on_dependencies_and_compositor(self):
        with patch.object(control.HELPER, 'stop'), patch.object(cli.a11y, 'release_bus'):
            for error, missing, status, exit_code in (
                (None, False, 'mismatch', 0),
                (None, False, 'unverified', 0),
                (None, True, 'matching', 1),
                (RuntimeError('unreachable'), False, 'unverified', 1),
            ):
                with self.subTest(status=status, exit_code=exit_code):
                    self.resolve.side_effect = error
                    self.which.return_value = None if missing else '/unrelated/bin'
                    reply = {'matching': done(str(self.launcher)), 'mismatch': done(sys.executable),
                             'unverified': done('missing method', code=1)}
                    self.run_command.side_effect = [done(SELECTED), reply[status], done(SELECTED), ASKS]
                    output = io.StringIO()
                    with redirect_stdout(output):
                        self.assertEqual(cli.main(['doctor']), exit_code)
                    result = json.loads(output.getvalue())
                    self.assertEqual(result['ok'], exit_code == 0)
                    self.assertEqual(result['confirmation_helper']['status'], status)
