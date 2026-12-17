"""Read-only Hyprland queries go over its socket, not through hyprctl processes (#146, O5).

No desktop: a fake compositor answers on a socket in the test's own runtime directory.
"""
import json
import os
import socket
import subprocess
import sys
import unittest
from pathlib import Path
from threading import Thread
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from ai_mirror import control, guard, host
from ai_mirror.input import encode

from test_invariants import Base, FakeHelper, grant

WINDOW = '0xa1'
LAYERS = {'DP-1': {'levels': {'2': [{'address': '0xb1', 'namespace': 'bar', 'x': 0, 'y': 0, 'w': 9, 'h': 9, 'pid': 1}]}}}
LOST = "Couldn't connect to /run/user/1000/hypr/old/.socket.sock"


def done(out='', err='', code=0):
    return subprocess.CompletedProcess([], code, out, err)


class Compositor(Base):
    def serve(self, replies, signature='test_sig'):
        """Answer each request from `replies`; a None reply leaves the caller waiting."""
        path = Path(os.environ['XDG_RUNTIME_DIR']) / 'hypr' / signature / '.socket.sock'
        path.parent.mkdir(parents=True)
        requests, held = [], []
        server = socket.socket(socket.AF_UNIX)
        server.bind(str(path))
        server.listen()

        def loop():
            while True:
                connection, _ = server.accept()
                request = connection.recv(64).decode()
                if request == 'stop':
                    return connection.close()
                requests.append(request)
                if replies[request] is None:
                    held.append(connection)
                    continue
                with connection:
                    try:
                        connection.sendall(replies[request].encode())
                    except OSError:
                        pass  # the client stops reading at its cap

        def stop():
            with socket.socket(socket.AF_UNIX) as client:
                client.connect(str(path))
                client.sendall(b'stop')
            thread.join(timeout=2)
            for connection in held:
                connection.close()
            server.close()
        thread = Thread(target=loop, daemon=True)
        thread.start()
        self.addCleanup(stop)
        return requests

    def no_spawn(self):
        for name in ('run', 'Popen'):
            self.enterContext(patch.object(subprocess, name, side_effect=AssertionError(f'subprocess.{name}')))

    def hyprctl(self, *results):
        """hyprctl as a subprocess; returns the argv of each call."""
        calls, results = [], list(results)

        def run(argv, **kw):
            calls.append(argv)
            return results.pop(0)
        self.enterContext(patch.object(subprocess, 'run', run))
        return calls


class Query(Compositor):
    def test_a_query_is_served_without_a_process(self):
        requests = self.serve({'j/layers': json.dumps(LAYERS)})
        self.no_spawn()
        self.assertEqual(json.loads(host.ctl('layers', '-j')), LAYERS)
        self.assertEqual(requests, ['j/layers'])

    def test_the_signature_comes_from_env_when_given(self):
        requests = self.serve({'j/clients': '[]'}, signature='other_sig')
        self.no_spawn()
        self.assertEqual(host.ctl('clients', '-j', env={**os.environ, host.SIG: 'other_sig'}), '[]')
        self.assertEqual(requests, ['j/clients'])

    def test_dispatch_never_uses_the_socket(self):
        requests = self.serve({})
        with self.assertRaises(guard.Blocked):
            host.ctl('dispatch', 'hl.dsp.focus({})')
        guard.disarm()  # subprocess.run is stubbed below
        calls = self.hyprctl(done('ok'), done('ok'))
        host.ctl('dispatch', 'hl.dsp.focus({})')
        host.ctl('dispatch', '-j')
        self.assertEqual([argv[:2] for argv in calls], [['hyprctl', 'dispatch']] * 2)
        self.assertEqual(requests, [])

    def test_a_silent_compositor_times_out_like_hyprctl_and_is_not_asked_twice(self):
        self.serve({'j/layers': None})
        self.no_spawn()
        with self.assertRaises(subprocess.TimeoutExpired):
            host.ctl('layers', '-j', timeout=0.1)

    def test_an_expired_budget_is_a_timeout(self):
        self.serve({'j/layers': '{}'})
        self.no_spawn()
        for budget in (0, -1):
            with self.subTest(budget), self.assertRaises(subprocess.TimeoutExpired):
                host.ctl('layers', '-j', timeout=budget)


class Fallback(Compositor):
    def test_a_reply_over_the_cap(self):
        requests = self.serve({'j/clients': '[' + ' ' * (256 * 1024) + ']'})
        calls = self.hyprctl(done('[]'))
        self.assertEqual(host.ctl('clients', '-j'), '[]')
        self.assertEqual((requests, calls), (['j/clients'], [['hyprctl', 'clients', '-j']]))

    def test_a_reply_at_the_cap_does_not(self):
        reply = '[' + ' ' * (256 * 1024 - 2) + ']'
        self.serve({'j/clients': reply})
        self.no_spawn()
        self.assertEqual(host.ctl('clients', '-j'), reply)

    def test_a_connection_closed_without_a_reply(self):
        requests = self.serve({'j/clients': ''})
        calls = self.hyprctl(done('[]'))
        self.assertEqual(host.ctl('clients', '-j'), '[]')
        self.assertEqual((requests, len(calls)), (['j/clients'], 1))

    def test_a_socket_file_left_by_a_dead_instance(self):
        path = Path(os.environ['XDG_RUNTIME_DIR']) / 'hypr' / 'test_sig' / '.socket.sock'
        path.parent.mkdir(parents=True)
        with socket.socket(socket.AF_UNIX) as server:
            server.bind(str(path))
        calls = self.hyprctl(done('[]'))
        self.assertEqual(host.ctl('clients', '-j'), '[]')
        self.assertEqual(len(calls), 1)

    def test_a_signature_that_is_not_a_plain_name_opens_no_socket(self):
        requests = self.serve({'j/clients': '["socket"]'})
        for signature in ('../hypr/test_sig', ''):
            calls = self.hyprctl(done('[]'))
            with self.subTest(signature), patch.dict(os.environ, {host.SIG: signature}):
                self.assertEqual(host.ctl('clients', '-j'), '[]')
                self.assertEqual(len(calls), 1)
        self.assertEqual(requests, [])

    def test_an_absent_socket_and_a_lost_reply_resolve_then_recheck(self):
        order = []
        calls = self.hyprctl(done(err=LOST, code=1), done('{}'))
        with patch.object(host, 'resolve', lambda timeout: order.append('resolve')):
            out = host.ctl('layers', '-j', before_retry=lambda: order.append('before_retry'))
        self.assertEqual((out, order, len(calls)), ('{}', ['resolve', 'before_retry'], 2))


class InputPath(Compositor):
    def test_typing_into_a_window_starts_no_process(self):
        requests = self.serve({'j/layers': json.dumps(LAYERS), 'j/clients': '[]',
                               'j/activewindow': json.dumps({'address': WINDOW})})
        generation = grant()['generation']
        requests.clear()
        self.no_spawn()
        lines = encode([{'type': 'type', 'text': 'ab'}, {'type': 'key', 'keys': ['ENTER']},
                        {'type': 'type', 'text': 'c'}])
        helper = FakeHelper()
        control.run_batch(lines, generation, helper, window=WINDOW)
        self.assertEqual([line for line in helper.sent if line != 'C'], lines)
        self.assertGreaterEqual(requests.count('j/activewindow'), len(lines))
        self.assertGreaterEqual(requests.count('j/layers'), len(lines))


if __name__ == '__main__':
    unittest.main()
