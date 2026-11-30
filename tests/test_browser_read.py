"""The browser bridge rejects mismatched peers, unarmed reads and malformed results."""
import contextlib
import io
import json
import os
import socket
import struct
import unittest
from unittest.mock import patch

from test_invariants import Base, grant
from ai_mirror import api, browser, control, mcp

DOCUMENT = {'tab': 7, 'window': 8, 'document': 'a' * 32}
ENROLLMENT = {'pid': 9, 'start': '10', 'profile': '/private/chromium'}
VIEW = ('0x123', '18000001', '1', 1, 0, 40, 800, 560)


class BrowserAccess(Base):
    def setUp(self):
        super().setUp()
        self.config = control.root() / 'config'
        environment = patch.dict(os.environ, {'XDG_CONFIG_HOME': str(self.config)})
        environment.start()
        self.addCleanup(environment.stop)

    def enable(self):
        path = self.config / 'ai-mirror/browser-enabled'
        path.parent.mkdir(parents=True)
        path.write_text('1\n')

    def test_discovery_and_direct_access_follow_the_opt_in(self):
        protocol = mcp.Protocol()
        protocol.dispatch('initialize', {'protocolVersion': '2025-11-25'}, None)
        list_tools = lambda: protocol.dispatch('tools/list', {}, None)['tools']
        self.assertFalse(browser.enabled())
        self.assertNotIn('browser_read', {tool['name'] for tool in list_tools()})
        refused = mcp.call_tool('browser_read', {'generation': 1})
        self.assertTrue(refused['isError'])
        self.enable()
        exposed = [tool for tool in list_tools() if tool['name'] == 'browser_read']
        self.assertEqual(set(exposed[0]['inputSchema']['properties']), {'generation'})
        with self.assertRaisesRegex(control.MirrorError, 'only through MCP'):
            api.run('browser_read', {'generation': 1})
        self.assertIn('terminal_read', mcp.SPECS)

    def test_local_arm_ticket_is_valid_only_in_its_exact_off_generation(self):
        with patch.object(browser, '_enrollment', return_value=ENROLLMENT):
            browser._prepare_arm()
            browser._consume_arm(ENROLLMENT)
            with self.assertRaisesRegex(control.MirrorError, 'not_owner'):
                browser._consume_arm(ENROLLMENT)
            browser._prepare_arm()
            control.set_owner('agent', 'human')
            with self.assertRaisesRegex(control.MirrorError, 'not_owner'):
                browser._consume_arm(ENROLLMENT)
            control.set_owner('off', 'human')
            with self.assertRaisesRegex(control.MirrorError, 'not_owner'):
                browser._consume_arm(ENROLLMENT)

    def test_active_mcp_holder_cannot_prepare_or_use_an_arm_ticket(self):
        identity = {'pid': os.getpid(), 'start': control.proc_start(os.getpid())}
        with patch.object(browser, '_enrollment', return_value=ENROLLMENT), patch.object(control, 'SERVER', identity):
            browser._prepare_arm()
            on = grant()
            with self.assertRaisesRegex(control.MirrorError, 'not_owner'):
                browser._prepare_arm()
            with self.assertRaisesRegex(control.MirrorError, 'not_owner'):
                browser._consume_arm(ENROLLMENT)
            self.assertEqual(control.read_state(), on)

    def test_pause_reaches_neither_browser_socket_nor_browser_observation(self):
        self.enable()
        control.set_observation_policy('paused')
        with patch.object(browser, 'read') as read:
            refused = mcp.call_tool('browser_read', {'generation': 1})
        read.assert_not_called()
        self.assertEqual(json.loads(refused['content'][0]['text'])['code'], 'observation_denied')

    def test_unregistered_or_stale_holder_is_refused_before_enrollment(self):
        self.enable()
        with patch.object(browser, '_enrollment') as enrollment:
            with self.assertRaisesRegex(control.MirrorError, 'not_owner'):
                browser.read(1, lambda: True)
            identity = {'pid': os.getpid(), 'start': control.proc_start(os.getpid())}
            with patch.object(control, 'SERVER', identity):
                generation = grant()['generation']
                with self.assertRaisesRegex(control.MirrorError, 'stale_generation'):
                    browser.read(generation + 1, lambda: True)
        enrollment.assert_not_called()


