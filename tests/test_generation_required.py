import contextlib
import io
import json
import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from ai_mirror import a11y, api, cli, control, host, mcp
from test_invariants import Base, FakeHelper, grant

OPS = {'window': {'action': 'focus', 'address': '0x1'}, 'launch': {'desktop_id': 'foot.desktop'},
       'a11y_act': {'node': '1.0', 'action': 'click'}, 'clipboard': {'action': 'write', 'text': 'x'}}


class GenerationRequired(Base):
    def test_missing_generation_names_the_sources(self):
        grant()
        for op, args in OPS.items():
            with self.assertRaisesRegex(ValueError, 'status, windows, a11y_find, a11y_tree'):
                api.run(op, args, by='agent')

    def test_stale_generation_is_refused(self):
        gen = grant()['generation']
        for op, args in OPS.items():
            with self.assertRaises(control.MirrorError) as cm:
                api.run(op, {**args, 'generation': gen + 1}, by='agent')
            self.assertEqual(cm.exception.code, 'stale_generation')

    def test_observations_carry_the_generation_read_before_the_walk(self):
        gen = grant()['generation']

        def bump(*a, **k):
            control.set_owner('off', 'human')
            return {'nodes': []}

        with patch.object(a11y, 'tree', bump):
            self.assertEqual(api.run('a11y_tree', {}, by='agent')['generation'], gen)
        gen = control.read_state()['generation']
        with patch.object(a11y, 'find', bump):
            self.assertEqual(api.run('a11y_find', {}, by='agent')['generation'], gen)
        gen = control.read_state()['generation']
        with patch.object(host, 'windows', lambda *a, **k: control.set_owner('agent', 'human') and []), \
                patch.object(host, 'layers', lambda: []):
            self.assertEqual(api.run('windows', {}, by='agent')['generation'], gen)


