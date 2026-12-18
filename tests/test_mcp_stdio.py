"""StdIO wire tests using the published MCP 2026-07-28 revision and 2025-era handshakes."""
import contextlib
import io
import json
import os
from pathlib import Path
import select
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from ai_mirror import api, cli, control, host, mcp

SERVER = Path(__file__).with_name('mcp_stdio_server.py')
MODERN = {'io.modelcontextprotocol/protocolVersion': '2026-07-28',
          'io.modelcontextprotocol/clientCapabilities': {}}


class StdioTests(unittest.TestCase):
    def setUp(self):
        runtime = tempfile.TemporaryDirectory()
        self.addCleanup(runtime.cleanup)
        self.runtime = Path(runtime.name)
        self.process = subprocess.Popen([sys.executable, str(SERVER), runtime.name],
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.PIPE)
        self.addCleanup(self.cleanup_process)
        self.output = b''

    def cleanup_process(self):
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait(timeout=5)
        for stream in (self.process.stdin, self.process.stdout, self.process.stderr):
            stream.close()

    def send(self, *messages):
        data = b''.join(json.dumps({'jsonrpc': '2.0', **message}).encode() + b'\n'
                        for message in messages)
        self.process.stdin.write(data)
        self.process.stdin.flush()

    def receive(self):
        fd = self.process.stdout
        end = time.monotonic() + 3
        while b'\n' not in self.output:
            remaining = max(end - time.monotonic(), 0)
            self.assertTrue(select.select([fd], [], [], remaining)[0], 'No response on stdout')
            data = os.read(fd.fileno(), 65536)
            self.assertTrue(data, 'Unexpected end of stdout')
            self.output += data
        response, self.output = self.output.split(b'\n', 1)
        return json.loads(response.decode('utf-8'))

    def request(self, method, params=None, request_id=1):
        self.send({'id': request_id, 'method': method, 'params': params or {}})
        response = self.receive()
        self.assertEqual(response['id'], request_id)
        self.assertEqual(response['jsonrpc'], '2.0')
        return response

    def legacy(self, version='2025-11-25'):
        result = self.request('initialize', {'protocolVersion': version})['result']
        self.send({'method': 'notifications/initialized'})
        return result

    def close(self):
        if not self.process.stdin.closed:
            self.process.stdin.close()
        self.assertEqual(self.process.wait(timeout=3), 0)
        self.assertEqual(self.process.stderr.read(), b'')
        self.assertEqual(self.output + self.process.stdout.read(), b'')
        self.assertEqual(list((self.runtime / 'ai-mirror' / 'mcp.d').iterdir()), [])

    def effects(self):
        log = self.runtime / 'effects.log'
        return log.read_text().splitlines() if log.exists() else []

    def until_effect(self, marker):
        end = time.monotonic() + 3
        while marker not in self.effects() and time.monotonic() < end:
            time.sleep(0.01)
        self.assertIn(marker, self.effects())

    def wait_message(self, request_id, layer):
        return {'id': request_id, 'method': 'tools/call',
                'params': {'name': 'wait', 'arguments': {'layer': layer}}}

    def cancel_message(self, request_id):
        return {'method': 'notifications/cancelled', 'params': {'requestId': request_id}}

    def state(self):
        return json.loads((self.runtime / 'ai-mirror' / 'state.json').read_text())

    def grant(self):
        request = self.request('tools/call', {'name': 'control', 'arguments': {'mode': 'agent'}})
        self.assertEqual(json.loads(request['result']['content'][0]['text'])['owner'], 'pending')
        self.send(self.wait_message(2, 'grant'))
        self.assertEqual(self.receive()['id'], 2)
        self.assertEqual(self.state()['held_by']['pid'], self.process.pid)

    def test_modern_discovery_and_wire_errors(self):
        meta = {'_meta': MODERN}
        response = self.request('server/discover', meta)['result']
        self.assertEqual(response['resultType'], 'complete')
        self.assertEqual(response['supportedVersions'], list(mcp.SUPPORTED_VERSIONS))
        self.assertEqual(response['_meta']['io.modelcontextprotocol/serverInfo']['name'], 'ai-mirror')
        self.assertEqual(response['capabilities'], {'tools': {}})
        self.assertEqual((response['ttlMs'], response['cacheScope']), (0, 'public'))
        bad_version = {'_meta': {**MODERN, 'io.modelcontextprotocol/protocolVersion': '2099-01-01'}}
        error = self.request('tools/list', bad_version)['error']
        self.assertEqual(error, {'code': -32022, 'message': 'Unsupported protocol version',
                                 'data': {'supported': list(mcp.SUPPORTED_VERSIONS), 'requested': '2099-01-01'}})
        self.assertEqual(self.request('tools/list', {'_meta': {
            'io.modelcontextprotocol/protocolVersion': '2026-07-28'}})['error']['code'], -32602)
        for method in ('initialize', 'ping'):
            self.assertEqual(self.request(method, meta)['error']['code'], -32601)
        result = self.request('tools/list', meta)['result']
        self.assertEqual(result['resultType'], 'complete')
        self.assertEqual({tool['name'] for tool in result['tools']}, set(mcp.SPECS) - {'browser_read'})
        self.assertEqual((result['ttlMs'], result['cacheScope']), (0, 'public'))
        self.assertEqual(self.request('tools/call', {**meta, 'name': 'missing'})['error']['code'], -32602)
        self.assertEqual(self.request('tools/call', {**meta, 'name': 'wait', 'arguments': []})['error']['code'], -32602)
        error_result = self.request('tools/call', {**meta, 'name': 'wait', 'arguments': {'layer': 1}})['result']
        self.assertTrue(error_result['isError'])
        self.assertEqual(error_result['resultType'], 'complete')
        result = self.request('tools/call', {**meta, 'name': 'screenshot'})['result']
        self.assertEqual([item['type'] for item in result['content']], ['text', 'image'])
        self.assertEqual(result['content'][1]['mimeType'], 'image/png')
        self.assertEqual(self.request('tools/list')['error']['code'], -32602)
        self.assertEqual(self.request('initialize', {'protocolVersion': '2025-11-25'})['error']['code'], -32602)
        self.process.stdin.write(b'{malformed json\n')
        self.process.stdin.flush()
        bad = self.receive()
        self.assertEqual(bad['error']['code'], -32700)
        self.assertNotIn('id', bad)
        self.close()

    def test_modern_can_send_a_tool_request_without_discover(self):
        result = self.request('tools/list', {'_meta': MODERN})['result']
        self.assertEqual(result['resultType'], 'complete')
        self.close()

    def test_ordinary_discovery_and_calls_keep_control_manual(self):
        meta = {'_meta': MODERN}
        instructions = self.request('server/discover', meta)['result']['instructions']
        self.assertIn('ask the person at the keyboard', instructions)
        tools = self.request('tools/list', meta)['result']['tools']
        spec = next(tool for tool in tools if tool['name'] == 'control')
        self.assertIn('dialog', spec['description'])
        self.assertEqual(spec['inputSchema'], {
            'type': 'object', 'properties': {'mode': {'type': 'string', 'enum': ['agent', 'off', 'handoff']},
                'reason': {'type': 'string', 'maxLength': 120}, 'limit': {'type': 'integer', 'minimum': 30, 'maximum': 300}},
            'required': ['mode'], 'additionalProperties': False})
        for args in ({'mode': 'arm'}, {'mode': 'agent', 'authorization': 'remote-policy'},
                     {'mode': 'agent', 'unattended': True}, {'mode': 'agent', 'policy_path': '/tmp/policy'}):
            with self.subTest(args=args):
                result = self.request('tools/call', {**meta, 'name': 'control', 'arguments': args})['result']
                self.assertTrue(result['isError'])
                self.assertEqual(json.loads(result['content'][0]['text'])['code'], 'ValueError')
        self.assertFalse((self.runtime / 'ai-mirror' / 'state.json').exists())
        self.close()

    def test_discovery_leaves_legacy_fallback_open(self):
        self.request('server/discover', {'_meta': MODERN})
        result = self.legacy('2024-01-01')
        self.assertEqual(result['protocolVersion'], '2025-11-25')
        self.assertEqual(result['serverInfo']['name'], 'ai-mirror')
        self.assertNotIn('_meta', self.request('tools/list')['result'])
        self.assertEqual(self.request('tools/list', {'_meta': MODERN})['error']['code'], -32600)
        self.assertEqual(self.request('missing')['error']['code'], -32601)
        self.assertTrue(self.request('tools/call', {'name': 'missing'})['result']['isError'])
        self.close()

    def test_earlier_legacy_revisions_negotiate(self):
        for version in mcp.LEGACY_VERSIONS:
            with self.subTest(version=version):
                protocol = mcp.Protocol()
                self.assertEqual(protocol.dispatch('initialize', {'protocolVersion': version}, None)
                                 ['protocolVersion'], version)

    def test_max_clipboard_text_with_json_escaping_fits(self):
        self.legacy()
        params = {'name': 'clipboard', 'arguments': {'action': 'write', 'text': '\x00' * (1 << 20)}}
        result = self.request('tools/call', params)['result']
        self.assertEqual(json.loads(result['content'][0]['text']), {'bytes': 1 << 20})
        self.close()

    def test_cancellation_order_and_duplicate_ids(self):
        self.legacy()
        self.send(self.wait_message(2, 'block'))
        self.until_effect('block')
        self.send(self.wait_message(2, 'duplicate'),
                  self.wait_message(3, 'first'),
                  self.wait_message(4, 'skip'),
                  self.wait_message(5, 'last'),
                  self.cancel_message('2'),
                  self.cancel_message(4),
                  {'method': 'tools/call', 'params': {'name': 'wait', 'arguments': {'layer': 'notification'}}})
        self.assertFalse(select.select([self.process.stdout], [], [], 0.08)[0])
        self.send(self.cancel_message(2))
        self.assertEqual([self.receive()['id'], self.receive()['id']], [3, 5])
        self.assertEqual(self.effects(), ['block', 'cancelled', 'first', 'last'])
        self.close()

    def test_eof_releases_an_unanswered_request(self):
        self.legacy()
        result = self.request('tools/call', {'name': 'control', 'arguments': {'mode': 'agent'}})
        self.assertEqual(json.loads(result['result']['content'][0]['text'])['owner'], 'pending')
        self.close()
        self.assertEqual(self.state()['owner'], 'off')

    def test_closed_stdout_releases_grant_with_stdin_still_open(self):
        self.legacy()
        self.grant()
        self.process.stdout.close()
        self.send({'id': 3, 'method': 'ping'})
        self.assertEqual(self.process.wait(timeout=3), 0)
        self.assertEqual(self.process.stderr.read(), b'')
        self.assertEqual(self.state()['owner'], 'off')

    def test_eof_cancels_inflight_and_drops_queued_work(self):
        self.legacy()
        self.grant()
        self.send(self.wait_message(3, 'block'))
        self.until_effect('block')
        self.send(self.wait_message(4, 'skip'))
        self.close()
        self.assertIn('cancelled', self.effects())
        self.assertNotIn('skip', self.effects())
        self.assertEqual(self.state()['owner'], 'off')

    def test_full_queue_accepts_cancellation_then_overflow_closes(self):
        self.legacy()
        self.grant()
        self.send(self.wait_message(3, 'block'))
        self.until_effect('block')
        self.send(*(self.wait_message(i, str(i)) for i in range(4, 4 + mcp.MAX_PENDING)),
                  self.cancel_message(3))
        for i in range(4, 4 + mcp.MAX_PENDING):
            self.assertEqual(self.receive()['id'], i)
        self.send(self.wait_message(30, 'block-again'))
        self.until_effect('block-again')
        self.send(*(self.wait_message(i, 'skip') for i in range(31, 32 + mcp.MAX_PENDING)))
        self.assertEqual(self.process.wait(timeout=3), 0)
        self.close()
        self.assertEqual(self.effects().count('cancelled'), 2)
        self.assertNotIn('skip', self.effects())
        self.assertEqual(self.state()['owner'], 'off')

    def test_byte_limit_cancels_inflight_and_releases_grant(self):
        self.legacy()
        self.grant()
        self.send(self.wait_message(3, 'block'))
        self.until_effect('block')
        # Each request fits within 8 MiB. The third puts the queue over 16 MiB.
        for request_id in (4, 5, 6):
            self.send({'id': request_id, 'method': 'ping', 'params': {'padding': 'x' * (6 << 20)}})
        self.assertEqual(self.process.wait(timeout=3), 0)
        self.close()
        self.assertIn('cancelled', self.effects())
        self.assertEqual(self.state()['owner'], 'off')

    def test_oversized_line_cancels_inflight_and_releases_grant(self):
        self.legacy()
        self.grant()
        self.send(self.wait_message(3, 'block'))
        self.until_effect('block')
        try:
            self.process.stdin.write(b'x' * (mcp.MAX_LINE + 1))
            self.process.stdin.flush()
        except BrokenPipeError:
            pass
        self.assertEqual(self.process.wait(timeout=3), 0)
        self.close()
        self.assertIn('cancelled', self.effects())
        self.assertEqual(self.state()['owner'], 'off')

    def test_kill_switch_releases_grant_while_waiting(self):
        self.legacy()
        self.grant()
        self.send(self.wait_message(3, 'block'))
        self.until_effect('block')
        with (patch.dict(os.environ, {'XDG_RUNTIME_DIR': str(self.runtime)}),
              patch.object(control, '_instance_running', return_value=True)):
            control.set_owner('off', 'human')
        response = self.receive()
        self.assertEqual(response['id'], 3)
        self.assertTrue(response['result']['isError'])
        self.assertIn('cancelled', self.effects())
        self.assertIn('abort', self.effects())
        self.assertEqual(self.state()['owner'], 'off')
        self.close()


