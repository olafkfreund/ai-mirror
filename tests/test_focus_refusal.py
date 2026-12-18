import json
from unittest.mock import patch

from test_invariants import Base, FakeHelper, grant
from ai_mirror import api, control, host, mcp


class FocusRefusal(Base):
    def setUp(self):
        super().setUp()
        self.stub_pointer_scene()
        self.target = dict(address='0xaa', pid=42, workspace='1', at=[0, 0], size=[100, 100])
        self.other = {'address': '0xdecaf', 'class': 'FileChooser', 'workspace': 'other-space',
                      'title': 'choose-file', 'pid': 42}
        self.windows = self.enterContext(patch.object(host, 'windows', return_value=[self.target]))
        self.focus = self.enterContext(patch.object(host, 'focused_address', return_value=self.other['address']))

    def refuse(self, state, lines=('T hello',)):
        with self.assertRaises(control.MirrorError) as caught:
            control.run_batch(list(lines), state['generation'], FakeHelper(), window=self.target['address'])
        self.assertEqual(caught.exception.code, 'wrong_target')
        return caught.exception

    def test_new_dialog_and_existing_other_app(self):
        for existing in (False, True):
            with self.subTest(existing=existing):
                self.other['pid'] = 99 if existing else 42
                rows = [self.other, self.target]
                self.windows.return_value = rows if existing else [self.target]
                state = grant()
                self.windows.return_value = rows
                self.windows.reset_mock()
                error = self.refuse(state)
                self.windows.assert_called_once_with()
                self.assertIn('address it with window=0xdecaf', str(error))
                self.assertEqual(error.details['focused'], {
                    'address': '0xdecaf', 'class': 'FileChooser', 'workspace': 'other-space',
                    'same_pid': not existing, 'opened_since_grant': not existing})

    def test_missing_baseline_and_unreadable_or_missing_focus_row(self):
        self.windows.side_effect = RuntimeError('unavailable')
        state = grant()
        self.assertNotIn('baseline_windows', state)
        self.assertEqual(self.refuse(state).details['focused'], {'withheld': True})
        self.windows.side_effect = None
        self.assertEqual(self.refuse(state).details['focused'], {'withheld': True})
        self.windows.return_value.append(self.other)
        self.assertIsNone(self.refuse(state).details['focused']['opened_since_grant'])

    def test_private_focus_in_serialized_mcp_refusal(self):
        state = grant()
        self.other['private'] = 'password'
        self.windows.return_value.append(self.other)
        for partial in (False, True):
            helper = FakeHelper()
            lines = ['T first', 'T second'] if partial else ['T first']
            self.focus.side_effect = [self.target['address']] * int(partial) + [self.other['address']]
            with patch.object(api, 'run', side_effect=lambda *a, **kw: control.run_batch(
                    lines, state['generation'], helper, window=self.target['address'])):
                result = mcp.call_tool('input', {'actions': [{'type': 'type', 'text': 'first'}],
                                                 'window': self.target['address'], 'generation': state['generation']})
            self.assertTrue(result['isError'])
            for key in ('address', 'class', 'workspace', 'title'):
                self.assertNotIn(self.other[key], json.dumps(result))
            error = json.loads(result['content'][0]['text'])
            self.assertEqual(error['focused'], {'withheld': True})
            self.assertIn('focus is on another window -- observe again', error['message'])
            self.assertEqual(error.get('delivered', 0), int(partial))
            self.assertEqual(helper.sent, lines[:int(partial)] + ['C'])

    def test_click_timeout(self):
        state = grant()
        self.windows.return_value.append(self.other)
        error = self.refuse(state, ['B 272 1', 'T hello'])
        self.assertEqual(error.details['delivered'], 1)
        self.assertEqual(error.details['focused']['address'], '0xdecaf')

    def test_handoff_keeps_sorted_baseline(self):
        control.register_server()
        self.addCleanup(control.unregister_server)
        self.windows.return_value.insert(0, self.other)
        state = grant()
        paused = control.set_owner('handoff', 'agent')
        self.windows.return_value.clear()
        resumed = control.resume_handoff(paused['handoff']['id'])
        for phase in (state, paused, resumed):
            self.assertEqual(phase['baseline_windows'], ['0xaa', '0xdecaf'])