class Bridge(Base):
    def setUp(self):
        super().setUp()
        caller = {'pid': os.getpid(), 'start': control.proc_start(os.getpid())}
        patcher = patch.object(control, 'SERVER', caller)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.generation = grant()['generation']

    @contextlib.contextmanager
    def request(self, payload):
        left, right = socket.socketpair()
        with left as native, right as mcp_client:
            mcp_client.sendall(browser._frame(payload))
            yield native, mcp_client

    def native_roundtrip(self, transform=None, before_reply=None):
        request = {'op': 'read', 'generation': self.generation}
        with self.request(request) as (native, mcp_client):
            stdin, extension = os.pipe()
            self.addCleanup(os.close, stdin)
            self.addCleanup(os.close, extension)

            class Output(io.BytesIO):
                def flush(output):
                    command = json.loads(output.getvalue()[4:])
                    self.assertEqual(command['op'], 'read')
                    message = {'op': 'result', 'nonce': command['nonce'], **DOCUMENT,
                               'body': {'text': 'Visible 🌱', 'truncated': False}}
                    if before_reply:
                        before_reply()
                    os.write(extension, browser._frame(transform(message) if transform else message))

            with patch.object(browser, '_browser_scope', return_value=VIEW):
                browser._native_request(native, stdin, Output(), ENROLLMENT, VIEW, DOCUMENT)
            return browser._receive(mcp_client.fileno(), browser.FRAME_LIMIT)

    def test_native_checks_document_and_roundtrips_only_bounded_text(self):
        self.assertEqual(self.native_roundtrip(), {'text': 'Visible 🌱', 'truncated': False})
        with self.assertRaisesRegex(ValueError, 'invalid browser reply'):
            self.native_roundtrip(lambda message: message | {'document': 'b' * 32})

    def test_native_refuses_a_live_foreign_holder_before_writing(self):
        state = control.read_state()
        other = {'pid': os.getppid(), 'start': control.proc_start(os.getppid())}
        control._write({**state, 'held_by': other})
        with self.request({'op': 'read', 'generation': self.generation}) as (native, _), \
                self.assertRaisesRegex(control.MirrorError, 'not_owner'):
            browser._native_request(native, None, None, ENROLLMENT, VIEW, DOCUMENT)

    def test_native_refuses_a_grant_or_policy_change_during_read(self):
        def pause_and_resume():
            control.set_observation_policy('paused')
            control.set_observation_policy('resume')

        with self.assertRaisesRegex(control.MirrorError, 'observation_denied'):
            self.native_roundtrip(before_reply=pause_and_resume)
        with self.assertRaisesRegex(control.MirrorError, 'not_owner'):
            self.native_roundtrip(before_reply=lambda: control.set_owner('off', 'human'))

    def test_scope_change_and_malformed_request_precede_native_write(self):
        for request in ({'op': 'read', 'generation': self.generation, 'tab': 8},
                        {'op': 'other', 'generation': self.generation}):
            with self.request(request) as (native, _), self.assertRaises(ValueError):
                browser._native_request(native, None, None, ENROLLMENT, VIEW, DOCUMENT)
        with self.request({'op': 'read', 'generation': self.generation}) as (native, _), \
                patch.object(browser, '_browser_scope', return_value=VIEW[:-1] + (10,)), \
                self.assertRaisesRegex(control.MirrorError, 'unavailable'):
            browser._native_request(native, None, None, ENROLLMENT, VIEW, DOCUMENT)

    def test_framing_refuses_oversize_malformed_and_timed_out_messages(self):
        left, right = socket.socketpair()
        with left, right:
            left.sendall(struct.pack('=I', 1025))
            with self.assertRaisesRegex(ValueError, 'length'):
                browser._receive(right.fileno(), 1024)
            left.sendall(struct.pack('=I', 2) + b'[]')
            with self.assertRaisesRegex(ValueError, 'frame'):
                browser._receive(right.fileno(), 1024)
            with patch.object(browser, 'TIMEOUT', 0.01), self.assertRaises(TimeoutError):
                browser._receive(right.fileno(), 1024)
        self.assertEqual(browser._body({'text': '🌱' * 16384, 'truncated': True})['truncated'], True)
        with self.assertRaisesRegex(ValueError, 'text'):
            browser._body({'text': '🌱' * 16385, 'truncated': True})