class FinalWriteGate(Base):
    def stop(self, *args, **kwargs):
        control.set_owner('off', 'human')

    def test_foreign_mcp_and_cli_cannot_use_a_server_grant(self):
        holder = {'pid': os.getpid(), 'start': control.proc_start(os.getpid())}
        foreign = {'pid': os.getppid(), 'start': control.proc_start(os.getppid())}
        with patch.object(control, 'SERVER', holder):
            state = grant()
        protocol = mcp.Protocol()
        protocol.handle({'id': 0, 'method': 'initialize', 'params': {'protocolVersion': '2025-11-25'}})
        with patch.object(control, 'SERVER', foreign), patch.object(host, 'windows') as windows:
            for op, args in OPS.items():
                response = protocol.handle({
                    'id': 1, 'jsonrpc': '2.0', 'method': 'tools/call',
                    'params': {'name': op, 'arguments': {**args, 'generation': state['generation']}},
                })['result']
                self.assertTrue(response['isError'])
                self.assertEqual(json.loads(response['content'][0]['text'])['code'], 'not_owner')
            windows.assert_not_called()
        out = io.StringIO()
        with contextlib.redirect_stdout(out), patch.object(api.subprocess, 'run') as spawn:
            self.assertEqual(cli.main(['clipboard', 'write', '--generation', str(state['generation']), 'x']), 1)
        self.assertEqual(json.loads(out.getvalue())['error']['code'], 'not_owner')
        spawn.assert_not_called()

    def test_explicit_cli_grant_can_write_clipboard_but_mcp_cannot_borrow_it(self):
        state = grant()
        out = io.StringIO()
        args = {**OPS['clipboard'], 'generation': state['generation']}
        holder = {'pid': os.getpid(), 'start': control.proc_start(os.getpid())}
        with patch.object(api.subprocess, 'run') as spawn, contextlib.redirect_stdout(out):
            with patch.object(control, 'SERVER', holder):
                response = mcp.call_tool('clipboard', args)
                self.assertEqual(json.loads(response['content'][0]['text'])['code'], 'not_owner')
            spawn.assert_not_called()
            self.assertEqual(cli.main(['clipboard', 'write', '--generation', str(state['generation']), 'x']), 0)
        self.assertEqual(json.loads(out.getvalue()), {'ok': True})
        self.assertEqual(spawn.call_args.kwargs['input'], b'x')

    def test_window_and_launch_refuse_after_the_last_window_lookup(self):
        for op, seam, rows in (('window', 'ctl', [{'address': '0x1', 'floating': False}]),
                               ('launch', 'Popen', [])):
            with self.subTest(op=op):
                generation = grant()['generation']

                def windows(*args):
                    self.stop()
                    return rows

                with patch.object(host, 'windows', windows), patch.object(host, 'focused_address', return_value=None), \
                        patch.object(host if op == 'window' else api.subprocess, seam) as write:
                    with self.assertRaisesRegex(control.MirrorError, 'not_owner'):
                        args = {'argv': ['fixture']} if op == 'launch' else OPS[op]
                        api.run(op, {**args, 'generation': generation})
                write.assert_not_called()

    def test_clipboard_refuses_after_payload_preparation(self):
        generation = grant()['generation']
        stop = self.stop

        class Text(str):
            def encode(self):
                stop()
                return b'x'

        with patch.object(api.subprocess, 'run') as write:
            with self.assertRaisesRegex(control.MirrorError, 'not_owner'):
                api.run('clipboard', {**OPS['clipboard'], 'text': Text('x'), 'generation': generation})
        write.assert_not_called()

    def test_input_refuses_after_target_lookup_and_releases(self):
        generation = grant()['generation']
        helper = FakeHelper()
        with patch.object(control, '_require_target', self.stop):
            with self.assertRaisesRegex(control.MirrorError, 'not_owner'):
                control.run_batch(['K 30 1'], generation, helper, window='0x1')
        self.assertEqual(helper.sent, ['C'])

    def test_accessibility_rechecks_each_interface_after_lookup(self):
        def stopped(result):
            def lookup(*args):
                self.stop()
                return result
            return lookup

        node = SimpleNamespace(get_name=lambda: 'name', get_role_name=lambda: 'role', get_description=lambda: '',
                               get_parent=lambda: SimpleNamespace(get_role_name=lambda: 'application'),
                               get_state_set=lambda: SimpleNamespace(contains=lambda _: False),
                               get_component_iface=stopped(SimpleNamespace(grab_focus=lambda: True)),
                               get_editable_text_iface=stopped(SimpleNamespace(set_text_contents=lambda text: True)),
                               get_action_iface=stopped(SimpleNamespace(
                                   get_n_actions=lambda: 1, get_action_name=lambda _: 'click')),
                               get_value_iface=lambda: SimpleNamespace(
                                   get_minimum_value=lambda: 0, get_maximum_value=lambda: 10,
                                   get_minimum_increment=lambda: 1, get_current_value=stopped(0)),
                               get_selection_iface=lambda: SimpleNamespace(is_child_selected=stopped(False)))
        for action, fields in (('focus', {}), ('set_text', {'text': 'hi'}), ('click', {}),
                               ('set_value', {'value': 3}), ('select', {})):
            with self.subTest(action=action):
                generation = grant()['generation']
                with patch.object(a11y, 'resolve', return_value=(node, None)), \
                        patch.object(a11y, '_states', return_value=[]), patch.object(a11y, '_write') as write:
                    with self.assertRaisesRegex(control.MirrorError, 'not_owner'):
                        api.run('a11y_act', {'node': '1.0', 'action': action,
                                             'generation': generation, **fields})
                write.assert_not_called()

    def test_invalid_and_already_satisfied_actions_leave_inactivity_alone(self):
        initial = grant()
        with patch.object(host, 'windows', return_value=[{'address': '0x1', 'floating': False}]), \
                patch.object(host, 'focused_address', return_value='0x1'), \
                patch.object(control, 'monotonic', return_value=initial['idle_deadline'] - 1):
            self.assertFalse(api.run('window', {**OPS['window'], 'generation': initial['generation']})['changed'])
            with self.assertRaises(ValueError):
                api.run('clipboard', {**OPS['clipboard'], 'text': [], 'generation': initial['generation']})
        self.assertEqual(control.read_state()['idle_deadline'], initial['idle_deadline'])


if __name__ == '__main__':
    unittest.main()
