"""Read-only doctor checks against a private Wayland socket and stubbed commands."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from ai_mirror import api, control, guard, host, ocr

SIG = host.SIG
POINTER = 'zwlr_virtual_pointer_manager_v1'
KEYBOARD = 'zwp_virtual_keyboard_manager_v1'
SCREENCOPY = 'zwlr_screencopy_manager_v1'
INSTANCE = ['hyprctl', 'instances', '-j']
ACTIVE = ['hyprctl', 'activewindow', '-j']
CLIENTS = ['hyprctl', 'clients', '-j']
BUS_OWNER = ['busctl', '--user', 'call', 'org.freedesktop.DBus', '/org/freedesktop/DBus',
             'org.freedesktop.DBus', 'NameHasOwner', 's', 'org.a11y.Bus']
CAPS = ('pointer', 'keyboard', 'monitor_capture', 'window_capture', 'a11y', 'herdr')


class DoctorCapabilities(unittest.TestCase):
    def setUp(self):
        guard.arm()
        self.addCleanup(guard.disarm)
        runtime = tempfile.TemporaryDirectory()
        self.addCleanup(runtime.cleanup)
        self.socket = socket.socket(socket.AF_UNIX)
        self.addCleanup(self.socket.close)
        self.display = Path(runtime.name) / 'wayland-1'
        self.socket.bind(str(self.display))
        self.enterContext(patch.dict(os.environ, {
            SIG: 'live', 'WAYLAND_DISPLAY': self.display.name, 'XDG_RUNTIME_DIR': runtime.name,
        }, clear=True))
        self.enterContext(patch.dict(sys.modules, {'gi': SimpleNamespace(require_version=lambda *_: None)}))
        self.replies = {
            tuple(INSTANCE): json.dumps([{'instance': 'live', 'wl_socket': self.display.name}]),
            tuple(ACTIVE): '{}',
            tuple(CLIENTS): '[{"mapped":true,"stableId":"a9"}]',
            ('systemctl', '--user', 'show-environment'): f'{SIG}=live\n',
            ('/selected/grim', '-h'): 'Usage: grim\n  -g <geometry> ...\n  -T <identifier> ...',
            tuple(BUS_OWNER): 'b true',
        }
        self.protocols = [('wl_seat', 9), (POINTER, 2), (KEYBOARD, 1), ('wl_output', 4), (SCREENCOPY, 1),
                          *((interface, 1) for interface in sorted(api.WINDOW_PROTOCOLS))]
        self.commands = []
        self.absent = set()
        self.enterContext(patch.object(api.shutil, 'which',
                                       side_effect=lambda name: None if name in self.absent else f'/selected/{name}'))
        self.enterContext(patch.object(control, 'helper_binary', return_value='/selected/ai-mirror-input'))
        self.enterContext(patch.object(ocr, 'languages', return_value=['eng']))
        self.enterContext(patch.object(api, '_doctor_confirmation_helper', return_value={}))
        self.switch = self.enterContext(patch.object(host, 'on_switch'))
        self.enterContext(patch.object(subprocess, 'run', side_effect=self.run_command))

    def run_command(self, argv, **kwargs):
        self.commands.append(argv)
        self.assertEqual(kwargs['timeout'], 2)
        if argv == ['wayland-info']:
            reply = self.replies.get(('wayland-info',), ''.join(
                f"interface: '{interface}', version: {version:2}, name: {number:2}\n"
                for number, (interface, version) in enumerate(self.protocols, 1)))
        else:
            self.assertIn(tuple(argv), self.replies)
            reply = self.replies[tuple(argv)]
        if isinstance(reply, Exception):
            raise reply
        if argv in (ACTIVE, CLIENTS, ['wayland-info']):
            self.assertEqual(kwargs['env'][SIG], 'live')
        return subprocess.CompletedProcess(argv, 0, reply, '')

    def expect(self, report, **statuses):
        self.assertEqual(set(report['capabilities']), set(CAPS))
        for name, status in statuses.items():
            result = report['capabilities'][name]
            self.assertEqual(result['status'], status, (name, result))
            self.assertTrue(result['reason'])

    def test_inventory_and_optional_prerequisites(self):
        self.protocols.insert(0, (POINTER, 1))
        report = api.run('doctor')
        self.assertTrue(report['ok'])
        self.expect(report, **dict.fromkeys(CAPS, 'available'))
        self.assertIn('v2', report['capabilities']['pointer']['reason'])
        self.assertEqual(self.commands.count(['wayland-info']), 1)
        self.assertIn(BUS_OWNER, self.commands)
        self.assertIn(['/selected/grim', '-h'], self.commands)
        self.switch.assert_not_called()

    def test_absent_virtual_keyboard_and_v1_pointer(self):
        self.protocols = [(name, version) for name, version in self.protocols
                          if name not in (POINTER, KEYBOARD)] + [(POINTER, 1)]
        report = api.doctor()
        self.expect(report, pointer='unsupported', keyboard='unsupported', monitor_capture='available')
        self.assertIn('v2 required', report['capabilities']['pointer']['reason'])

    def test_absent_seat_and_capture_extensions(self):
        self.protocols = [('wl_shm', 1), ('wl_output', 4), (POINTER, 2), (KEYBOARD, 1)]
        self.expect(api.doctor(), pointer='unsupported', keyboard='unsupported',
                    monitor_capture='unsupported', window_capture='unsupported')
        self.assertNotIn(CLIENTS, self.commands)

    def test_ext_only_monitor_capture_and_missing_stable_id(self):
        self.protocols = [(name, v) for name, v in self.protocols if name != SCREENCOPY]
        self.protocols.append((api.OUTPUT_SOURCE, 1))
        self.replies[tuple(CLIENTS)] = '[{"stableId":"not_hex"},{"mapped":false,"stableId":"a9"}]'
        report = api.doctor()
        self.expect(report, monitor_capture='available', window_capture='unavailable')
        self.assertIn('stable ID', report['capabilities']['window_capture']['reason'])

    def test_older_grim_supports_monitor_capture(self):
        self.replies[('/selected/grim', '-h')] = 'Usage: grim\n  -g <geometry> ...'
        self.expect(api.doctor(), monitor_capture='available', window_capture='unsupported')
        self.assertNotIn(CLIENTS, self.commands)

    def test_missing_optional_tools_are_distinguished(self):
        self.absent.update(('grim', 'herdr'))
        self.replies[tuple(BUS_OWNER)] = 'b false'
        report = api.doctor()
        self.assertIn('grim', report['missing'])
        self.expect(report, monitor_capture='unavailable', window_capture='unavailable',
                    a11y='unavailable', herdr='unavailable')

    def test_stale_signature_resolution_is_local_to_probes(self):
        os.environ[SIG] = 'stale'
        report = api.doctor()
        self.expect(report, pointer='available', window_capture='available')
        self.assertEqual(report['resolved'], {'from': 'stale', 'to': 'live'})
        self.assertEqual(os.environ[SIG], 'stale')
        self.switch.assert_not_called()

    def test_wrong_display_is_unavailable_before_wayland_probe(self):
        os.environ['WAYLAND_DISPLAY'] = 'wrong'
        report = api.doctor()
        self.expect(report, **dict.fromkeys(CAPS[:4], 'unavailable'))
        self.assertIn('does not match', report['capabilities']['pointer']['reason'])
        self.assertNotIn(['wayland-info'], self.commands)
        self.assertEqual(os.environ['WAYLAND_DISPLAY'], 'wrong')

    def test_inherited_wayland_fd_is_unavailable(self):
        os.environ['WAYLAND_SOCKET'] = '9'
        report = api.doctor()
        self.expect(report, **dict.fromkeys(CAPS[:4], 'unavailable'))
        self.assertIn('WAYLAND_SOCKET', report['capabilities']['pointer']['reason'])
        self.assertNotIn(['wayland-info'], self.commands)

    def test_matching_socket_path_without_a_socket_is_unavailable(self):
        self.display.unlink()
        self.display.write_text('stale')
        report = api.doctor()
        self.expect(report, **dict.fromkeys(CAPS[:4], 'unavailable'))
        self.assertIn('socket is unavailable', report['capabilities']['pointer']['reason'])
        self.assertNotIn(['wayland-info'], self.commands)

    def test_wayland_timeout_and_unknown_registry_are_unavailable(self):
        for reply in (subprocess.TimeoutExpired('wayland-info', 2), 'unrecognized registry'):
            with self.subTest(reply=reply):
                self.replies[('wayland-info',)] = reply
                self.expect(api.doctor(), **dict.fromkeys(CAPS[:4], 'unavailable'), a11y='available')

    def test_stable_id_timeout_only_affects_window_capture(self):
        self.replies[tuple(CLIENTS)] = subprocess.TimeoutExpired('hyprctl', 2)
        self.expect(api.doctor(), monitor_capture='available', window_capture='unavailable',
                    pointer='available', keyboard='available')


if __name__ == '__main__':
    unittest.main()
