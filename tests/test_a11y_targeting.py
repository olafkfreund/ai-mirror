from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from test_invariants import Base
from ai_mirror import a11y, control, host, mcp


class Targeting(Base):
    def setUp(self):
        super().setUp()
        self.spi = Mock()
        self.spi.CoordType = SimpleNamespace(WINDOW=1, SCREEN=0)
        self.button = self.node('Save', 'button')
        self.frame = self.node('Document', 'frame', self.button)
        self.app = self.node('Editor', 'application', self.frame)
        self.app.get_process_id.return_value = 23
        self.spi.get_desktop.return_value = self.node('', 'desktop', self.app)
        self.window = dict(pid=23, title='Document', at=[-100, 40], address='0xa')
        self.windows = self.enterContext(patch.object(host, 'windows', return_value=[self.window]))
        self.enterContext(patch.object(a11y, '_atspi', return_value=self.spi))

    def node(self, name, role, *children):
        acc = Mock()
        acc.get_name.return_value = name
        acc.get_role_name.return_value = role
        acc.get_child_count.return_value = len(children)
        acc.get_child_at_index.side_effect = children.__getitem__
        acc.get_state_set.return_value.contains.side_effect = lambda state: state is not self.spi.StateType.DEFUNCT
        for iface in ('action_iface', 'text_iface', 'value_iface'):
            getattr(acc, 'get_' + iface).return_value = None
        acc.get_component_iface.return_value.get_extents.return_value = SimpleNamespace(x=3, y=5, width=10, height=12)
        return acc

    def test_global_bounds_require_a_unique_frame(self):
        row, = a11y.find(name='Save')['nodes']
        self.assertEqual(self.windows.call_count, 2)     # before the walk and after it (#182)
        self.assertEqual((row['window'], row['bounds']), ('0xa', [-97, 45, 10, 12]))
        extents = self.button.get_component_iface.return_value.get_extents
        extents.assert_called_with(1)
        self.windows.return_value.append(dict(self.window, address='0xb'))
        row, = a11y.find(name='Save')['nodes']
        self.assertEqual(row['bounds_space'], 'toolkit')
        extents.assert_called_with(0)

    def test_slow_call_and_cancel(self):
        for stop in ('deadline', 'cancel'):
            cancel = Event()
            clock = [1]

            def slow():
                if stop == 'deadline':
                    clock[0] += 6
                else:
                    cancel.set()
                return 'Editor'
            self.app.get_name.side_effect = slow

            with patch('time.monotonic', side_effect=lambda: clock[0]):
                result = a11y.tree(cancel=cancel) if stop == 'deadline' else a11y.find(name='Save', cancel=cancel)
            self.assertTrue(result['truncated'])
            self.frame.get_name.assert_not_called()
            self.assertEqual(self.spi.set_timeout.call_args_list[-2:], [call(1000, -1), call(800, 15000)])

    def test_identity_memory(self):
        gen = control.read_state()['generation']
        self.enterContext(patch.object(mcp, 'A11Y_NODES', {}))
        args = dict(node='0.0.0', action='focus', generation=gen)
        with patch.object(mcp.api, 'run', return_value={'nodes': [{'id': args['node'], 'role': 'button', 'name': 'Save'}], 'generation': gen}):
            self.assertFalse(mcp.call_tool('a11y_find', {'name': 'Save'})['isError'])
        self.button.get_name.return_value = 'Delete'
        with patch.object(mcp.api, 'run', side_effect=lambda op, args, **kw: a11y.act(args['node'], args['action'], expect=args.get('expect'))):
            self.assertIn('stale_node', mcp.call_tool('a11y_act', args)['content'][0]['text'])
        with patch.object(mcp.api, 'run', return_value={}) as run:
            for changes in ({'expect': {'name': 'Delete'}}, {'node': 'unknown'}):
                mcp.call_tool('a11y_act', {**args, **changes})
                self.assertEqual(run.call_args.args[1].get('expect'), changes.get('expect'))
            control.set_owner('off', 'human')
            mcp.call_tool('a11y_act', {**args, 'generation': control.read_state()['generation']})
            self.assertNotIn('expect', run.call_args.args[1])
