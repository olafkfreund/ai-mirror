"""One grant, fixed endings: static and driven checks on grant revocation."""
import ast
import os
from pathlib import Path
from unittest.mock import patch

from test_invariants import Base, grant
from ai_mirror import control, host, mcp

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
        source = (Path(__file__).resolve().parents[1] / 'src' / 'ai_mirror' / 'control.py').read_text()
        tree = ast.parse(source)

        ended_fn = next(
            node for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == '_ended'
        )
        ended_literals = set()
        for node in ast.walk(ended_fn):
            if isinstance(node, ast.Return) and isinstance(node.value, ast.Tuple) and node.value.elts:
                first = node.value.elts[0]
                if isinstance(first, ast.Constant) and isinstance(first.value, str):
                    ended_literals.add(first.value)
        self.assertEqual(ended_literals, ENDED_REASONS)

        revocation_events = set(ended_literals)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                if node.func.id == '_finish_revocation' and len(node.args) >= 2:
                    arg = node.args[1]
                    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                        revocation_events.add(arg.value)
                elif node.func.id == '_audit_transition' and node.args:
                    arg = node.args[0]
                    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                        # Only revocation-path literals; non-revocation lifecycle events are separate.
                        if arg.value in ALL_REVOCATION_EVENTS:
                            revocation_events.add(arg.value)
        self.assertEqual(revocation_events, ALL_REVOCATION_EVENTS)


class GrantScopeDriven(Base):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(host, 'layers', return_value=[]))
        self.enterContext(patch.object(control, 'SERVER', {'pid': os.getpid(), 'start': control.proc_start(os.getpid())}))
        self.enterContext(patch.object(control, 'signal_helpers'))
        self.clock = self.enterContext(patch.object(control, 'monotonic', return_value=1000))

    def test_each_ended_reason_revokes_to_off(self):
        with self.subTest(reason='instance-changed-revoke'):
            grant()
            with patch.object(control, '_instance_running', return_value=False):
                self.assertEqual(control.read_state()['owner'], 'off')

        with self.subTest(reason='holder-exited'):
            grant()
            with patch.object(control, '_holder_running', return_value=False):
                self.assertEqual(control.read_state()['owner'], 'off')

        with self.subTest(reason='expired-lapsed'):
            grant()
            with patch.object(control, '_lapsed', return_value=True):
                self.assertEqual(control.read_state()['owner'], 'off')

        with self.subTest(reason='expired-handoff'):
            grant()
            control.set_owner('handoff', 'agent', reason='pause', limit=30)
            self.clock.return_value = 1031
            self.assertEqual(control.read_state()['owner'], 'off')

        with self.subTest(reason='legacy'):
            state = grant()
            state.pop('held_by', None)
            control._write(state)
            self.assertEqual(control.read_state()['owner'], 'off')

        with self.subTest(reason='idle'):
            state = grant()
            self.clock.return_value = state['idle_deadline'] + 1
            self.assertEqual(control.read_state()['owner'], 'off')

    def test_set_owner_off_revokes_and_handoff_pauses_same_grant(self):
        granted = grant()
        paused = control.set_owner('handoff', 'agent', reason='pause', limit=30)
        self.assertEqual(paused['owner'], 'handoff')
        self.assertEqual(paused['grant_id'], granted['grant_id'])

        for by in ('human', 'agent'):
            with self.subTest(by=by):
                control.set_owner('off', 'human')
                grant()
                off = control.set_owner('off', by)
                self.assertEqual(off['owner'], 'off')

    def test_control_agent_during_grant_raises_not_owner(self):
        grant()
        with self.assertRaises(control.MirrorError) as ctx:
            control.set_owner('agent', 'agent')
        self.assertEqual(ctx.exception.code, 'not_owner')

    def test_no_mcp_tool_writes_pending_under_held_grant(self):
        grant()
        for name in mcp.SPECS:
            with self.subTest(tool=name):
                mcp.call_tool(name, {})
                self.assertNotEqual(control._load().get('owner'), 'pending')
        # Empty arguments mostly fail validation; the one call that could ask again is control agent.
        mcp.call_tool('control', {'mode': 'agent'})
        self.assertEqual(control._load().get('owner'), 'agent')
