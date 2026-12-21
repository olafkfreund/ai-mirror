"""The local observation preference is independent of an input grant."""
import base64
import contextlib
import io
import json
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_invariants import Base, grant
from ai_mirror import a11y, api, audio, cli, control, events, host, mcp, playback, wait


class LocalObservationPolicy(Base):
    def path(self):
        return control.root() / 'observation.json'

    def cli(self, *args):
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = cli.main(list(args))
        self.assertEqual(code, 0, stdout.getvalue())
        return json.loads(stdout.getvalue())

    def test_missing_policy_upgrades_to_normal_without_writing_a_file(self):
        self.assertEqual(self.cli('observation'), {'mode': 'normal', 'revision': 0,
                                                   'resume_mode': 'normal'})
        self.assertFalse(self.path().exists())

    def test_cli_pauses_and_resumes_the_selected_mode(self):
        selected = self.cli('observation', 'grant-only')
        paused = self.cli('observation', 'paused')
        repeated = self.cli('observation', 'paused')
        resumed = self.cli('observation', 'resume')
        self.assertEqual(paused, {'mode': 'paused', 'revision': selected['revision'] + 1,
                                  'resume_mode': 'grant-only'})
        self.assertEqual(repeated, paused | {'revision': paused['revision'] + 1})
        self.assertEqual(resumed, selected | {'revision': repeated['revision'] + 1})
        self.assertEqual(json.loads(self.path().read_text()), resumed)
        self.assertEqual(self.path().stat().st_mode & 0o777, 0o600)

    def test_invalid_or_unreadable_policy_is_paused(self):
        denied = {'mode': 'paused', 'revision': None, 'resume_mode': None}
        for raw in ('{', '[]', '{"mode":"anything"}',
                    '{"mode":"normal","revision":true,"resume_mode":"normal"}',
                    '{"mode":"normal","revision":1,"resume_mode":"grant-only"}'):
            with self.subTest(raw=raw):
                self.path().write_text(raw)
                self.assertEqual(control.read_observation_policy(), denied)
        self.path().unlink()
        self.path().mkdir()
        self.assertEqual(control.read_observation_policy(), denied)

    def test_repair_requires_an_explicit_mode_and_a_fresh_revision(self):
        old = self.cli('observation', 'normal')
        self.path().write_text('{')
        with self.assertRaisesRegex(control.MirrorError, 'choose normal or grant-only'):
            api.run('observation', {'mode': 'resume'})
        repaired = self.cli('observation', 'normal')
        self.assertGreater(repaired['revision'], old['revision'])

    def test_invalid_mode_is_rejected_at_api_and_cli(self):
        with self.assertRaises(ValueError):
            api.run('observation', {'mode': 'allow'})
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            cli.main(['observation', 'allow'])
        self.assertFalse(self.path().exists())

    def test_unadvertised_mcp_operation_cannot_read_or_set_policy(self):
        self.assertNotIn('observation', mcp.SPECS)
        protocol = mcp.Protocol()
        protocol.handle({'id': 0, 'method': 'initialize', 'params': {'protocolVersion': '2025-11-25'}})
        with patch.object(control, 'set_observation_policy') as setter, \
                patch.object(control, 'read_observation_policy') as reader:
            for arguments in ({}, {'mode': 'normal'}):
                response = protocol.handle({
                    'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                    'params': {'name': 'observation', 'arguments': arguments},
                })['result']
                self.assertTrue(response['isError'])
                self.assertEqual(json.loads(response['content'][0]['text'])['code'], 'not_owner')
                with self.assertRaisesRegex(control.MirrorError, 'not_owner'):
                    api.run('observation', arguments, by='agent')
        setter.assert_not_called()
        reader.assert_not_called()

    def test_pause_leaves_existing_grant_in_place_and_human_stop_works(self):
        state = grant()
        self.cli('observation', 'paused')
        self.assertEqual(control.read_state(), state)
        off = self.cli('control', 'off')
        self.assertEqual((off['owner'], off['generation']), ('off', state['generation'] + 1))
        self.assertEqual(self.cli('observation')['mode'], 'paused')

    def test_bar_toggle_and_control_use_independent_commands(self):
        plugin = Path(__file__).resolve().parents[1] / 'plugin'
        widget = (plugin / 'Widget.qml').read_text()
        command = (plugin / 'AgentCommand.qml').read_text()
        self.assertIn('/ai-mirror/observation.json', widget)
        self.assertIn('visible: root.observationMode === "paused"', widget)
        self.assertIn('if (mouseButton === Qt.LeftButton)\n        command.run(["control", root.on ? "off" : "agent"])', widget)
        self.assertIn('observationCommand.toggleObservation', widget)
        self.assertIn('run(["observation", paused ? "resume" : "paused"])', command)


