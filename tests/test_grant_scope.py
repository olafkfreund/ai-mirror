"""One grant, fixed endings: static and driven checks on grant revocation."""
import ast
from collections import Counter
from contextlib import nullcontext
import json
import os
import subprocess
from pathlib import Path
from unittest.mock import patch

from test_invariants import Base, FakeHelper, grant
from ai_mirror import (
    a11y, api, audio, browser, control, events, herdr, host, index, mcp, ocr, playback, shell,
)

ENDED_REASONS = frozenset({
    'instance-changed-revoke',
    'holder-exited',
    'expired',
    'legacy',
    'idle',
})
EXPLICIT_OFF_REASONS = frozenset({'off'})
PENDING_END_REASONS = frozenset({'denied'})
ALL_REVOCATION_EVENTS = ENDED_REASONS | EXPLICIT_OFF_REASONS | PENDING_END_REASONS


class GrantScopeStatic(Base):
    def test_ended_and_revocation_events_match_documented_list(self):
        tree = ast.parse(Path(control.__file__).read_text())
        functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}

        def events_from(function, expr, slots=(), *, optional=False):
            # Follow tuple fields through local assignments and the two cleanup producers.
            if isinstance(expr, ast.Constant):
                if expr.value is None and optional and slots:
                    return set()
                if isinstance(expr.value, str) and not slots:
                    return {expr.value}
            if isinstance(expr, ast.Tuple) and slots and slots[0] < len(expr.elts):
                return events_from(function, expr.elts[slots[0]], slots[1:], optional=optional)
            if isinstance(expr, ast.Name):
                bindings = []
                nodes = list(ast.walk(functions[function]))
                stores = {node for node in nodes if isinstance(node, ast.Name)
                          and node.id == expr.id and isinstance(node.ctx, ast.Store)}
                for node in nodes:
                    if not isinstance(node, ast.Assign):
                        continue
                    for target in node.targets:
                        if isinstance(target, ast.Name) and target.id == expr.id:
                            bindings.append((node.value, slots))
                            stores.remove(target)
                        elif isinstance(target, ast.Tuple):
                            for i, item in enumerate(target.elts):
                                if isinstance(item, ast.Name) and item.id == expr.id:
                                    bindings.append((node.value, (i, *slots)))
                                    stores.remove(item)
                if bindings and not stores:
                    return set().union(*(events_from(function, value, path, optional=optional)
                                         for value, path in bindings))
            if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name):
                producer = expr.func.id
                if producer in {'_ended', '_effective_locked'}:
                    return set().union(*(events_from(producer, node.value, slots, optional=optional)
                                         for node in ast.walk(functions[producer])
                                         if isinstance(node, ast.Return)))
            self.fail(f'Unresolved event in {function}: {ast.unparse(expr)} (tuple fields {slots})')

        ended = set().union(*(events_from('_ended', node.value, (0,), optional=True)
                              for node in ast.walk(functions['_ended']) if isinstance(node, ast.Return)))
        self.assertEqual(ended, ENDED_REASONS)

        # These sites audit lifecycle transitions independent of revocation.
        lifecycle = {'_switched': ['instance-changed'], 'set_owner': ['requested', 'watch-cancel-failed'],
                     '_finalize': ['confirmed']}
        other_events = {}
        forwarding = Counter()
        revoke_sites = Counter()
        revocation_events = set()
        for function, definition in functions.items():
            for call in ast.walk(definition):
                if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name):
                    continue
                callee = call.func.id
                if callee == '_revoke_locked':
                    revoke_sites[function] += 1
                elif (function, callee) in {('_finish_revocation', '_audit_transition'),
                                            ('_audit_transition', 'audit')}:
                    self.assertEqual(ast.unparse(call.args[0]), 'event')
                    forwarding[function] += 1
                elif callee == '_finish_revocation':
                    if len(call.args) == 1 and isinstance(call.args[0], ast.Starred):
                        revocation_events.update(events_from(function, call.args[0].value, (1,), optional=True))
                    else:
                        revocation_events.update(events_from(function, call.args[1], optional=True))
                elif callee in {'_audit_transition', 'audit'}:
                    found = events_from(function, call.args[0])
                    if function in lifecycle:
                        other_events.setdefault(function, []).extend(sorted(found))
                    else:
                        revocation_events.update(found)
        self.assertEqual(other_events, lifecycle)
        self.assertEqual(forwarding, {'_finish_revocation': 1, '_audit_transition': 1})
        # _finalize only rolls back a failed pending confirmation and emits no audit event.
        self.assertEqual(revoke_sites, {'_effective_locked': 1, 'release_if_held': 1, 'set_owner': 2,
                                       '_answer': 1, '_finalize': 1})
        self.assertEqual(revocation_events, ALL_REVOCATION_EVENTS)


