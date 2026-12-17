"""Launch acceptance and which windows the compositor can actually attribute."""
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from ai_mirror import api, cli, control, guard, host, mcp

from test_invariants import Base, grant


ENTRY = '[Desktop Entry]\nType=Application\nName=Example\nExec=true\n'
DESKTOP_ID = 'org.example.MyApp.desktop'


class DesktopLaunch(Base):
    def setUp(self):
        super().setUp()
        root = Path(os.environ['XDG_RUNTIME_DIR'])
        self.home, self.first, self.second = (root / p for p in ('home', 'first', 'second'))
        env = patch.dict(os.environ, {
            'XDG_DATA_HOME': str(self.home),
            'XDG_DATA_DIRS': f'relative:{self.first}:{self.second}',
            'XDG_CURRENT_DESKTOP': 'Hyprland:Example',
            'AI_MIRROR_GIO': '/fixture/bin/gio',
        })
        env.start()
        self.addCleanup(env.stop)
        wins = patch.object(host, 'windows', return_value=[])
        wins.start()
        self.addCleanup(wins.stop)
        self.generation = grant()['generation']

    def entry(self, base, name=DESKTOP_ID, contents=ENTRY):
        path = base / 'applications' / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(contents)
        return path

    def call(self, **args):
        return api.run('launch', {'desktop_id': DESKTOP_ID, 'generation': self.generation, 'timeout': 0, **args},
                       by='agent')

    def test_mcp_activates_resolved_desktop_entry_without_arguments(self):
        path = self.entry(self.home, contents=ENTRY + 'DBusActivatable=true\n')
        launcher = SimpleNamespace(wait=Mock(return_value=0))
        with patch.object(api, '_spawn', return_value=launcher) as spawn, \
                patch.object(host, 'windows', side_effect=[[{'address': '0x1'}],
                                                           [{'address': '0x1'}, {'address': '0x2', 'class': 'app', 'title': 'App'}]]):
            result = mcp.call_tool('launch', {'desktop_id': DESKTOP_ID, 'generation': self.generation})
        self.assertFalse(result['isError'])
        payload = json.loads(result['content'][0]['text'])
        self.assertEqual(payload['activation'], 'sent')
        self.assertFalse(payload['verified'])
        self.assertNotIn('window', payload)
        self.assertNotIn('pid', payload)
        self.assertEqual(payload['candidates'], [{'address': '0x2', 'class': 'app', 'title': 'App'}])
        spawn.assert_called_once_with(['/fixture/bin/gio', 'launch', str(path)], self.generation)
        self.assertLessEqual(launcher.wait.call_args.kwargs['timeout'], 5)

    def test_precedence_and_subdirectory_mapping(self):
        self.entry(self.second, 'vendor-' + DESKTOP_ID)
        first = self.entry(self.first, 'vendor/' + DESKTOP_ID)
        self.assertEqual(api._desktop_file('vendor-' + DESKTOP_ID), first)
        user = self.entry(self.home, 'vendor/' + DESKTOP_ID)
        self.assertEqual(api._desktop_file('vendor-' + DESKTOP_ID), user)

    def test_desktop_file_symlinks_work(self):
        source = self.entry(self.second)
        link = self.entry(self.first)
        link.unlink()
        link.symlink_to(source)
        self.assertEqual(api._desktop_file(DESKTOP_ID), link)

    def test_hidden_override_does_not_fall_through(self):
        self.entry(self.second)
        self.entry(self.home, contents='[Desktop Entry]\nHidden=true\n')
        with patch.object(api, '_spawn') as spawn, self.assertRaisesRegex(control.MirrorError, 'hidden'):
            self.call()
        spawn.assert_not_called()

    def test_rejects_non_application_malformed_and_hidden_entries(self):
        for contents, message in (
                (ENTRY.replace('Type=Application', 'Type=Link'), 'not an application'),
                (ENTRY.replace('Exec=true', ''), 'malformed'),
                (ENTRY.replace('[Desktop Entry]', '[Desktop Action Open]'), 'malformed'),
                (ENTRY + 'Hidden=TRUE\n', 'malformed'),
                (ENTRY + 'NoDisplay=true\n', 'hidden'),
                (ENTRY + 'OnlyShowIn=Example;\nNotShowIn=Hyprland;\n', 'hidden'),
                (ENTRY + 'OnlyShowIn=Hyprland\\;Example;\n', 'hidden'),
                (ENTRY + 'OnlyShowIn=Hyprland\\q;\n', 'malformed'),
                (ENTRY + 'OnlyShowIn=Hyprland;\nNotShowIn=Hyprland;\n', 'malformed'),
                (ENTRY + 'TryExec=/no/such/executable\n', 'TryExec')):
            with self.subTest(contents=contents):
                self.entry(self.home, contents=contents)
                with patch.object(api, '_spawn') as spawn, self.assertRaisesRegex(control.MirrorError, message):
                    self.call()
                spawn.assert_not_called()

    def test_desktop_visibility_follows_desktop_order(self):
        self.entry(self.home, contents=ENTRY + 'OnlyShowIn=Hyprland;\nNotShowIn=Example;\nTryExec=true\n')
        self.assertEqual(api._desktop_file(DESKTOP_ID).name, DESKTOP_ID)

    def test_rejects_paths_options_and_malformed_ids(self):
        for bad in ('/tmp/a.desktop', '../a.desktop', r'x\a.desktop', 'https://app.desktop',
                    'app..desktop', 'app.desktop --flag', 'ü.desktop', 'a' * 248 + '.desktop', 'app'):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, 'desktop_id'):
                self.call(desktop_id=bad)

    def test_unknown_desktop_id(self):
        with self.assertRaisesRegex(control.MirrorError, 'installed application'):
            self.call()

    def test_mcp_argv_migration_and_schema(self):
        result = mcp.call_tool('launch', {'argv': ['true'], 'generation': self.generation})
        self.assertTrue(result['isError'])
        error = json.loads(result['content'][0]['text'])
        self.assertEqual(error['code'], 'invalid')
        self.assertIn('desktop_id', error['message'])
        mcp.validate('launch', {'desktop_id': DESKTOP_ID, 'generation': self.generation, 'timeout': 0})
        for bad in (31, float('nan')):
            with self.assertRaises(ValueError):
                mcp.validate('launch', {'desktop_id': DESKTOP_ID, 'generation': self.generation, 'timeout': bad})

    def test_revocation_after_lookup_refuses_at_spawn(self):
        path = self.entry(self.home)

        def revoked(_):
            control.set_owner('off', 'human')
            return path

        with patch.object(api, '_desktop_file', side_effect=revoked), \
                patch.object(subprocess, 'Popen') as popen, self.assertRaises(control.MirrorError) as caught:
            self.call()
        self.assertEqual(caught.exception.code, 'not_owner')
        popen.assert_not_called()

    def test_unstubbed_launch_is_blocked(self):
        self.entry(self.home)
        with self.assertRaises(guard.Blocked):
            self.call()

    def test_launch_passes_no_process_streams_to_children(self):
        self.entry(self.home)
        with patch.object(subprocess, 'Popen', return_value=SimpleNamespace(wait=lambda **kw: 0)) as popen:
            guard.disarm()
            self.call()
        params = popen.call_args.kwargs
        self.assertEqual([params[s] for s in ('stdin', 'stdout', 'stderr')], [subprocess.DEVNULL] * 3)
        self.assertTrue(params['close_fds'])
        self.assertTrue(params['start_new_session'])

    def test_nonzero_launcher_exit_is_uncertain_after_start(self):
        self.entry(self.home)
        with patch.object(api, '_spawn', return_value=SimpleNamespace(wait=lambda **kw: 1)):
            result = self.call()
        self.assertEqual(result['activation'], 'uncertain')
        self.assertIn('do not launch again', result['note'])

    def test_launcher_could_not_start(self):
        self.entry(self.home)
        with patch.object(subprocess, 'Popen', side_effect=FileNotFoundError), \
                self.assertRaisesRegex(control.MirrorError, 'could not start launcher'):
            guard.disarm()
            self.call()

    def test_failed_launcher_observation_returns_uncertain(self):
        self.entry(self.home)
        launcher = SimpleNamespace(wait=Mock(side_effect=OSError('unknown result')))
        with patch.object(api, '_spawn', return_value=launcher):
            result = self.call()
        self.assertEqual(result['activation'], 'uncertain')
        self.assertIn('do not launch again', result['note'])

    def test_launcher_timed_out_returns_uncertain_and_is_reaped(self):
        self.entry(self.home)
        launcher = SimpleNamespace(wait=Mock(side_effect=subprocess.TimeoutExpired('gio', 0)))
        with patch.object(api, '_spawn', return_value=launcher) as spawn, \
                patch.object(api.threading, 'Thread') as reaper:
            result = self.call(timeout=0)
        self.assertEqual(result['activation'], 'uncertain')
        self.assertIn('do not launch again', result['note'])
        spawn.assert_called_once()
        reaper.assert_called_once_with(target=launcher.wait, daemon=True)
        reaper.return_value.start.assert_called_once()