class UnattendedEntrypoints(unittest.TestCase):
    def setUp(self):
        self.runtime = Path(self.enterContext(tempfile.TemporaryDirectory()))
        config = self.runtime / 'desktop-config'
        self.enterContext(patch.dict(os.environ, {'XDG_RUNTIME_DIR': str(self.runtime),
                                                'XDG_CONFIG_HOME': str(config)}, clear=True))
        self.policy = config / api.UNATTENDED_POLICY
        self.policy.parent.mkdir(parents=True)
        self.policy.touch()

    def test_only_human_dispatch_can_arm_from_an_independent_shell(self):
        wayland = self.runtime / 'wayland-1'
        live = {'fixture': {'wl_socket': str(wayland)}}
        with (socket.socket(socket.AF_UNIX) as display,
              patch.object(host, '_live_instances', return_value=live) as instances,
              patch.object(host, 'ctl') as ctl,
              patch.object(control, '_instance_running', return_value=True),
              contextlib.redirect_stdout(io.StringIO()) as out):
            display.bind(str(wayland))
            display.listen()
            for caller in ('agent', 'observer'):
                with self.assertRaisesRegex(control.MirrorError, 'not_owner'):
                    api.run('control', {'mode': 'arm'}, by=caller)
            instances.assert_not_called()
            self.assertEqual(cli.main(['control', 'arm']), 0)
            self.assertEqual(json.loads(out.getvalue())['armed_instance'], 'fixture')
            self.assertEqual(os.environ[host.SIG], 'fixture')
            self.assertEqual(os.environ['WAYLAND_DISPLAY'], 'wayland-1')
            self.assertEqual(ctl.call_args.kwargs['env'][host.SIG], 'fixture')

    def test_dedicated_startup_rejects_missing_policy_and_unresolved_display(self):
        outside = self.runtime / 'outside'
        selected = self.runtime / 'selected'
        selected.mkdir()
        os.environ['XDG_RUNTIME_DIR'] = str(selected)
        cases = (
            ({'fixture': {}, 'other': {}}, 'exactly one live instance'),
            ({'fixture': {'wl_socket': str(outside)}}, 'inside the selected runtime'),
            ({'fixture': {'wl_socket': 'missing'}}, 'inside the selected runtime'),
        )
        with socket.socket(socket.AF_UNIX) as display:
            display.bind(str(outside))
            display.listen()
            for instances, error in cases:
                with (self.subTest(error=error), patch.object(host, '_live_instances', return_value=instances),
                      patch.object(control, 'register_server') as register,
                      contextlib.redirect_stderr(io.StringIO()) as stderr):
                    self.assertEqual(cli.main(['_mcp-unattended', str(self.policy)]), 1)
                    self.assertIn(error, stderr.getvalue())
                    register.assert_not_called()

        self.policy.unlink()
        with (patch.object(host, 'resolve') as resolve, contextlib.redirect_stderr(io.StringIO()) as stderr):
            self.assertEqual(cli.main(['_mcp-unattended', str(self.policy)]), 1)
            self.assertIn('remote_policy', stderr.getvalue())
            resolve.assert_not_called()

    def test_dedicated_protocol_uses_the_internal_policy_and_rechecks_it(self):
        capability = (self.policy, 'fixture')
        protocol = mcp.Protocol(unattended=capability)
        meta = {'_meta': MODERN}
        info = protocol.dispatch('server/discover', meta, None)
        self.assertIn('armed this live session', info['instructions'])
        tools = protocol.dispatch('tools/list', meta, None)['tools']
        spec = next(tool for tool in tools if tool['name'] == 'control')
        self.assertIn('returns the grant directly', spec['description'])
        self.assertEqual(spec['inputSchema'], mcp.SPECS['control']['inputSchema'])
        call = {**meta, 'name': 'control', 'arguments': {'mode': 'agent'}}
        with patch.object(control, 'set_owner', return_value={'owner': 'agent'}) as request:
            self.assertFalse(protocol.dispatch('tools/call', call, None)['isError'])
            request.assert_called_once_with('agent', 'agent', unattended=capability)
        self.policy.unlink()
        control.set_observation_policy('paused')
        result = protocol.dispatch('tools/call', call, None)
        self.assertTrue(result['isError'])
        self.assertEqual(json.loads(result['content'][0]['text'])['code'], 'remote_policy')
        self.assertEqual(control.read_state()['owner'], 'off')


if __name__ == '__main__':
    unittest.main()