class GrantScopeDriven(Base):
    def setUp(self):
        super().setUp()
        self.stub_pointer_scene()
        self.enterContext(patch.object(control, 'SERVER', {'pid': os.getpid(), 'start': control.proc_start(os.getpid())}))
        self.enterContext(patch.object(control, 'signal_helpers'))
        self.clock = self.enterContext(patch.object(control, 'monotonic', return_value=1000))

    def assert_revokes(self, end, event, owner='agent', **fields):
        with patch.object(control, '_finish_revocation', wraps=control._finish_revocation) as finish:
            end()
        self.assertEqual(control._load()['owner'], 'off')
        finish.assert_called_once()
        prior, observed_event = finish.call_args.args
        self.assertEqual(prior['owner'], owner)
        self.assertEqual(observed_event, event)
        for key, value in fields.items():
            self.assertEqual(finish.call_args.kwargs[key], value)

    def test_each_grant_ending_revokes_to_off(self):
        with self.subTest(reason='instance-changed-revoke'):
            grant()
            with patch.object(control, '_instance_running', return_value=False):
                self.assert_revokes(control.read_state, 'instance-changed-revoke')

        with self.subTest(reason='holder-exited'):
            grant()
            with patch.object(control, '_holder_running', return_value=False):
                self.assert_revokes(control.read_state, 'holder-exited')

        with self.subTest(reason='expired'):
            grant()
            control.set_owner('handoff', 'agent', reason='pause', limit=30)
            self.clock.return_value = 1031
            self.assert_revokes(control.read_state, 'expired', owner='handoff')

        with self.subTest(reason='legacy'):
            state = grant()
            state.pop('held_by', None)
            control._write(state)
            self.assert_revokes(control.read_state, 'legacy')

        with self.subTest(reason='idle'):
            state = grant()
            self.clock.return_value = state['idle_deadline'] + 1
            self.assert_revokes(control.read_state, 'idle')

    def test_pending_request_expires_or_is_denied(self):
        pending = control.set_owner('agent', 'agent')
        self.assertEqual(pending['owner'], 'pending')
        with patch.object(control, 'now', return_value=pending['request']['expires'] + 1):
            self.assert_revokes(control.read_state, 'expired', owner='pending')

        pending = control.set_owner('agent', 'agent')
        self.assert_revokes(lambda: control.deny_request(pending['request']['id']), 'denied', owner='pending')

    def test_set_owner_off_revokes_and_handoff_pauses_same_grant(self):
        granted = grant()
        paused = control.set_owner('handoff', 'agent', reason='pause', limit=30)
        self.assertEqual(paused['owner'], 'handoff')
        self.assertEqual(paused['grant_id'], granted['grant_id'])
        self.assert_revokes(lambda: control.set_owner('off', 'human'), 'off', owner='handoff', by='human')

        for by in ('human', 'agent'):
            with self.subTest(by=by):
                grant()
                self.assert_revokes(lambda: control.set_owner('off', by), 'off', by=by)

    def test_exiting_holder_revokes(self):
        grant()
        self.assert_revokes(lambda: control.release_if_held(control.SERVER), 'off', by='agent')

    def test_control_agent_during_grant_raises_not_owner(self):
        grant()
        with self.assertRaises(control.MirrorError) as ctx:
            control.set_owner('agent', 'agent')
        self.assertEqual(ctx.exception.code, 'not_owner')

    def test_no_mcp_tool_writes_pending_under_held_grant(self):
        def screenshot(dest, *args, **kwargs):
            return {'path': str(dest), 'owner': 'agent', 'generation': control._load()['generation'],
                    'width': 1, 'height': 1, 'region': [0, 0, 1, 1], 'output': 'test'}

        for target, stubs in (
            (host, {'ctl': AssertionError('unexpected Hyprland read'),
                    'monitor': {'x': 0, 'y': 0, 'w': 1, 'h': 1}}),
            (subprocess, {name: AssertionError('unexpected subprocess') for name in ('run', 'Popen')}),
            (a11y, {'_atspi': AssertionError('unexpected AT-SPI read'),
                    'tree': {'nodes': []}, 'find': {'nodes': []}, 'act': {'ok': True}}),
            (api, {'_window': {'ok': True}, '_launch': {'ok': True}, '_clipboard_read': {'text': ''}}),
            (control, {'HELPER': FakeHelper(), '_HELD': (None, None, frozenset()),
                       'run_batch': {'ok': True}}),
            (mcp, {'FRAME_NUMBER': 0, 'FRAMES': {}, 'A11Y_NODES': {}, '_a11y_generation': None}),
            (events, {'RUNNING': True, 'CONNECTED': True}),
            (browser, {'enabled': True, 'read': {}}),
            (herdr, {'read': {}}), (ocr, {'read': {'lines': []}}), (shell, {'state': {}}), (index, {'build': {}}),
        ):
            for name, value in stubs.items():
                if isinstance(value, Exception):
                    stub = patch.object(target, name, side_effect=value)
                elif callable(getattr(target, name)):
                    stub = patch.object(target, name, return_value=value)
                else:
                    stub = patch.object(target, name, value)
                self.enterContext(stub)
        self.enterContext(patch.object(control, 'screenshot', side_effect=screenshot))
        self.enterContext(patch.object(audio, 'consent', side_effect=lambda *args: nullcontext('test')))
        self.enterContext(patch.object(audio, 'require_visible'))
        capture = self.enterContext(patch.object(playback, 'capture', return_value=(b'wav', None)))

        address = '0x123'
        arguments = {
            'wait': {'owner': 'agent'}, 'watch': {'action': 'status'}, 'index': {}, 'status': {}, 'control': {'mode': 'agent'},
            'screenshot': {'image': False}, 'windows': {}, 'shell_state': {}, 'events': {},
            'input': {'actions': [{'type': 'move', 'x': 1, 'y': 1}]},
            'window': {'action': 'focus', 'address': address}, 'launch': {'desktop_id': 'test.desktop'},
            'clipboard': {'action': 'read'}, 'a11y_tree': {}, 'a11y_find': {'name': 'test'}, 'point': {'name': 'test'},
            'ocr': {'region': [0, 0, 1, 1]}, 'browser_read': {}, 'terminal_read': {'window': address},
            'a11y_act': {'node': '0.0', 'action': 'focus'}, 'audio_listen': {'seconds': 1},
        }
        needs_generation = {'input', 'window', 'launch', 'browser_read', 'terminal_read', 'a11y_act', 'audio_listen'}
        write = control._write
        for name in mcp.SPECS:
            with self.subTest(tool=name):
                state = grant()
                self.assertTrue(control.holds_grant(state, mcp=True))
                args = dict(arguments[name])
                if name in needs_generation:
                    args['generation'] = state['generation']
                owners = []

                def record_write(state):
                    owners.append(state['owner'])
                    return write(state)

                capture.reset_mock()
                with patch.object(control, '_write', side_effect=record_write), patch.object(
                        api, 'run', wraps=api.run) as dispatch:
                    result = mcp.call_tool(name, args)
                if name == 'audio_listen':
                    capture.assert_called_once()
                else:
                    dispatch.assert_called_once()
                    self.assertEqual(dispatch.call_args.args[0], name)
                self.assertNotIn('pending', owners)
                if name == 'control':
                    self.assertTrue(result['isError'], result)
                    self.assertEqual(json.loads(result['content'][0]['text'])['code'], 'not_owner')
                    self.assertEqual(control._load()['owner'], 'agent')
                else:
                    self.assertFalse(result['isError'], result)