SECRET = 'synthetic desktop secret'
READS = {
    'screenshot': {}, 'windows': {}, 'a11y_tree': {}, 'a11y_find': {}, 'ocr': {'region': [1, 2, 3, 4]},
    'terminal_read': {'window': '0x1', 'generation': 7}, 'index': {}, 'wait': {'layer': 'panel'},
    'events': {}, 'shell_state': {}, 'clipboard': {'action': 'read'}, 'point': {'name': 'Save'},
}


class MCPFixtures(Base):
    def setUp(self):
        super().setUp()
        self.server = {'pid': os.getpid(), 'start': control.proc_start(os.getpid())}
        for patcher in (patch.object(control, 'SERVER', self.server), patch.dict(mcp.FRAMES, {}, clear=True),
                        patch.object(mcp, 'COMPARISON', None)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def result(self, tool, arguments, error=False):
        response = mcp.call_tool(tool, arguments)
        self.assertEqual(response['isError'], error, response)
        return json.loads(response['content'][0]['text'])

    def cycle(self):
        control.set_observation_policy('paused')
        control.set_observation_policy('resume')

    def capture(self, dest, *args, **kwargs):
        dest.write_bytes(SECRET.encode())
        return {'path': str(dest), 'generation': 7, 'owner': 'agent', 'width': 20, 'height': 20,
                'region': [0, 0, 20, 20], 'output': 'DP-1'}

class ObservationDelivery(MCPFixtures):
    def test_paused_does_not_call_any_content_reader_or_watch(self):
        control.set_observation_policy('paused')
        self.assertEqual(set(READS), (mcp.OBSERVATION_READS - {'browser_read'}) | {'clipboard'})
        with patch.object(api, 'run') as run, patch.object(control, 'watch') as watch:
            for tool, args in READS.items():
                with self.subTest(tool=tool):
                    self.assertEqual(self.result(tool, args, error=True)['code'], 'observation_denied')
            invalid_compare = {'compare': True, 'window': '0x1', 'generation': 7}
            self.assertEqual(self.result('screenshot', invalid_compare, error=True)['code'], 'observation_denied')
        run.assert_not_called()
        watch.assert_not_called()

    def test_normal_delivers_every_content_tool_other_than_the_separately_tested_capture(self):
        for tool, args in READS.items():
            if tool != 'screenshot':
                payload = {'private': SECRET}
                if tool in ('a11y_tree', 'a11y_find'):
                    payload.update(nodes=[], generation=0)
                with self.subTest(tool=tool), patch.object(api, 'run', return_value=payload):
                    self.assertEqual(self.result(tool, args), payload)

    def test_grant_only_refuses_absent_foreign_and_stale_holders(self):
        control.set_observation_policy('grant-only')
        on = {'owner': 'agent', 'generation': 7, 'held_by': self.server}

        def holds(state, *, mcp):
            self.assertTrue(mcp)
            return state.get('owner') == 'agent' and state.get('held_by') == self.server

        for state, generation, allowed in (({'owner': 'off'}, 7, False), (on | {'held_by': None}, 7, False),
                                            (on | {'held_by': {'pid': 999}}, 7, False),
                                            (on, 6, False), (on, 7, True)):
            with self.subTest(state=state, generation=generation), \
                    patch.object(control, '_load', return_value=state), \
                    patch.object(control, 'holds_grant', holds, create=True), \
                    patch.object(api, 'run', return_value={'private': SECRET}) as invoke:
                result = self.result('terminal_read', {'window': '0x1', 'generation': generation},
                                     error=not allowed)
                if allowed:
                    self.assertEqual(result, {'private': SECRET})
                else:
                    self.assertEqual(result['code'], 'observation_denied')
                    invoke.assert_not_called()

    def test_grant_only_rechecks_the_admitted_generation_before_delivery(self):
        control.set_observation_policy('grant-only')
        state = {'owner': 'agent', 'generation': 7, 'held_by': self.server}

        def run(*args, **kwargs):
            state['generation'] += 1
            return {'private': SECRET}

        with patch.object(control, '_load', side_effect=lambda: dict(state)), \
                patch.object(control, 'holds_grant', return_value=True, create=True), \
                patch.object(api, 'run', run):
            result = self.result('windows', {}, error=True)
        self.assertEqual(result['code'], 'observation_denied')
        self.assertNotIn(SECRET, json.dumps(result))

    def test_pause_and_resume_during_read_hide_success_and_exception(self):
        def read(*args, **kwargs):
            self.cycle()
            return {'private': SECRET}

        def broken(*args, **kwargs):
            self.cycle()
            raise control.MirrorError('unavailable', SECRET, {'private': SECRET})

        for backend in (read, broken):
            with self.subTest(backend=backend), patch.object(api, 'run', backend):
                result = self.result('windows', {}, error=True)
                self.assertEqual(result['code'], 'observation_denied')
                self.assertNotIn(SECRET, json.dumps(result))

    def test_exception_is_rechecked_after_serializing(self):
        original = mcp.text

        def serialize(result):
            if SECRET in result.get('message', ''):
                self.cycle()
            return original(result)

        with patch.object(api, 'run', side_effect=RuntimeError(SECRET)), patch.object(mcp, 'text', serialize):
            result = self.result('windows', {}, error=True)
        self.assertEqual(result['code'], 'observation_denied')
        self.assertNotIn(SECRET, json.dumps(result))

    def test_status_and_control_leave_desktop_details_out_while_paused(self):
        control.set_observation_policy('paused')
        with patch.object(host, 'monitors', side_effect=AssertionError('queried desktop')):
            status = self.result('status', {})
            self.assertEqual(status, {'owner': 'off', 'generation': 0, 'observation_mode': 'paused'})
            requested = self.result('control', {'mode': 'agent'})
            self.assertEqual(requested['owner'], 'pending')
            self.assertEqual(set(requested['request']), {'id', 'by', 'since', 'expires'})
            self.assertEqual(self.result('status', {}), requested)
            released = self.result('control', {'mode': 'off'})
            self.assertEqual(released['owner'], 'off')
            protocol = mcp.Protocol()
            protocol.handle({'id': 0, 'method': 'initialize', 'params': {'protocolVersion': '2025-11-25'}})
            tools = protocol.handle({'id': 1, 'method': 'tools/list'})['result']['tools']
            self.assertIn('screenshot', {tool['name'] for tool in tools})

    def test_returned_screenshots_share_the_watching_hook(self):
        with patch.object(control, 'screenshot', self.capture):
            response = mcp.call_tool('screenshot', {})
        self.assertFalse(response['isError'], response)
        self.assertEqual(base64.b64decode(response['content'][1]['data']).decode(), SECRET)
        self.assertTrue((control.root() / 'watching').exists())
        self.assertFalse(list(control.root().glob('.capture-*')))

    def test_file_capture_is_only_published_when_allowed(self):
        fallback = control.root() / 'shot.png'
        fallback.write_bytes(b'previous authorized capture')
        original = mcp.text

        def serialize(result):
            if 'frame' in result:
                self.cycle()
            return original(result)

        with patch.object(control, 'screenshot', self.capture), patch.object(mcp, 'text', serialize):
            self.assertEqual(self.result('screenshot', {'image': False}, error=True)['code'], 'observation_denied')
        self.assertEqual(fallback.read_bytes(), b'previous authorized capture')
        self.assertEqual(mcp.FRAMES, {})
        self.assertFalse(list(control.root().glob('.capture-*')))
        with patch.object(control, 'screenshot', self.capture):
            result = self.result('screenshot', {'image': False})
        self.assertEqual(Path(result['path']).read_text(), SECRET)

    def test_revoked_comparison_never_commits_a_frame_or_baseline(self):
        generation = grant()['generation']
        result = {'window': '0x1', 'stable_id': '123', 'output': SECRET, 'scale': 1, 'width': 20, 'height': 20,
                  'visible': True, 'view_only': False, 'region': [0, 0, 20, 20]}
        original = mcp.text

        def serialize(content):
            if 'comparison' in content:
                self.cycle()
            return original(content)

        args = {'compare': True, 'window': '0x1', 'generation': generation}
        with patch.object(control, 'comparison_capture', return_value=(result, b'png', b'\x00\x00\x00\x01\x00\x00\x00\x01\x00\x00\x00')), \
                patch.object(mcp, 'text', serialize):
            self.assertEqual(self.result('screenshot', args, error=True)['code'], 'observation_denied')
        self.assertIsNone(mcp.COMPARISON)
        self.assertEqual(mcp.FRAMES, {})

    def test_events_seen_during_pause_cannot_be_replayed_after_resume(self):
        state = grant()
        recorder = events.Recorder()
        with patch.object(events, 'seed', return_value={}), patch.object(events, 'mapped_under', return_value=None):
            events.feed('workspace>>1', state, recorder)
            control.set_observation_policy('paused')
            events.feed(f'closelayer>>{SECRET}', state, recorder)
            control.set_observation_policy('resume')
            events.feed('workspace>>2', state, recorder)
        self.assertEqual([event['data'] for event in recorder.since(0, 10)['events']], ['1', '2'])
        self.assertEqual(recorder.closed_layers(state['generation']), [(SECRET, None)])


class AudioObservation(MCPFixtures):
    def setUp(self):
        super().setUp()
        self.args = {'seconds': 1, 'generation': 7}
        spec = mcp.tool('audio_listen', '', {'seconds': mcp.INT, 'generation': mcp.INT},
                        ['seconds', 'generation'])
        self.enterContext(patch.dict(mcp.SPECS, {'audio_listen': spec}))

    def test_pause_keeps_audio_from_asking_for_consent(self):
        control.set_observation_policy('paused')
        with patch.object(audio, 'consent') as consent:
            result = self.result('audio_listen', self.args, error=True)
        self.assertEqual(result['code'], 'observation_denied')
        consent.assert_not_called()

    def test_policy_change_discards_audio_before_delivery(self):
        def capture(seconds, request_id, check, cancel, scope):
            self.cycle()
            return SECRET.encode(), None

        with patch.object(audio, 'consent', return_value=contextlib.nullcontext('sample')), \
                patch.object(playback, 'capture', side_effect=capture):
            result = self.result('audio_listen', self.args, error=True)
        self.assertEqual(result['code'], 'observation_denied')
        self.assertNotIn(SECRET, json.dumps(result))


class RestrictedActions(MCPFixtures):
    def setUp(self):
        super().setUp()
        self.generation = grant()['generation']
        self.input = {'generation': self.generation, 'actions': [{'type': 'click', 'x': 1, 'y': 1}]}

    def test_input_acknowledges_without_confirmation_or_attached_capture(self):
        control.set_observation_policy('paused')
        with patch.object(control, 'run_batch', return_value={'ok': True, 'acked': 3}) as batch, \
                patch.object(wait, '_ask', side_effect=AssertionError('queried desktop')), \
                patch.object(control, 'screenshot', side_effect=AssertionError('captured desktop')):
            result = self.result('input', self.input | {'confirm': {'layer': 'panel'}, 'screenshot': True})
        self.assertEqual((result['ok'], result['acked']), (True, 3))
        self.assertEqual(result['observation_error']['code'], 'observation_denied')
        self.assertNotIn('confirm', result)
        batch.assert_called_once()

    def test_attached_capture_is_visible_then_denial_retains_action_ack(self):
        run_batch = {'ok': True, 'acked': 3, 'note': SECRET}
        recorder = events.Recorder()
        recorder.clear(self.generation)

        def batch(*args, **kwargs):
            recorder.add('windowtitle', SECRET)
            return run_batch

        def capture(dest, *args, **kwargs):
            self.cycle()
            return self.capture(dest, *args, **kwargs)

        args = self.input | {'screenshot': True, 'wait_ms': 0}
        with patch.object(control, 'run_batch', batch), patch.object(events, 'RECORDER', recorder):
            with patch.object(control, 'screenshot', self.capture):
                response = mcp.call_tool('input', args)
            self.assertEqual(response['content'][1]['type'], 'text')
            self.assertEqual(response['content'][2]['type'], 'image')
            self.assertTrue((control.root() / 'watching').exists())
            frames = dict(mcp.FRAMES)
            with patch.object(control, 'screenshot', capture):
                restricted = self.result('input', args)
        self.assertEqual(restricted['acked'], 3)
        self.assertEqual(restricted['observation_error']['code'], 'observation_denied')
        self.assertNotIn(SECRET, json.dumps(restricted))
        self.assertEqual(mcp.FRAMES, frames)

    def test_partial_input_error_preserves_counts_without_desktop_details(self):
        control.set_observation_policy('paused')
        error = control.MirrorError('wrong_target', SECRET, {'delivered': 1, 'of': 3,
                                    'actions_completed': 0, 'actions_total': 1, 'window': SECRET,
                                    'blocking': [{'namespace': SECRET, 'address': SECRET, 'interactivity': 2}],
                                    'focused': {'address': SECRET, 'class': SECRET, 'workspace': SECRET}})
        with patch.object(control, 'run_batch', side_effect=error):
            result = self.result('input', self.input, error=True)
        self.assertEqual((result['code'], result['delivered'], result['of']), ('wrong_target', 1, 3))
        self.assertEqual((result['actions_completed'], result['actions_total']), (0, 1))
        self.assertNotIn(SECRET, json.dumps(result))

    def test_window_and_launch_do_not_poll_for_optional_readback(self):
        control.set_observation_policy('paused')
        before = {'address': '0x1', 'floating': False, 'title': SECRET}
        launcher = SimpleNamespace(wait=lambda **_: 0)
        with patch.object(host, 'windows', return_value=[before]) as windows, \
                patch.object(host, 'ctl') as dispatch, patch.object(api, '_spawn', return_value=launcher) as spawn, \
                patch.object(api, '_desktop_file', return_value=Path('/fixture/foot.desktop')), \
                patch.object(wait, 'poll', side_effect=AssertionError('polled desktop')):
            closed = self.result('window', {'action': 'close', 'address': '0x1', 'generation': self.generation})
            started = self.result('launch', {'desktop_id': 'foot.desktop', 'generation': self.generation})
        windows.assert_called_once()
        dispatch.assert_called_once()
        spawn.assert_called_once()
        self.assertTrue(closed['delivered'])
        self.assertEqual(started['activation'], 'sent')
        self.assertNotIn('pid', started)
        self.assertNotIn(SECRET, json.dumps(closed))

    def test_accessibility_write_does_not_read_back_when_paused(self):
        control.set_observation_policy('paused')
        element = SimpleNamespace(get_component_iface=lambda: SimpleNamespace(grab_focus=lambda: True))
        with patch.object(a11y, 'resolve', return_value=(element, None)) as resolve, \
                patch.object(a11y, '_write', side_effect=lambda _, call: call()) as write, \
                patch.object(wait, 'poll', side_effect=AssertionError('polled desktop')):
            result = self.result('a11y_act', {'action': 'focus', 'node': '1.0', 'generation': self.generation})
        resolve.assert_called_once_with('1.0')
        write.assert_called_once()
        self.assertTrue(result['delivered'])
        self.assertEqual(result['observation_error']['code'], 'observation_denied')

    def test_clipboard_write_acknowledges_without_watching(self):
        control.set_observation_policy('paused')
        with patch.object(api.subprocess, 'run') as copy, patch.object(control, 'watch') as watch:
            result = self.result('clipboard', {'action': 'write', 'text': 'caller text',
                                               'generation': self.generation})
        copy.assert_called_once()
        watch.assert_not_called()
        self.assertTrue(result['ok'])


if __name__ == '__main__':
    unittest.main()