def row(address, pid=4242, **over):
    return {'address': address, 'class': 'foot', 'title': 't', 'pid': pid,
            **({'xwayland': False} | over)}


class CliLaunch(Base):
    def run_launch(self, rows, args=None, births=None):
        gen = grant('human')['generation']
        self.budgets = []
        self.spawn = Mock(return_value=SimpleNamespace(pid=4242))
        rows = iter(rows)
        last = []

        def windows(timeout=10):
            self.budgets.append(timeout)
            item = next(rows, last)
            if isinstance(item, Exception):
                raise item
            last[:] = item
            return item

        with patch.object(host, 'windows', windows), patch.object(api, '_spawn', self.spawn), \
                patch.object(control, 'proc_start', **({'side_effect': births} if births else {'return_value': 'birth'})):
            return api.run('launch', {'argv': ['foot', '--app-id', 'fixture'], 'generation': gen,
                                      'timeout': 0, **(args or {})})

    def test_one_attributable_window(self):
        result = self.run_launch([[row('0x1')], [row('0x1'), row('0x2'), row('0x3', pid=12)]])
        self.assertEqual((result['pid'], result['window'], result['class']), (4242, '0x2', 'foot'))
        self.assertTrue(result['verified'])
        self.assertEqual(self.spawn.call_args.args[0], ['foot', '--app-id', 'fixture'])

    def test_multiple_windows_belong_to_same_process(self):
        result = self.run_launch([[], [row('0x1'), row('0x2'), row('0x3', pid=12)]])
        self.assertEqual([c['address'] for c in result['candidates']], ['0x1', '0x2'])
        self.assertFalse(result['verified'])
        self.assertNotIn('window', result)

    def test_unrelated_windows_or_untrusted_pid_are_never_attributed(self):
        for new in ([], [row('0x1', pid=12)], [row('0x1', xwayland=True)], [row('0x1', xwayland=None)]):
            with self.subTest(new=new):
                result = self.run_launch([[], new])
                self.assertFalse(result['verified'])
                self.assertNotIn('window', result)
                self.assertIn('do not launch again', result['note'])

    def test_process_exit_and_pid_reuse(self):
        for births in ([None], ['birth', 'reused'], [UnicodeError('birth unreadable')]):
            with self.subTest(births=births):
                result = self.run_launch([[], [row('0x1')]], births=births)
                self.assertFalse(result['verified'])
                self.assertNotIn('window', result)

    def test_read_failing_after_spawn_never_raises(self):
        result = self.run_launch([[], OSError('boom')])
        self.assertTrue(result['ok'])
        self.assertIn('boom', result['note'])
        self.assertIn('do not launch again', result['note'])
        self.spawn.assert_called_once()

    def test_read_failing_before_spawn_raises(self):
        with self.assertRaises(OSError):
            self.run_launch([OSError('boom')])
        self.spawn.assert_not_called()

    def test_bad_argv_or_timeout_spawns_nothing(self):
        for args in ({'argv': []}, {'timeout': float('nan')}, {'timeout': -1}, {'timeout': 'soon'}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.run_launch([[]], args)
            self.spawn.assert_not_called()

    def test_timeout_zero_looks_once(self):
        self.run_launch([[], []])
        self.assertEqual(len(self.budgets), 2)

    def test_total_deadline_limits_window_queries(self):
        self.run_launch([[]], {'timeout': 0.05})
        self.assertTrue(all(b <= 0.05 for b in self.budgets), self.budgets)

    def test_cli_parse(self):
        args = cli.build_parser().parse_args(['launch', '--generation', '1', '--timeout', '2', '--', 'foot'])
        self.assertEqual((args.timeout, args.argv), (2.0, ['--', 'foot']))
